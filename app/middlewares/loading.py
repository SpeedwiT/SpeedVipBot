"""Button-tap animated loading emoji middleware.

Shows a brief standalone animated emoji (`⏳` or admin-configured standard/premium emoji) right
below the chat action before opening the target screen, then deletes it cleanly.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.context import App
from app.services.settings import K

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]

LOADING_DELAY = 0.0
_ENTRY_COMMANDS = frozenset({"/start", "/menu", "/admin"})


def _should_animate(event: TelegramObject) -> int | None:
    """Return private `chat_id` if this update is a button/menu tap, else None."""
    if isinstance(event, CallbackQuery):
        msg = event.message
        if msg is None or msg.chat.type != ChatType.PRIVATE:
            return None
        cb_data = event.data or ""
        if cb_data == "noop" or cb_data.endswith(":noop") or ":noop:" in cb_data:
            return None
        return msg.chat.id

    if isinstance(event, Message):
        if event.chat.type != ChatType.PRIVATE:
            return None
        text = (event.text or "").strip()
        if not text.startswith("/"):
            return None
        cmd = text.split()[0].split("@", 1)[0].lower()
        return event.chat.id if cmd in _ENTRY_COMMANDS else None

    return None


class ButtonLoadingMiddleware(BaseMiddleware):
    """Briefly displays a standalone animated loading emoji before rendering button/menu targets."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        chat_id = _should_animate(event)
        if chat_id is None:
            return await handler(event, data)

        app: App | None = data.get("app")
        bot = data.get("bot") or getattr(event, "bot", None)
        if app is None or bot is None:
            return await handler(event, data)

        try:
            enabled = bool(await app.settings.get(K.BUTTON_LOADING_ENABLED))
        except Exception:
            enabled = False
        if not enabled:
            return await handler(event, data)

        try:
            emoji_text = str(await app.settings.get(K.BUTTON_LOADING_EMOJI) or "⏳").strip() or "⏳"
        except Exception:
            emoji_text = "⏳"

        loading_msg = None
        with contextlib.suppress(Exception):
            loading_msg = await bot.send_message(chat_id=chat_id, text=emoji_text, disable_notification=True)
        try:
            if loading_msg is not None and LOADING_DELAY > 0:
                await asyncio.sleep(LOADING_DELAY)
            return await handler(event, data)
        finally:
            if loading_msg is not None:
                with contextlib.suppress(Exception):
                    await bot.delete_message(chat_id=chat_id, message_id=loading_msg.message_id)
