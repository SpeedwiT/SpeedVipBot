"""Premium emoji mapping + button color mode, cached for the outgoing-message transform."""

from __future__ import annotations

import time

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import EmojiReplacement
from app.services.settings import K, SettingsService
from app.ui.emoji import COLOR_MODES, EMPTY, EmojiMap, UiStyle, normalize_emoji

CACHE_TTL = 30.0


class EmojiService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], settings: SettingsService) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._map: EmojiMap = EMPTY
        self._loaded_at = 0.0
        self.enabled = True  # turned off automatically if Telegram rejects custom emojis

    async def current(self) -> UiStyle:
        """Premium emojis, color mode and button theme for the transform (cached)."""
        if time.monotonic() - self._loaded_at > CACHE_TTL:
            await self.reload()
        mode = await self._settings.get(K.BUTTON_COLOR_MODE)
        if mode not in COLOR_MODES:
            mode = "native"
        theme = await self._settings.get(K.BUTTON_THEME) or {}
        return UiStyle(emojis=self._map if self.enabled else EMPTY, color_mode=mode, theme=dict(theme))

    async def reload(self) -> None:
        async with self._session_factory() as session:
            rows = (await session.execute(select(EmojiReplacement))).scalars().all()
        self._map = EmojiMap.build({row.emoji: row.custom_emoji_id for row in rows})
        self._loaded_at = time.monotonic()

    async def list(self) -> list[EmojiReplacement]:
        async with self._session_factory() as session:
            return list((await session.execute(select(EmojiReplacement).order_by(EmojiReplacement.id))).scalars())

    async def upsert(self, emoji: str, custom_emoji_id: str) -> None:
        key = normalize_emoji(emoji)
        async with self._session_factory() as session:
            existing = (
                await session.execute(select(EmojiReplacement).where(EmojiReplacement.emoji == key))
            ).scalar_one_or_none()
            if existing:
                existing.custom_emoji_id = custom_emoji_id
            else:
                session.add(EmojiReplacement(emoji=key, custom_emoji_id=custom_emoji_id))
            await session.commit()
        self.enabled = True
        await self.reload()

    async def remove(self, replacement_id: int) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(EmojiReplacement).where(EmojiReplacement.id == replacement_id))
            await session.commit()
        await self.reload()
