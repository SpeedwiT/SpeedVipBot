"""Authentication: Google, Telegram and email/password, all linked to the shared `users` table.

A person can sign in with several providers and still share one wallet and order history. Telegram login
reuses the real Telegram id (so it is the SAME account as in the bot). Google/email accounts get a
site-minted id in a high range that never collides with Telegram ids; if their email matches an account
that already exists, the new identity is linked to it instead of making a duplicate.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, WebIdentity

SITE_ID_BASE = 7_000_000_000_000  # site-minted user ids start here (above any Telegram id)


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(raw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(raw: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(raw.encode()[:72], hashed.encode())
    except ValueError:
        return False


async def _next_site_id(session: AsyncSession) -> int:
    top = (await session.execute(select(func.max(User.id)).where(User.id >= SITE_ID_BASE))).scalar()
    return int(top) + 1 if top else SITE_ID_BASE


async def _by_identity(session: AsyncSession, provider: str, subject: str) -> WebIdentity | None:
    return (
        await session.execute(
            select(WebIdentity).where(WebIdentity.provider == provider, WebIdentity.subject == subject)
        )
    ).scalar_one_or_none()


async def _by_email(session: AsyncSession, email: str) -> WebIdentity | None:
    return (
        await session.execute(
            select(WebIdentity).where(WebIdentity.email == email.lower()).order_by(WebIdentity.id).limit(1)
        )
    ).scalar_one_or_none()


async def resolve(
    session: AsyncSession, *, provider: str, subject: str, email: str | None = None,
    display_name: str | None = None, avatar_url: str | None = None, telegram_id: int | None = None,
    password_hash: str | None = None,
) -> tuple[User, WebIdentity]:
    """Find or create the shared user for a provider identity, linking by email where possible."""
    identity = await _by_identity(session, provider, subject)
    if identity is not None:
        user = await session.get(User, identity.user_id)
        if user is not None:
            _touch(identity, display_name, avatar_url)
            await session.flush()
            return user, identity

    user: User | None = None
    if telegram_id is not None:  # Telegram login: unify with the bot account of the same id
        user = await session.get(User, telegram_id)
        if user is None:
            user = User(id=telegram_id, full_name=display_name or "", username=None)
            session.add(user)
            await session.flush()
    elif email:  # link a new Google/email identity to an existing account with the same email
        other = await _by_email(session, email)
        if other is not None:
            user = await session.get(User, other.user_id)

    if user is None:
        user = User(id=await _next_site_id(session), full_name=display_name or "")
        session.add(user)
        await session.flush()

    identity = WebIdentity(
        user_id=user.id, provider=provider, subject=subject, email=email.lower() if email else None,
        display_name=display_name, avatar_url=avatar_url, password_hash=password_hash,
    )
    session.add(identity)
    await session.flush()
    return user, identity


def _touch(identity: WebIdentity, display_name: str | None, avatar_url: str | None) -> None:
    if display_name:
        identity.display_name = display_name
    if avatar_url:
        identity.avatar_url = avatar_url
    identity.last_login_at = datetime.now(timezone.utc)


# --------------------------------------------------------------------------- Telegram login widget

def verify_telegram_login(data: dict[str, str], bot_token: str, *, max_age: int = 86400) -> bool:
    """Verify the signature of Telegram's login widget payload (https://core.telegram.org/widgets/login)."""
    received = data.get("hash", "")
    if not received or not bot_token:
        return False
    pairs = sorted(f"{k}={v}" for k, v in data.items() if k != "hash")
    secret = hashlib.sha256(bot_token.encode()).digest()
    expected = hmac.new(secret, "\n".join(pairs).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return False
    try:
        return (time.time() - int(data.get("auth_date", "0"))) < max_age
    except ValueError:
        return False
