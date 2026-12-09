"""KARA mobile app: authentication (phone OTP, Google), tokens, and the current-user helpers.

The app shares the bot's `users` table, so a phone number signed in on the app owns the same wallet
and the same services as the Telegram account with the same id. Access tokens are signed with the
app's own secret (HMAC-SHA256) and carry the user id, so the API needs no session store.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:  # pragma: no cover
    from app.core.context import App

from app.db.models import MobileIdentity, OtpCode, User

TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days
# A guest pass is only good for a short while: the visitor can look around, and when it
# expires the app asks for a sign-in again.
GUEST_TOKEN_TTL_SECONDS = 60 * 60 * 24  # 1 day
OTP_MAX_ATTEMPTS = 5
OTP_RATE_LIMIT = 15  # codes per phone per hour
SITE_ID_BASE = 8_000_000_000_000  # app-minted user ids start here (above any Telegram id)


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class IssuedToken:
    token: str
    user_id: int
    expires_at: datetime


def _b64e(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_otp(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def hash_password(raw: str) -> str:
    import bcrypt

    return bcrypt.hashpw(raw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(raw: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    import bcrypt

    try:
        return bcrypt.checkpw(raw.encode()[:72], hashed.encode())
    except ValueError:
        return False


class TokenCodec:
    """Signs and verifies the app's access tokens: base64(payload).base64(hmac)."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode()

    def _sign(self, payload: bytes) -> str:
        return _b64e(hmac.new(self._secret, payload, hashlib.sha256).digest())

    def issue(self, user_id: int, kind: str = "user", ttl: int = TOKEN_TTL_SECONDS,
              nonce: str = "") -> IssuedToken:
        expires = int(time.time()) + ttl
        payload = f"{user_id}:{kind}:{expires}"
        if nonce:
            # A nonce keeps the token unique even when two are minted in the same
            # second — the payload on its own is time-based only.
            payload = f"{payload}:{nonce}"
        payload = payload.encode()
        body = _b64e(payload)
        token = f"{body}.{self._sign(payload)}"
        return IssuedToken(token=token, user_id=user_id, expires_at=datetime.fromtimestamp(expires, timezone.utc))

    def verify(self, token: str, kind: str = "user") -> int:
        try:
            body, signature = token.split(".", 1)
        except ValueError as exc:
            raise AuthError("bad_token", "توکن نامعتبر است.") from exc
        try:
            # The signature covers the *decoded* payload — the very bytes `issue`
            # signed — not the base64 text.
            payload = _b64d(body)
        except Exception as exc:
            raise AuthError("bad_token", "توکن نامعتبر است.") from exc
        if not hmac.compare_digest(self._sign(payload), signature):
            raise AuthError("bad_token", "توکن نامعتبر است.")
        try:
            parts = payload.decode().split(":")
            if len(parts) < 3:
                raise AuthError("bad_token", "توکن نامعتبر است.")
            user_id, tok_kind, expires = parts[0], parts[1], parts[2]
            if tok_kind != kind:
                raise AuthError("bad_token", "توکن نامعتبر است.")
            if int(expires) < int(time.time()):
                raise AuthError("expired", "نشست شما منقضی شده است؛ دوباره وارد شوید.")
            return int(user_id)
        except AuthError:
            raise
        except Exception as exc:  # malformed payload
            raise AuthError("bad_token", "توکن نامعتبر است.") from exc


async def next_user_id(session: AsyncSession) -> int:
    top = (await session.execute(select(func.max(User.id)).where(User.id >= SITE_ID_BASE))).scalar()
    return int(top) + 1 if top else SITE_ID_BASE


async def user_by_phone(session: AsyncSession, phone: str) -> User | None:
    """Find the shared user behind a phone number (a Telegram account may carry the same phone)."""
    identity = (
        await session.execute(select(MobileIdentity).where(MobileIdentity.phone == phone))
    ).scalar_one_or_none()
    if identity is not None:
        return await session.get(User, identity.user_id)
    # A Telegram user whose id equals the digits of the phone (rare) or a linked web identity by email.
    digits = "".join(ch for ch in phone if ch.isdigit())
    if digits.isdigit():
        candidate = await session.get(User, int(digits))
        if candidate is not None:
            return candidate
    return None


async def get_or_create_user_for_phone(session: AsyncSession, phone: str, display_name: str = "") -> User:
    """The user behind a phone number, created on first sign-in."""
    existing = await user_by_phone(session, phone)
    if existing is not None:
        return existing
    user = User(id=await next_user_id(session), full_name=display_name or "", username=None)
    session.add(user)
    await session.flush()
    identity = MobileIdentity(phone=phone, user_id=user.id, provider="phone",
                              display_name=display_name or None, last_login_at=datetime.now(timezone.utc))
    session.add(identity)
    await session.flush()
    return user


