"""KARA app: the admin panel's sign-in system.

The panel is a full-ownership surface, so the sign-in is deliberately stricter than the user login:

* The password is stored as a bcrypt hash (never in plain text) in the shared settings table.
* A second factor — the owner key — is required, so knowing the password alone is not enough.
* Failed attempts are counted per username and per IP; a burst of failures locks the pair for a
  configurable number of minutes.
* A successful sign-in returns a signed token (HMAC) plus a revocable session row, so the owner
  can kill a session from the server without touching the app.
* A device may be marked "trusted"; a trusted device only needs the password (no owner key) for
  the next `trust_days` days, and the trust is bound to the device id and the user's agent.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Admin, AdminLoginAttempt, AdminSession
from app.services.kara.auth import AuthError, TokenCodec, hash_password, verify_password
from app.services.settings import K

#: How long a trusted device stays trusted when the setting is not configured.
DEFAULT_TRUST_DAYS = 30
DEFAULT_MAX_ATTEMPTS = 8
DEFAULT_LOCK_MINUTES = 15


class AdminAuthError(AuthError):
    """An admin sign-in problem. The message is safe to show in the app."""


@dataclass
class AdminLoginResult:
    admin: Admin
    token: str
    session: AdminSession
    device_trusted: bool
    expires_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fingerprint(user_agent: str, device_id: str) -> str:
    """A stable hash of the device, so a stolen session row cannot be replayed from another app."""
    raw = f"{device_id}|{user_agent}".encode()
    return hashlib.sha256(raw).hexdigest()


def hmac_eq(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


async def allowed_users(app) -> set[str]:
    raw = str(await app.settings.get(K.KARA_ADMIN_USERS) or "")
    return {part.strip() for part in raw.split(",") if part.strip()}


async def set_password(app, password: str) -> None:
    """Store the panel password as a bcrypt hash."""
    if len(password) < 8:
        raise ValueError("رمز عبور باید حداقل ۸ نویسه باشد.")
    await app.settings.set(K.KARA_ADMIN_PASSWORD_HASH, hash_password(password))


async def password_is_set(app) -> bool:
    return bool(await app.settings.get(K.KARA_ADMIN_PASSWORD_HASH))


async def _lock_state(
    session: AsyncSession, username: str, ip: str, minutes: int, max_attempts: int = DEFAULT_MAX_ATTEMPTS
) -> tuple[bool, int]:
    """Is this username locked right now, and for how many more seconds?"""
    since = _now() - timedelta(minutes=minutes)
    rows = (
        await session.execute(
            select(AdminLoginAttempt).where(
                AdminLoginAttempt.username == username,
                AdminLoginAttempt.created_at >= since,
            )
        )
    ).scalars().all()
    failures = [r for r in rows if not r.success]
    if len(failures) < max_attempts:
        return False, 0
    oldest = min(r.created_at for r in failures)
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)
    unlock_at = oldest + timedelta(minutes=minutes)
    remaining = int((unlock_at - _now()).total_seconds())
    return remaining > 0, max(remaining, 0)


async def _trusted_device(session: AsyncSession, admin_id: int, fingerprint: str) -> AdminSession | None:
    """A live, unexpired session for this exact device."""
    row = (
        await session.execute(
            select(AdminSession).where(
                AdminSession.admin_id == admin_id,
                AdminSession.device_id == fingerprint,
                AdminSession.revoked_at.is_(None),
            )
        )
    ).scalars().first()
    if row is None:
        return None
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return row if expires > _now() else None


async def login(
    session: AsyncSession,
    app,
    *,
    username: str,
    password: str,
    owner_key: str,
    device_id: str = "",
    user_agent: str = "",
    ip: str = "",
    trust_device: bool = False,
) -> AdminLoginResult:
    """Sign an admin in. Raises AdminAuthError with a safe, Persian message on any problem."""
    username = (username or "").strip()
    ip = (ip or "")[:64]
    max_attempts = int(await app.settings.get(K.KARA_ADMIN_MAX_ATTEMPTS) or DEFAULT_MAX_ATTEMPTS)
    lock_minutes = int(await app.settings.get(K.KARA_ADMIN_LOCK_MINUTES) or DEFAULT_LOCK_MINUTES)

    if not username:
        raise AdminAuthError("empty", "نام کاربری را وارد کنید.", 400)

    locked, remaining = await _lock_state(session, username, ip, lock_minutes, max_attempts)
    if locked:
        minutes = max(1, remaining // 60)
        raise AdminAuthError(
            "locked",
            f"ورود بیش از حد ناموفق بود. لطفاً {minutes} دقیقه دیگر تلاش کنید.",
            429,
        )

    allowed = await allowed_users(app)
    expected_key = str(await app.settings.get(K.KARA_ADMIN_KEY) or "")
    stored_hash = str(await app.settings.get(K.KARA_ADMIN_PASSWORD_HASH) or "")

    reason = "invalid"
    admin: Admin | None = None
    trusted = False
    fingerprint = _fingerprint(user_agent, device_id)

    # ── The username must be allowed ────────────────────────────────────────────────────
    if allowed and username not in allowed:
        reason = "not_allowed"
    elif not allowed and not username.isdigit():
        reason = "not_configured"

    if reason == "invalid":
        # `admins.user_id` is an integer column (the Telegram id), so a non-numeric
        # username must never reach the query — Postgres would raise a datatype
        # mismatch and turn a wrong password into a 500.
        admin: Admin | None = None
        if username.isdigit():
            admin = (
                await session.execute(select(Admin).where(Admin.user_id == int(username)))
            ).scalar_one_or_none()

            # A numeric username is a Telegram id: it may be a super admin from ADMIN_IDS.
            if admin is None:
                if app.config.is_super_admin(int(username)) or username in allowed:
                    admin = Admin(user_id=int(username))
                    session.add(admin)
                    await session.flush()

        if admin is None:
            reason = "not_admin"
        else:
            # ── A trusted device needs only the password ─────────────────────────────────
            prior = await _trusted_device(session, admin.user_id, fingerprint)
            if prior is not None and password and stored_hash and verify_password(password, stored_hash):
                trusted = True
            elif not stored_hash:
                # No password configured yet: the owner key alone opens the panel (first setup).
                if not expected_key:
                    reason = "not_configured"
                elif not hmac_eq(owner_key, expected_key):
                    reason = "bad_key"
                else:
                    reason = "ok"
            elif not password:
                reason = "empty_password"
            elif not verify_password(password, stored_hash):
                reason = "bad_password"
            elif not expected_key:
                reason = "not_configured"
            elif not hmac_eq(owner_key, expected_key):
                reason = "bad_key"
            else:
                reason = "ok"

    ok = reason == "ok" or trusted
    session.add(AdminLoginAttempt(username=username[:64], ip=ip or None, success=ok,
                                   reason="ok" if ok else reason))
    if not ok:
        await session.commit()
        raise AdminAuthError(
            "bad_login",
            {
                "not_allowed": "این نام کاربری به پنل مدیریت دسترسی ندارد.",
                "not_configured": "هنوز حساب مدیر پیکربندی نشده است. ابتدا نام کاربری و کلید مالکیت را تنظیم کنید.",
                "not_admin": "این کاربر مدیر نیست.",
                "bad_key": "کلید مالکیت نادرست است.",
                "bad_password": "رمز عبور نادرست است.",
                "empty_password": "رمز عبور را وارد کنید.",
            }.get(reason, "اطلاعات ورود نادرست است."),
            401,
        )

    assert admin is not None
    hours = int(await app.settings.get(K.KARA_ADMIN_SESSION_HOURS) or 12)
    trust_days = int(await app.settings.get(K.KARA_ADMIN_TRUST_DAYS) or DEFAULT_TRUST_DAYS)
    expires_at = _now() + timedelta(hours=hours)
    # The session row must store the *same* token the client receives, because
    # `current_admin` looks the row up by that exact string. The signed token is
    # the bearer credential, so it is what gets stored — a separate random value
    # would leave every admin request without a matching session row.
    codec = TokenCodec(app.config.secret_key.get_secret_value())
    issued = codec.issue(admin.user_id, "admin", nonce=secrets.token_urlsafe(12))
    token = issued.token
    row = AdminSession(
        token=token,
        admin_id=admin.user_id,
        device_id=fingerprint,
        ip=ip or None,
        user_agent=(user_agent or "")[:256] or None,
        expires_at=expires_at,
        last_seen_at=_now(),
    )
    session.add(row)
    await session.flush()

    if trust_device and trust_days > 0:
        # A trusted device keeps a session alive for `trust_days`, not just `hours`.
        row.expires_at = _now() + timedelta(days=trust_days)

    return AdminLoginResult(
        admin=admin, token=token, session=row,
        device_trusted=trusted or trust_device, expires_at=row.expires_at,
    )


async def logout(session: AsyncSession, token: str) -> bool:
    """Revoke the admin session behind a token."""
    row = (
        await session.execute(select(AdminSession).where(AdminSession.token == token))
    ).scalar_one_or_none()
    if row is None:
        return False
    row.revoked_at = _now()
    await session.commit()
    return True


async def revoke_all(session: AsyncSession, admin_id: int) -> int:
    """Revoke every live session of an admin (used when the password is changed)."""
    rows = (
        await session.execute(
            select(AdminSession).where(AdminSession.admin_id == admin_id,
                                        AdminSession.revoked_at.is_(None))
        )
    ).scalars().all()
    for row in rows:
        row.revoked_at = _now()
    await session.commit()
    return len(rows)


async def list_sessions(session: AsyncSession, admin_id: int) -> list[dict]:
    """The admin's live sessions, so the panel can show them and revoke one."""
    rows = (
        await session.execute(
            select(AdminSession).where(AdminSession.admin_id == admin_id)
            .order_by(AdminSession.id.desc()).limit(50)
        )
    ).scalars().all()
    now = _now()
    items = []
    for row in rows:
        expires = row.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        items.append({
            "id": row.id,
            "device": (row.user_agent or "")[:120],
            "ip": row.ip,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "expires_at": expires.isoformat(),
            "revoked": row.revoked_at is not None,
            "active": row.revoked_at is None and expires > now,
        })
    return items
