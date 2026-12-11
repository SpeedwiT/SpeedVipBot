"""Last router: expired buttons and unexpected input."""

from __future__ import annotations

import contextlib
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsPrivate
from app.handlers.user.start import show_main_menu
from app.texts import common

logger = logging.getLogger(__name__)

router = Router(name="fallback")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())


@router.callback_query(F.data == "gb:noop")
async def noop_glass_button(call: CallbackQuery) -> None:
    with contextlib.suppress(TelegramAPIError):
        await call.answer()


@router.callback_query()
async def unknown_callback(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, is_admin: bool = False) -> None:
    # Logged so a button that unexpectedly leads back to the menu can be found in `SpeediT logs bot`.
    logger.info("Unhandled button %r from %s (state %s)", call.data, call.from_user.id, await state.get_state())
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
    logger.info("Unhandled message %r from %s", (message.text or message.content_type)[:40], message.from_user and message.from_user.id)
    await show_main_menu(message, app, session, is_admin)
