"""Custom aiogram filters."""

from __future__ import annotations

from aiogram.enums import ChatType
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message, TelegramObject


class IsAdmin(Filter):
    """True for admins (`is_admin` is injected by UserMiddleware)."""

    async def __call__(self, event: TelegramObject, is_admin: bool = False) -> bool:
        return is_admin


class IsPrivate(Filter):
    async def __call__(self, event: TelegramObject) -> bool:
        if isinstance(event, Message):
            return event.chat.type == ChatType.PRIVATE
        if isinstance(event, CallbackQuery):
            return event.message is None or event.message.chat.type == ChatType.PRIVATE
        return False
