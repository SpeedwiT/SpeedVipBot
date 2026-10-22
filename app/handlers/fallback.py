"""Last router: expired buttons and unexpected input."""

from __future__ import annotations

import contextlib

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsPrivate
from app.handlers.user.start import show_main_menu
from app.texts import common

router = Router(name="fallback")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())


@router.callback_query()
async def unknown_callback(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, is_admin: bool = False) -> None:
    with contextlib.suppress(TelegramAPIError):
        await call.answer(common.EXPIRED_BUTTON)
    await state.clear()
    await show_main_menu(call, app, session, is_admin)


@router.message()
async def unknown_message(message: Message, state: FSMContext, app: App, session: AsyncSession, is_admin: bool = False) -> None:
    if await state.get_state() is not None:
        # In a form, but the input type was wrong (e.g. a sticker instead of text).
        await message.answer(common.SEND_TEXT)
        return
    await show_main_menu(message, app, session, is_admin)
