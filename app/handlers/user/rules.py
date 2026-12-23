"""User: Bot Rules acceptance callback (RulesCB prefix='rules')."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.services import rules as rules_svc

router = Router(name="user.rules")


class RulesCB(CallbackData, prefix="rules"):
    action: str  # accept


@router.callback_query(RulesCB.filter(F.action == "accept"))
async def cb_accept_rules(
    call: CallbackQuery, app: App, session: AsyncSession, user: User, is_admin: bool = False
) -> None:
    await rules_svc.accept(app, user.id)
    await call.answer("✅ قوانین تایید شد! خوش آمدید.", show_alert=True)
    from app.handlers.user.start import show_main_menu

    await show_main_menu(call, app, session, is_admin)
