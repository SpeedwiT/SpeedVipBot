"""Screen rendering that follows the UI rule: a button click edits the current message in place
(or replaces it with a new message + a brand-new keyboard); old menus are never left behind.

Use `render()` for every menu/screen. For plain conversational output (AI answers, ticket messages)
send normally with `message.answer()`.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from app.core.context import App

logger = logging.getLogger(__name__)

_KEY = "vipbot:screen:{chat_id}"
_TTL = 7 * 24 * 3600


async def _remember(app: App, chat_id: int, message_id: int) -> None:
    with contextlib.suppress(Exception):
        await app.redis.set(_KEY.format(chat_id=chat_id), message_id, ex=_TTL)


async def _previous(app: App, chat_id: int) -> int | None:
    try:
        value = await app.redis.get(_KEY.format(chat_id=chat_id))
    except Exception:
        return None
    return int(value) if value else None


async def remember_screen(app: App, chat_id: int, message_id: int) -> None:
    """Register a message sent outside `render()` (video/document screens) as the chat's current screen."""
    await _remember(app, chat_id, message_id)


async def forget_screen(app: App, chat_id: int) -> None:
    with contextlib.suppress(Exception):
        await app.redis.delete(_KEY.format(chat_id=chat_id))


async def _send(
    target: Message, text: str, markup: InlineKeyboardMarkup | None, photo: str | bytes | None
) -> Message:
    if photo is not None:
        media = BufferedInputFile(photo, filename="image.png") if isinstance(photo, bytes) else photo
        return await target.bot.send_photo(target.chat.id, media, caption=text, reply_markup=markup)
    return await target.bot.send_message(target.chat.id, text, reply_markup=markup)


async def _safe_answer_cb(call: CallbackQuery) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()


async def render(
    event: Message | CallbackQuery,
    app: App,
    text: str,
    markup: InlineKeyboardMarkup | None = None,
    *,
    photo: str | bytes | None = None,
    delete_user_message: bool = False,
) -> Message:
    """Show a screen.

    * CallbackQuery: edit the clicked message (text screens); if it cannot be edited (media, too old)
      delete it and send a new one. The callback query is answered concurrently.
    * Message (the user typed something / sent a command): delete the previous screen of this chat
      and send a new one concurrently. `delete_user_message=True` also deletes the user's message.
    """
    import asyncio

    if isinstance(event, CallbackQuery):
        answer_task = asyncio.create_task(_safe_answer_cb(event))
        message = event.message
        try:
            if isinstance(message, Message):
                if photo is None and (message.text is not None or getattr(message, "rich_message", None) is not None):
                    try:
                        edited = await message.edit_text(text, reply_markup=markup)
                        result = edited if isinstance(edited, Message) else message
                        if result.message_id != message.message_id:
                            await _remember(app, message.chat.id, result.message_id)
                        return result
                    except TelegramBadRequest as exc:
                        if "not modified" in str(exc).lower():
                            return message
                        logger.debug("Edit failed (%s); sending a new screen", exc)
                with contextlib.suppress(TelegramBadRequest):
                    await message.delete()
                new = await _send(message, text, markup, photo)
                await _remember(app, new.chat.id, new.message_id)
                return new
            # Inaccessible (very old) message: send a fresh screen.
            chat_id = event.from_user.id
            new = (
                await event.bot.send_photo(chat_id, photo if isinstance(photo, str) else BufferedInputFile(photo, "image.png"), caption=text, reply_markup=markup)
                if photo is not None
                else await event.bot.send_message(chat_id, text, reply_markup=markup)
            )
            await _remember(app, chat_id, new.message_id)
            return new
        finally:
            if not answer_task.done():
                await answer_task

    previous = await _previous(app, event.chat.id)
    bg_tasks: list[asyncio.Task] = []
    if previous and previous != event.message_id:
        async def _del_prev() -> None:
            with contextlib.suppress(TelegramBadRequest):
                await event.bot.delete_message(event.chat.id, previous)
        bg_tasks.append(asyncio.create_task(_del_prev()))
    if delete_user_message:
        async def _del_user() -> None:
            with contextlib.suppress(TelegramBadRequest):
                await event.delete()
        bg_tasks.append(asyncio.create_task(_del_user()))
    new = await _send(event, text, markup, photo)
    await _remember(app, new.chat.id, new.message_id)
    for task in bg_tasks:
        if not task.done():
            await task
    return new
