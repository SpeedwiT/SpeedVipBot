"""Incoming-update middlewares.

Order (outer -> inner): Throttling -> DbSession -> User -> BotLicense (app.middlewares.botlicense) ->
ForceJoin.
Handlers receive: `app: App`, `session: AsyncSession`, `user: User` (private chats), `is_admin: bool`.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, TelegramObject, Update
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RESTORE_FLAG_KEY, App
from app.db.compat import dialect_name, upsert_insert
from app.db.models import User
from app.keyboards.common import ForceJoinCB
from app.services.force_join import (
    JOIN_CACHE_SECONDS,
    force_join_keyboard,
    missing_channels,
    restore_user_from_force_join,
)
from app.services.settings import K
from app.texts import common

logger = logging.getLogger(__name__)

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


def _event_user_and_chat(event: TelegramObject) -> tuple[Any, Any]:
    if isinstance(event, Message):
        return event.from_user, event.chat
    if isinstance(event, CallbackQuery):
        return event.from_user, event.message.chat if event.message else None
    return getattr(event, "from_user", None), getattr(event, "chat", None)


class ThrottlingMiddleware(BaseMiddleware):
    """Drops updates from users who send more than `limit` updates per `window` seconds."""

    def __init__(self, limit: int = 8, window: float = 3.0) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[int, list[float]] = {}

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        from_user, chat = _event_user_and_chat(event)
        if from_user is None or (chat is not None and chat.type != ChatType.PRIVATE):
            return await handler(event, data)
        now = time.monotonic()
        hits = [t for t in self._hits.get(from_user.id, []) if now - t < self.window]
        hits.append(now)
        self._hits[from_user.id] = hits
        if len(self._hits) > 10_000:  # keep memory bounded
            self._hits = {uid: h for uid, h in self._hits.items() if h and now - h[-1] < self.window}
        if len(hits) > self.limit:
            if isinstance(event, CallbackQuery):
                await event.answer(common.THROTTLED)
            return None
        return await handler(event, data)


class DbSessionMiddleware(BaseMiddleware):
    """One AsyncSession per update; committed if the handler succeeds, rolled back otherwise.
    While a backup restore is running (Redis flag) updates are answered without touching the DB."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        app: App = data["app"]
        if await _restoring(app):
            await _reply(event, common.RESTORING)
            return None
        async with app.session_factory() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
            except Exception:
                await session.rollback()
                raise
            import asyncio
            from sqlalchemy.exc import OperationalError

            for attempt in range(5):
                try:
                    await session.commit()
                    break
                except OperationalError as exc:
                    if "database is locked" not in str(exc).lower() or attempt >= 4:
                        await session.rollback()
                        raise
                    await asyncio.sleep(0.1 * (attempt + 1))
            return result


_LAST_SEEN_TOUCH: dict[int, float] = {}
_LAST_SEEN_INTERVAL = 60.0
_RESTORE_CACHE: tuple[float, bool] = (0.0, False)
_RESTORE_CACHE_TTL = 2.0


