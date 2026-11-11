"""Admin: full restart of the bot (AdminCB section="restart").

Recreates every container (bot, worker, database, Redis) through the host agent installed by `vipbot`
(the same one the updater and smart troubleshooting use). Super admins and creators only."""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery

from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB, RestartCB
from app.services import botlicense as bl
from app.services import updater
from app.texts import admin as t
from app.texts import updater as ut
from app.ui.buttons import Kb, green, red
from app.ui.screen import render

router = Router(name="admin.restart")
router.callback_query.filter(IsAdmin())


async def _allowed(call: CallbackQuery, app: App) -> bool:
    user_id = call.from_user.id if call.from_user else None
    if app.config.is_super_admin(user_id) or await bl.is_creator(app, user_id):
        return True
    await call.answer(t.RESTART_SUPER_ONLY, show_alert=True)
    return False


@router.callback_query(AdminCB.filter(F.section == "restart"))
async def cb_home(call: CallbackQuery, app: App) -> None:
    if not await _allowed(call, app):
        return
    markup = Kb().row(green(t.BTN_RESTART_OK, RestartCB(do="all"))).back(AdminCB(section="home")).markup()
    await render(call, app, t.RESTART_ASK, markup)


@router.callback_query(RestartCB.filter(F.do == "all"))
async def cb_restart(call: CallbackQuery, app: App, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    if app.config.managed:  # hosted tenant: ask the provider to rebuild/restart it
        try:
            await bl.request_managed_update(app)
        except bl.BotLicenseError:
            await render(call, app, ut.MANAGED_FAILED, Kb().back(AdminCB(section="home")).markup())
            return
        await render(call, app, ut.MANAGED_REQUESTED, Kb().back(AdminCB(section="home")).markup())
        return
    if not updater.agent_installed(app):
        await render(call, app, t.RESTART_NO_AGENT, Kb().back(AdminCB(section="home")).markup())
        return
    if updater.request_pending(app):
        await call.answer(t.RESTART_BUSY, show_alert=True)
        return
    try:
        updater.send_restart(app, "all")
    except OSError:
        await render(call, app, t.RESTART_FAILED, Kb().back(AdminCB(section="home")).markup())
        return
    with contextlib.suppress(TelegramBadRequest):
        await render(call, app, t.RESTART_SENT, Kb().back(AdminCB(section="home")).markup())
