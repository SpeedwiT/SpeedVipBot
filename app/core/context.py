"""`App`: the shared services object injected into every handler (parameter name `app`) and job.

Handlers get it as `async def handler(call: CallbackQuery, app: App, session: AsyncSession, user: User)`.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import aiohttp
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.core.security import Cipher
from app.db.models import Admin
from app.services.emoji import EmojiService
from app.services.settings import SettingsService

logger = logging.getLogger(__name__)

ADMIN_CACHE_TTL = 30.0
# Set (with a TTL) while a backup is being restored: every update is answered with common.RESTORING
# before any database access (see DbSessionMiddleware). Owner of restores: app.services.backup.
RESTORE_FLAG_KEY = "vipbot:restore:running"


class JobQueue(Protocol):
    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any: ...


@dataclass
class App:
    config: Settings
    session_factory: async_sessionmaker[AsyncSession]
    cipher: Cipher
    settings: SettingsService
    emoji: EmojiService
    redis: Redis
    queue: JobQueue | None = None  # arq pool; None in tests or when Redis queue is unavailable
    fsm_storage: Any = None  # the dispatcher's FSM storage (troubleshooting reads/resets a user's form state)
    dp: Any = None  # the Dispatcher (used to re-dispatch reply-keyboard taps as menu callbacks)
    _http: aiohttp.ClientSession | None = field(default=None, repr=False)
    _admins: frozenset[int] = field(default=frozenset(), repr=False)
    _admins_at: float = field(default=0.0, repr=False)

    # ---- admins ----

    async def admin_ids(self) -> frozenset[int]:
        """Super admins from .env, admins added in the panel and logged-in creators (see botlicense)."""
        if time.monotonic() - self._admins_at > ADMIN_CACHE_TTL:
            async with self.session_factory() as session:
                rows = (await session.execute(select(Admin.user_id))).scalars().all()
            creators = await self.settings.get("creator_ids") or []
            demoted = frozenset(int(x) for x in (await self.settings.get("bot_demoted") or []))
            # .env super admins, panel admins and creators, minus anyone an ownership transfer demoted.
            self._admins = ((self.config.admin_ids | frozenset(rows) | frozenset(int(x) for x in creators)) - demoted)
            self._admins_at = time.monotonic()
        return self._admins

    async def is_admin(self, user_id: int | None) -> bool:
        return user_id is not None and user_id in await self.admin_ids()

    def invalidate_admins(self) -> None:
        self._admins_at = 0.0

    # ---- HTTP ----

    @property
    def http(self) -> aiohttp.ClientSession:
        """Shared HTTP client for panel APIs, payment gateways and the AI provider."""
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        return self._http

    # ---- background jobs ----

    async def enqueue(self, function: str, *args: Any, **kwargs: Any) -> bool:
        if self.queue is None:
            logger.warning("Job queue unavailable; job %s not queued", function)
            return False
        await self.queue.enqueue_job(function, *args, **kwargs)
        return True

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()


def build_app(
    config: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: JobQueue | None = None,
) -> App:
    cipher = Cipher(config.secret_key.get_secret_value())
    settings = SettingsService(session_factory, cipher)
    emoji = EmojiService(session_factory, settings)
    return App(
        config=config,
        session_factory=session_factory,
        cipher=cipher,
        settings=settings,
        emoji=emoji,
        redis=redis,
        queue=queue,
    )
