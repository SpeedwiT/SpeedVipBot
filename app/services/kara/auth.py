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
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MobileIdentity, OtpCode, User

TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days
OTP_MAX_ATTEMPTS = 5
OTP_RATE_LIMIT = 3  # codes per phone per hour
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
    otp = OtpCode(phone=phone, code_hash=hash_otp(code, salt), provider=provider, request_ip=ip,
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
    salt = row.code_hash[:16]
    if not hmac.compare_digest(row.code_hash, hash_otp(code, salt)):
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