class UserMiddleware(BaseMiddleware):
    """Registers/updates the user, blocks banned users and enforces maintenance mode."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        app: App = data["app"]
        session: AsyncSession = data["session"]
        from_user, chat = _event_user_and_chat(event)
        if from_user is None or from_user.is_bot:
            return await handler(event, data)

        is_admin = await app.is_admin(from_user.id)
        data["is_admin"] = is_admin
        if chat is not None and chat.type != ChatType.PRIVATE:
            return await handler(event, data)  # groups (support chat): no registration

        full_name = (from_user.full_name or "")[:256]
        now_mono = time.monotonic()
        last_touch = _LAST_SEEN_TOUCH.get(from_user.id, 0.0)
        user = await session.get(User, from_user.id)
        is_new = False
        needs_write = (
            user is None
            or user.username != from_user.username
            or (user.full_name or "") != full_name
            or (now_mono - last_touch) >= _LAST_SEEN_INTERVAL
        )
        if needs_write:
            stmt = upsert_insert(session, User).values(id=from_user.id, username=from_user.username, full_name=full_name)
            stmt = stmt.on_conflict_do_update(
                index_elements=[User.id],
                set_={"username": stmt.excluded.username, "full_name": stmt.excluded.full_name, "last_seen_at": stmt.excluded.last_seen_at},
            ).returning(User.id, (User.created_at == User.last_seen_at).label("is_new"))
            row = (await session.execute(stmt)).one()
            is_new = bool(row.is_new)
            user = await session.get(User, from_user.id, populate_existing=True)
            if dialect_name(session) == "sqlite":
                # Release SQLite's single writer lock before running downstream handlers/services.
                await session.commit()
            _LAST_SEEN_TOUCH[from_user.id] = now_mono
            if len(_LAST_SEEN_TOUCH) > 10_000:
                cutoff = now_mono - _LAST_SEEN_INTERVAL
                _LAST_SEEN_TOUCH.clear()
                _LAST_SEEN_TOUCH[from_user.id] = now_mono
        data["user"] = user
        data["is_new_user"] = is_new

        if user.is_banned and not is_admin:
            await _reply(event, common.BANNED)
            return None
        if not is_admin and await app.settings.get(K.MAINTENANCE):
            await _reply(event, common.MAINTENANCE)
            return None
        return await handler(event, data)


async def _restoring(app: App) -> bool:
    global _RESTORE_CACHE
    now_mono = time.monotonic()
    cached_at, cached_val = _RESTORE_CACHE
    if now_mono - cached_at < _RESTORE_CACHE_TTL:
        return cached_val
    try:
        val = bool(await app.redis.exists(RESTORE_FLAG_KEY))
        _RESTORE_CACHE = (now_mono, val)
        return val
    except Exception:  # Redis hiccup: never block the bot because of this check
        logger.warning("Could not check the restore flag", exc_info=True)
        return False


async def _reply(event: TelegramObject, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        if isinstance(event, CallbackQuery):
            await event.answer(text if len(text) <= 200 else text[:197] + "…", show_alert=True)
        elif isinstance(event, Message):
            await event.answer(text, reply_markup=markup)
    except TelegramAPIError:
        pass


class ForceJoinMiddleware(BaseMiddleware):
    """Asks users to join the configured channels. Never blocks /start for non-suspended users,
    the join check button itself, or admins. Users temporarily suspended after leaving sponsor channels
    are blocked everywhere (including /start) until they rejoin."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        user: User | None = data.get("user")
        if user is None or data.get("is_admin"):
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and event.data and event.data.startswith(ForceJoinCB.__prefix__ + ":"):
            return await handler(event, data)
        app: App = data["app"]
        session: AsyncSession = data["session"]
        if not await app.settings.get(K.FORCE_JOIN_ENABLED):
            if user.force_join_suspended:
                await restore_user_from_force_join(app, session, user)
            return await handler(event, data)
        is_start = isinstance(event, Message) and event.text and event.text.split(maxsplit=1)[0].split("@")[0] == "/start"
        if is_start and not user.force_join_suspended:
            return await handler(event, data)
        missing = await missing_channels(
            app, data["bot"], session, user.id, use_cache=not user.force_join_suspended
        )
        if not missing:
            if user.force_join_suspended:
                await restore_user_from_force_join(app, session, user)
            elif not user.is_joined:
                await session.execute(update(User).where(User.id == user.id).values(is_joined=True))
            return await handler(event, data)
        prompt = common.FORCE_JOIN_SUSPENDED_SCREEN if user.force_join_suspended else common.FORCE_JOIN
        markup = force_join_keyboard(missing)
        if isinstance(event, CallbackQuery):
            await event.answer(common.NOT_JOINED_YET, show_alert=True)
            if isinstance(event.message, Message):
                try:
                    await event.message.edit_text(prompt, reply_markup=markup)
                except TelegramAPIError:
                    await event.message.answer(prompt, reply_markup=markup)
        elif isinstance(event, Message):
            await event.answer(prompt, reply_markup=markup)
        return None


def unwrap_update(update: Update) -> TelegramObject | None:
    return update.event


class MenuGuardMiddleware(BaseMiddleware):
    """Blocks main-menu sections the owner turned off (app.services.menu_items). Inner middleware: runs
    after UserMiddleware set `is_admin`. Admins pass through; a user who taps a hidden button from an old
    message is answered and sent back to the main menu."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        from aiogram.types import CallbackQuery

        from app.keyboards.common import MenuCB
        from app.services import menu_items

        if isinstance(event, CallbackQuery) and data.get("is_admin") and event.data:
            from app.services import admin_perms

            section = admin_perms.callback_section(event.data)
            if section and not await admin_perms.is_allowed(data["app"], event.from_user.id, section):
                with contextlib.suppress(Exception):
                    await event.answer("⛔️ شما به این بخش دسترسی ندارید.", show_alert=True)
                return None

        if isinstance(event, CallbackQuery) and not data.get("is_admin") and event.data:
            try:
                parsed = MenuCB.unpack(event.data)
            except (TypeError, ValueError):
                parsed = None
            if parsed is not None and not await menu_items.action_enabled(data["app"], parsed.action):
                from app.handlers.user.start import show_main_menu
                from app.texts import common

                with contextlib.suppress(Exception):
                    await event.answer(common.MENU_ITEM_OFF, show_alert=True)
                session = data.get("session")
                if session is not None:
                    await show_main_menu(event, data["app"], session, False)
                return None
        return await handler(event, data)
