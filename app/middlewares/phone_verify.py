"""Phone verification gate middleware: requires verified Telegram contact before using the bot."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup, TelegramObject

from app.core.context import App
from app.services import phone_verify
from app.services.settings import K

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


def contact_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 ارسال شماره تماس و تایید", request_contact=True, style="danger")]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def prompt_text(iran_only: bool) -> str:
    rule = "\n🇮🇷 <i>ثبت‌نام فقط با شماره ایران (+98) امکان‌پذیر است.</i>" if iran_only else ""
    return (
        "🔐 <b>تایید شماره تماس</b>\n\n"
        "برای استفاده از امکانات ربات، لطفاً با زدن دکمه زیر شماره تماس تلگرام خود را ارسال و تایید کنید 👇"
        f"{rule}"
    )


class PhoneVerifyMiddleware(BaseMiddleware):
    """Gate private-chat usage behind Telegram contact verification when enabled."""

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        app: App | None = data.get("app")
        user = data.get("user")
        is_admin = bool(data.get("is_admin"))
        if app is None or user is None or is_admin:
            return await handler(event, data)

        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        if chat is None or chat.type != ChatType.PRIVATE:
            return await handler(event, data)

        if not await app.settings.get(K.PHONE_VERIFY_ENABLED):
            return await handler(event, data)

        # Let the user's shared contact reach phone_verify.router
        if isinstance(event, Message) and event.contact is not None:
            return await handler(event, data)

        if await phone_verify.is_verified(app, user.id):
            return await handler(event, data)

        iran_only = bool(await app.settings.get(K.PHONE_VERIFY_IRAN_ONLY))
        if isinstance(event, CallbackQuery):
            with contextlib.suppress(TelegramAPIError):
                await event.answer("📱 لطفاً ابتدا شماره تماس خود را تایید کنید.", show_alert=True)
            if event.message:
                with contextlib.suppress(TelegramAPIError):
                    await event.message.answer(prompt_text(iran_only), reply_markup=contact_keyboard())
            return None

        if isinstance(event, Message):
            with contextlib.suppress(TelegramAPIError):
                await event.answer(prompt_text(iran_only), reply_markup=contact_keyboard())
            return None

        return await handler(event, data)
