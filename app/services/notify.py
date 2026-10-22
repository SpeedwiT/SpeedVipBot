"""Sending messages safely, and notifying the admin team."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, Message

from app.core.context import App
from app.services.settings import K

logger = logging.getLogger(__name__)


async def safe_send(
    bot: Bot,
    chat_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    photo: str | bytes | None = None,
    document: str | None = None,
    **kwargs: Any,
) -> Message | None:
    """Send text (or a photo/document with caption); returns None if the chat blocked the bot."""
    for attempt in range(3):
        try:
            if photo is not None:
                media = BufferedInputFile(photo, filename="image.png") if isinstance(photo, bytes) else photo
                return await bot.send_photo(chat_id, media, caption=text, reply_markup=reply_markup, **kwargs)
            if document is not None:
                return await bot.send_document(chat_id, document, caption=text, reply_markup=reply_markup, **kwargs)
            return await bot.send_message(chat_id, text, reply_markup=reply_markup, **kwargs)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 0.5)
        except TelegramForbiddenError:
            return None
        except TelegramBadRequest as exc:
            logger.warning("Could not send to %s: %s", chat_id, exc)
            return None
    return None


async def admin_targets(app: App) -> list[int]:
    """Where admin notifications go: the support group if configured, otherwise every admin's PM."""
    support_chat = await app.settings.get(K.SUPPORT_CHAT_ID)
    if support_chat:
        return [int(support_chat)]
    return sorted(await app.admin_ids())


async def notify_admins(
    bot: Bot,
    app: App,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    photo: str | bytes | None = None,
    document: str | None = None,
) -> list[Message]:
    sent: list[Message] = []
    for chat_id in await admin_targets(app):
        message = await safe_send(bot, chat_id, text, reply_markup, photo=photo, document=document)
        if message is not None:
            sent.append(message)
    return sent
