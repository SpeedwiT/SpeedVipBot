"""User: Bot Rules acceptance callback (RulesCB prefix='rules')."""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.services import rules as rules_svc

router = Router(name="user.rules")


class RulesCB(CallbackData, prefix="rules"):
    action: str  # accept


@router.callback_query(RulesCB.filter(F.action == "accept"))
async def cb_accept_rules(
    call: CallbackQuery, app: App, session: AsyncSession, bot: Bot, user: User, is_admin: bool = False
) -> None:
    await rules_svc.accept(app, user.id)
    await call.answer("✅ قوانین و مقررات تایید شد! ربات برای شما فعال شد.", show_alert=True)
    if isinstance(call.message, Message):
        with contextlib.suppress(Exception):
            await call.message.delete()
    notice = await bot.send_message(
        call.from_user.id,
        "✅ <b>قوانین و مقررات با موفقیت تایید شد.</b>\nخوش آمدید! منوی ربات برای شما فعال شد.",
    )
    from app.handlers.user.start import show_main_menu

    await show_main_menu(notice, app, session, is_admin, user=user)