async def link_google(session: AsyncSession, *, subject: str, email: str | None,
                     display_name: str | None, avatar_url: str | None) -> User:
    """Sign in with Google; link to the existing account when the email matches."""
    identity = (
        await session.execute(
            select(MobileIdentity).where(MobileIdentity.provider == "google", MobileIdentity.subject == subject)
        )
    ).scalar_one_or_none()
    if identity is not None:
        user = await session.get(User, identity.user_id)
        if user is not None:
            identity.display_name = display_name or identity.display_name
            identity.avatar_url = avatar_url or identity.avatar_url
            identity.last_login_at = datetime.now(timezone.utc)
            await session.flush()
            return user

    if email:
        from app.db.models import WebIdentity

        web_identity = (
            await session.execute(
                select(WebIdentity).where(WebIdentity.email == email.lower())
            )
        ).scalar_one_or_none()
        if web_identity is not None:
            user = await session.get(User, web_identity.user_id)
            if user is not None:
                session.add(MobileIdentity(phone="", user_id=user.id, provider="google", subject=subject,
                                           email=email, display_name=display_name, avatar_url=avatar_url,
                                           last_login_at=datetime.now(timezone.utc)))
                await session.flush()
                return user

    user = User(id=await next_user_id(session), full_name=display_name or "", username=None)
    session.add(user)
    await session.flush()
    session.add(MobileIdentity(phone="", user_id=user.id, provider="google", subject=subject, email=email,
                               display_name=display_name, avatar_url=avatar_url,
                               last_login_at=datetime.now(timezone.utc)))
    await session.flush()
    return user


async def create_otp(session: AsyncSession, phone: str, code: str, ttl_seconds: int,
                     provider: str = "sms", ip: str | None = None) -> OtpCode:
    """Store the hashed code. The plain code is only ever delivered by SMS."""
    salt = secrets.token_hex(8)
    otp = OtpCode(phone=phone, code_hash=f"{salt}:{hash_otp(code, salt)}", provider=provider, request_ip=ip,
                  expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds))
    session.add(otp)
    await session.flush()
    return otp


async def recent_otp_count(session: AsyncSession, phone: str, hours: int = 1) -> int:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    return int(
        await session.scalar(
            select(func.count(OtpCode.id)).where(OtpCode.phone == phone, OtpCode.created_at >= since)
        )
        or 0
    )


