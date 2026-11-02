"""Password reset tokens, stored in the shared Redis with a short TTL."""

from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebIdentity

from web.db.session import redis

_PREFIX = "web:pwreset:"
TTL = 3600  # one hour


async def create(session: AsyncSession, email: str) -> tuple[str, WebIdentity] | None:
    """Make a reset token for the email provider identity of `email`, or None if there is none."""
    email = email.strip().lower()
    identity = (
        await session.execute(
            select(WebIdentity).where(WebIdentity.provider == "email", WebIdentity.subject == email)
        )
    ).scalar_one_or_none()
    if identity is None:
        return None
    token = secrets.token_urlsafe(32)
    try:
        await redis.set(_PREFIX + token, str(identity.id), ex=TTL)
    except Exception:
        return None
    return token, identity


async def identity_id(token: str) -> int | None:
    try:
        raw = await redis.get(_PREFIX + token)
    except Exception:
        return None
    return int(raw) if raw else None


async def consume(token: str) -> None:
    try:
        await redis.delete(_PREFIX + token)
    except Exception:
        pass
