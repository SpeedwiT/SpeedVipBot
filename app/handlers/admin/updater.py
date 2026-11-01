"""In-bot updater (section='updater'): check for a new version and install it through `vipbot agent` on the
host (see app.services.updater). Only the super admins of .env and creators may use it."""

from __future__ import annotations

import asyncio
from datetime import datetime

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from app import __version__
from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import updater
from app.services.settings import K
from app.texts import updater as t
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

router = Router(name="admin.updater")
router.callback_query.filter(IsAdmin())

CHECK_WAIT = 25  # seconds the screen waits for the agent's answer
POLL = 1.0


class UpCB(CallbackData, prefix="up"):
    """action: home | check | install | confirm | auto (toggle auto-install)."""

    action: str


async def _allowed(app: App, user_id: int) -> bool:
    return app.config.is_super_admin(user_id) or await bl.is_creator(app, user_id)


def _when(app: App, value: datetime | None) -> str:
    return jdatetime_str(value, app.config.tz) if value else "—"


def _last(app: App, status: updater.AgentStatus | None) -> str:
    if status is None:
        return t.LAST_NONE
    at = _when(app, status.at)
    if status.state == "running":
        return t.LAST_RUNNING.format(at=at)
    if status.state == "failed":
        return t.LAST_FAILED.format(at=at, message=esc(fit(status.message, 600)))
    if status.action != "check":
        return t.LAST_NONE
    if status.update_available:
        changes = ""
        if status.changes:
            changes = t.CHANGES_TITLE + "".join(t.CHANGE_LINE.format(line=esc(fit(line, 90))) for line in status.changes[:10])
        return t.LAST_CHECK_NEW.format(at=at, current=esc(status.current), latest=esc(status.latest), changes=changes)
    return t.LAST_CHECK_SAME.format(at=at)


async def show_section(event: CallbackQuery, app: App, note: str = "") -> None:
    status = updater.read_status(app)
    text = t.SECTION.format(
        version=__version__, build=esc(updater.current_build(app)),
        source=t.SOURCE_PACKAGE if updater.install_mode(app) == "package" else t.SOURCE_GIT,
        agent=t.AGENT_OK if updater.agent_installed(app) else t.AGENT_MISSING,
        last=_last(app, status),
    )
    kb = Kb().row(green(t.BTN_UP_CHECK, UpCB(action="check")))
    if status is not None and status.update_available:
        kb.row(green(t.BTN_UP_INSTALL, UpCB(action="install")))
    if updater.install_mode(app) == "package" and not bl.is_vendor(app):
        from app.keyboards.botlicense import BlCB

        auto = bool(await app.settings.get(K.UPDATE_AUTO_INSTALL))
        kb.row((green if auto else blue)(t.BTN_UP_AUTO_ON if auto else t.BTN_UP_AUTO_OFF, UpCB(action="auto")))
        kb.row(blue(t.BTN_UP_SERVER, BlCB(action="server")))  # fix the license-server address if it moved
    kb.row(blue(t.BTN_UP_REFRESH, UpCB(action="home")))
    kb.back(AdminCB(section="home"))
    await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "updater"))
@router.callback_query(UpCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    await show_section(call, app)


@router.callback_query(UpCB.filter(F.action == "auto"))
async def cb_auto(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    new = not await app.settings.get(K.UPDATE_AUTO_INSTALL)
    await app.settings.set(K.UPDATE_AUTO_INSTALL, new)
    await show_section(call, app, t.AUTO_ON if new else t.AUTO_OFF)


@router.callback_query(UpCB.filter(F.action == "check"))
async def cb_check(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    if updater.request_pending(app):
        await call.answer(t.BUSY, show_alert=True)
        return
    try:
        request_id = await updater.send_request(app, "check", call.from_user.id)
    except OSError:
        await show_section(call, app, t.WRITE_FAILED)
        return
    await call.answer(t.CHECKING)
    waited = 0.0
    while waited < CHECK_WAIT:
        await asyncio.sleep(POLL)
        waited += POLL
        status = updater.read_status(app)
        if status is not None and status.id == request_id and status.finished:
            await updater.finished_pending(app)
            await show_section(call, app)
            return
    await show_section(call, app, t.NO_ANSWER)


@router.callback_query(UpCB.filter(F.action == "install"))
async def cb_install(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    status = updater.read_status(app)
    if status is None or not status.update_available:
        await show_section(call, app)
        return
    kb = Kb().row(green(t.BTN_UP_CONFIRM, UpCB(action="confirm"))).back(UpCB(action="home"))
    await render(call, app, t.CONFIRM.format(current=esc(status.current), latest=esc(status.latest)), kb.markup())


@router.callback_query(UpCB.filter(F.action == "confirm"))
async def cb_confirm(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    if updater.request_pending(app) or await updater.pending(app):
        await call.answer(t.BUSY, show_alert=True)
        return
    try:
        await updater.send_request(app, "update", call.from_user.id)
    except OSError:
        await show_section(call, app, t.WRITE_FAILED)
        return
    await render(call, app, t.STARTED, Kb().row(blue(t.BTN_UP_REFRESH, UpCB(action="home"))).markup())
