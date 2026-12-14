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
        self._rows: dict[str, tuple[int, str]] = {}  # emoji -> (row id, custom emoji id)
        self._loaded_at = 0.0
        self.enabled = True
        # Emojis Telegram rejected (invalid / unusable custom emoji): left out until edited or re-added, so
        # one bad emoji never turns all the others off. emoji -> reason
        self.blocked: dict[str, str] = {}

    async def current(self) -> UiStyle:
        """Premium emojis, color mode and button theme for the transform (cached)."""
        if time.monotonic() - self._loaded_at > CACHE_TTL:
            await self.reload()
        mode = await self._settings.get(K.BUTTON_COLOR_MODE)
        if mode not in COLOR_MODES:
            mode = "native"
        theme = await self._settings.get(K.BUTTON_THEME) or {}
        rich_ui = bool(await self._settings.get(K.RICH_UI_ENABLED))
        raw_colored = await self._settings.get(K.COLORED_BUTTONS)
        colored_buttons = True if raw_colored is None else bool(raw_colored)
        color_scheme = str(await self._settings.get(K.COLOR_SCHEME) or "default")
        return UiStyle(
            emojis=self._map if self.enabled else EMPTY,
            color_mode=mode,
            theme=dict(theme),
            rich_ui=rich_ui,
            colored_buttons=colored_buttons,
            color_scheme=color_scheme,
        )

    async def reload(self) -> None:
        async with self._session_factory() as session:
            rows = (await session.execute(select(EmojiReplacement))).scalars().all()
        self._rows = {normalize_emoji(row.emoji): (row.id, row.custom_emoji_id) for row in rows}
        self._rebuild()
        self._loaded_at = time.monotonic()

    def _rebuild(self) -> None:
        self._map = EmojiMap.build({k: v for k, (_, v) in self._rows.items() if k not in self.blocked})

    def block(self, emojis: list[str], reason: str) -> None:
        for emoji in emojis:
            self.blocked[normalize_emoji(emoji)] = reason[:300]
        self._rebuild()

    def emojis_for_ids(self, custom_ids: set[str]) -> list[str]:
        return [k for k, (_, v) in self._rows.items() if v in custom_ids]

    def newest(self, emojis: list[str]) -> str | None:
        """The most recently added of `emojis` (the usual suspect when a message is suddenly refused)."""
        known = [e for e in emojis if e in self._rows]
        return max(known, key=lambda e: self._rows[e][0]) if known else None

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
        self.blocked.pop(key, None)
        await self.reload()

    async def remove(self, replacement_id: int) -> None:
        for key, (row_id, _) in list(self._rows.items()):
            if row_id == replacement_id:
                self.blocked.pop(key, None)
        async with self._session_factory() as session:
            await session.execute(delete(EmojiReplacement).where(EmojiReplacement.id == replacement_id))
            await session.commit()
        await self.reload()