async def consume_otp(session: AsyncSession, phone: str, code: str) -> bool:
    """Check the code against the newest unconsumed, unexpired OTP for the phone."""
    row = (
        await session.execute(
            select(OtpCode)
            .where(OtpCode.phone == phone, OtpCode.consumed_at.is_(None))
            .order_by(OtpCode.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.expires_at < datetime.now(timezone.utc):
        return False
    if row.attempts >= OTP_MAX_ATTEMPTS:
        return False
    if ":" not in row.code_hash:
        return False
    salt, expected = row.code_hash.split(":", 1)
    if not hmac.compare_digest(expected, hash_otp(code, salt)):
        row.attempts += 1
        await session.flush()
        return False
    row.consumed_at = datetime.now(timezone.utc)
    await session.flush()
    return True


def normalize_phone(raw: str) -> str:
    """Iranian phone numbers -> 09xxxxxxxxx."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "0" + digits
    elif digits.startswith("0") and len(digits) == 11:
        pass
    return digits

# =====================================================================================
# email + password
# =====================================================================================

EMAIL_MIN_PASSWORD = 8
EMAIL_MAX_ATTEMPTS = 5
EMAIL_LOCK_MINUTES = 15


def normalize_email(raw: str) -> str:
    """Lower-cased, trimmed email address."""
    return (raw or "").strip().lower()


def validate_email(raw: str) -> str:
    """Return an empty string when the address is usable, otherwise a Persian error message."""
    email = normalize_email(raw)
    if not email:
        return "ایمیل را وارد کنید."
    if len(email) > 254 or "@" not in email or email.startswith("@") or email.endswith("@"):
        return "ایمیل معتبر نیست."
    local, _, domain = email.partition("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return "ایمیل معتبر نیست."
    return ""


def validate_password(raw: str) -> str:
    """Return an empty string when the password is strong enough, otherwise a Persian error message."""
    password = raw or ""
    if len(password) < EMAIL_MIN_PASSWORD:
        return f"رمز عبور باید حداقل {EMAIL_MIN_PASSWORD} کاراکتر باشد."
    if len(password) > 72:
        return "رمز عبور خیلی بلند است."
    if password.isdigit() or password.isalpha():
        return "رمز عبور باید هم حرف و هم عدد داشته باشد."
    return ""


async def find_email_identity(session: AsyncSession, email: str):
    """The email identity behind an address, if it exists."""
    from app.db.models import WebIdentity

    return (
        await session.execute(
            select(WebIdentity).where(
                WebIdentity.provider == "email",
                WebIdentity.subject == normalize_email(email),
            )
        )
    ).scalar_one_or_none()


async def create_email_user(session: AsyncSession, email: str, password: str,
                            display_name: str = "") -> User:
    """Register a brand-new account with an email address and a password."""
    from app.db.models import WebIdentity

    email = normalize_email(email)
    user = User(id=await next_user_id(session), full_name=display_name or email.split("@")[0],
                username=None)
    session.add(user)
    await session.flush()
    session.add(WebIdentity(user_id=user.id, provider="email", subject=email, email=email,
                             password_hash=hash_password(password), display_name=display_name or None,
                             is_admin=False, last_login_at=datetime.now(timezone.utc)))
    await session.flush()
    return user


async def set_email_password(session: AsyncSession, email: str, password: str) -> None:
    """Replace the password of an existing email account."""
    identity = await find_email_identity(session, email)
    if identity is None:
        raise AuthError("not_found", "حسابی با این ایمیل وجود ندارد.")
    identity.password_hash = hash_password(password)


async def email_login(session: AsyncSession, email: str, password: str,
                      app: "App | None" = None) -> User:
    """Check an email + password pair and return the user behind it."""
    if app is not None:
        count, ttl = await _rate_state(app, f"email:{normalize_email(email)}", EMAIL_LOCK_MINUTES * 60)
        if count >= EMAIL_MAX_ATTEMPTS and ttl > 0:
            raise AuthError("rate_limit",
                            f"تلاش‌های ناموفق زیاد بود. {ttl // 60 + 1} دقیقه دیگر دوباره تلاش کنید.",
                            status=429)
    identity = await find_email_identity(session, email)
    if identity is None:
        # Spend the same time as a real check, so the answer does not reveal whether
        # the address exists.
        verify_password(password, hash_password("dummy-password"))
        raise AuthError("bad_credentials", "ایمیل یا رمز عبور اشتباه است.")
    if identity.is_blocked:
        raise AuthError("blocked", "این حساب موقتاً مسدود شده است.", status=403)
    if identity.locked_until and identity.locked_until > datetime.now(timezone.utc):
        left = int((identity.locked_until - datetime.now(timezone.utc)).total_seconds()) // 60 + 1
        raise AuthError("locked", f"حساب موقتاً قفل است. {left} دقیقه دیگر تلاش کنید.", status=429)
    if not verify_password(password, identity.password_hash):
        identity.failed_attempts = (identity.failed_attempts or 0) + 1
        await session.flush()
        if app is not None:
            await _bump_rate(app, f"email:{normalize_email(email)}", EMAIL_MAX_ATTEMPTS,
                             EMAIL_LOCK_MINUTES * 60)
        raise AuthError("bad_credentials", "ایمیل یا رمز عبور اشتباه است.")
    identity.failed_attempts = 0
    identity.locked_until = None
    identity.last_login_at = datetime.now(timezone.utc)
    await session.flush()
    user = await session.get(User, identity.user_id)
    if user is None:
        raise AuthError("not_found", "حساب یافت نشد.")
    return user

# =====================================================================================
# rate limiting (Redis)
# =====================================================================================

_RATE_PREFIX = "vipbot:auth:fail:"


async def _bump_rate(app: App, bucket: str, limit: int, window: int) -> int:
    """Count the failures in the window and return the new count (0 when Redis is absent)."""
    if app is None or app.redis is None:
        return 0
    try:
        key = f"{_RATE_PREFIX}{bucket}"
        count = await app.redis.incr(key)
        if count == 1:
            await app.redis.expire(key, window)
        return int(count)
    except Exception:
        return 0


async def _rate_state(app: App, bucket: str, window: int) -> tuple[int, int]:
    """Return (count, seconds left) for the bucket."""
    if app is None or app.redis is None:
        return 0, 0
    try:
        key = f"{_RATE_PREFIX}{bucket}"
        count = int(await app.redis.get(key) or 0)
        ttl = int(await app.redis.ttl(key) or 0)
        return count, max(ttl, 0)
    except Exception:
        return 0, 0
