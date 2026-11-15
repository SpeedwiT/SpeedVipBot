"""In-bot updater (section='updater'): check for a new version and install it through `vipbot agent` on the
host (see app.services.updater). Only the super admins of .env and creators may use it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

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


class UpdateNotesForm(StatesGroup):
    text = State()


class UpCB(CallbackData, prefix="up"):
    """action: home | check | install | confirm | auto | notes (seller: edit release notes) |
    notesave."""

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
    if app.config.managed:  # hosted tenant: updates go through the provider, not a local agent
        text = t.MANAGED_SECTION.format(version=__version__)
        kb = Kb().row(green(t.BTN_MANAGED_UPDATE, UpCB(action="provider"))).back(AdminCB(section="home"))
        await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())
        return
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
    if bl.is_vendor(app):
        # The seller writes what's new; customers see it in the update notification + on update.
        kb.row(blue(t.BTN_UP_NOTES, UpCB(action="notes")))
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


@router.callback_query(UpCB.filter(F.action == "notes"))
async def cb_notes(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """Seller: edit the release notes shown to customers when a new version is available."""
    if not await _allowed(app, call.from_user.id) or not bl.is_vendor(app):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    current = str(await app.settings.get(K.UPDATE_NOTES) or "")
    await state.set_state(UpdateNotesForm.text)
    await render(call, app, t.NOTES_ASK.format(current=esc(current) or t.NOTES_NONE),
                 Kb().back(UpCB(action="home")).markup())


@router.message(UpdateNotesForm.text, F.text)
async def msg_notes(message: Message, app: App, state: FSMContext) -> None:
    await state.clear()
    text = (message.text or "").strip()
    value = "" if text == "-" else text[:2000]
    await app.settings.set(K.UPDATE_NOTES, value)
    await show_section(message, app, t.NOTES_SAVED)


@router.callback_query(UpCB.filter(F.action == "provider"))
async def cb_provider_update(call: CallbackQuery, app: App) -> None:
    """Hosted tenant: ask the provider to rebuild/update this bot."""
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    try:
        await bl.request_managed_update(app)
    except bl.BotLicenseError:
        await show_section(call, app, t.MANAGED_FAILED)
        return
    await render(call, app, t.MANAGED_REQUESTED, Kb().back(AdminCB(section="home")).markup())


logger = logging.getLogger(__name__)


async def _ai_changelog(app: App, bot_username: str | None, changes: list[str]) -> str:
    """A short Persian summary of the commit subjects (features added / bugs fixed), when AI is set up."""
    from app.services.ai.client import OpenRouterClient

    client = await OpenRouterClient.for_app(app, bot_username=bot_username)
    prompt = (
        "این فهرست پیام‌های کامیتِ یک ربات تلگرامِ فروش سرویس است. آن را به فارسیِ روان خلاصه کن: "
        "«چه قابلیت‌هایی اضافه شده» و «چه باگ‌هایی رفع شده». فقط چند بولت کوتاه فارسی بده (با «•»)، "
        "بدون اصطلاحات فنی گیت و بدون هش کامیت.\n\n" + "\n".join(changes[:20])
    )
    res = await client.complete([{"role": "user", "content": prompt}], max_tokens=400)
    return (res.content or "").strip()


async def _updated_message(app: App, bot_username: str | None, status: updater.AgentStatus) -> str:
    to = ""
    if status.latest and status.latest != status.current:
        to = f" ← <code>{esc(status.latest)}</code>"
    changes = list(status.changes or [])
    body, summary = "", ""
    if changes:
        with contextlib.suppress(Exception):
            summary = await _ai_changelog(app, bot_username, changes)
    if summary:
        body += t.UPDATED_SUMMARY_HEADER + esc(summary) + "\n"
    if changes:
        body += t.UPDATED_CHANGES_HEADER + "".join(t.CHANGE_LINE.format(line=esc(fit(c, 90))) for c in changes[:12])
    if not body:
        body = t.UPDATED_NO_CHANGES
    return t.UPDATED_NOTIFY.format(current=esc(status.current), to=to, body=body)


async def notify_finished(app: App, bot, bot_username: str | None = None) -> None:
    """Called once on startup: if the bot just restarted from an update, tell the admin who asked
    (and the super admins) the result — so every update reliably reports back, with a changelog."""
    from app.services.notify import admin_targets, safe_send

    try:
        done = await updater.finished_pending(app)
    except Exception:
        logger.warning("update reconcile failed", exc_info=True)
        return
    if not done:
        return
    current, status = done
    if status is None or status.action != "update":
        return
    if status.state == "done":
        text = await _updated_message(app, bot_username, status)
    else:
        text = t.FAILED_NOTIFY.format(message=esc(fit(status.message or "—", 600)))
    who = int(current.get("by") or 0)
    targets: list[int] = []
    for uid in ([who] if who else []) + list(await admin_targets(app)):
        if uid and uid not in targets:
            targets.append(uid)
    for uid in targets:
        with contextlib.suppress(Exception):
            await safe_send(bot, uid, text)
