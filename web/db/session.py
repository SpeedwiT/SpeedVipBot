"""Async database session + Redis for the website, built on the bot's own engine helpers.

The website shares the bot's database and Redis, so it reuses `app.db.session.create_engine` /
`create_session_factory` (same pool settings, same URL). This keeps the schema and connection behaviour
identical to the bot and lets the site run even when the bot process is not.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings as get_bot_settings

_settings = get_bot_settings()
# Same database as the bot, but the web engine omits pool_pre_ping: under ASGI the pre-ping can run on a
# different event loop than the checked-out asyncpg connection and raise a cross-loop error. A plain pool
# with recycle is correct for a long-running web worker.
engine = create_async_engine(
    _settings.database_url, pool_size=10, max_overflow=20, pool_recycle=1800
)
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

redis = Redis.from_url(_settings.redis_url(), decode_responses=True)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with Session() as session:
        yield session
