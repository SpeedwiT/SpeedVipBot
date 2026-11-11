"""Keyboards for the managed-hosting admin section (prefix `mg`)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import ManagedBot
from app.db.models import managed as M
from app.keyboards.common import AdminCB
from app.texts import managed as t
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit

_DOT = {"running": "🟢", "provisioning": "🟡", "pending": "🟡", "stopped": "⏸",
        "error": "🔴", "removing": "⏳", "removed": "⚪️"}


def dot(status: str) -> str:
    return _DOT.get(status, "⚪️")


class MgCB(CallbackData, prefix="mg"):
    action: str  # home | toggle | capacity | bot | start | stop | restart | logs | remove | remove_yes | refresh
    id: int = 0


def section(bots: list[ManagedBot], *, enabled: bool, cap: str) -> InlineKeyboardMarkup:
    kb = Kb()
    for b in bots:
        name = b.bot_username or b.slug
        kb.row(blue(fit(f"{dot(b.status)} {name}", 34), MgCB(action="bot", id=b.id)))
    kb.row(green(t.BTN_NEW, MgCB(action="new")))
    if bots:
        kb.row(green(t.BTN_UPDATE_ALL, MgCB(action="update_all")))
    kb.row(green(t.BTN_TOGGLE_ON if enabled else t.BTN_TOGGLE_OFF, MgCB(action="toggle")))
    kb.row(blue(t.BTN_CAPACITY.format(cap=cap), MgCB(action="capacity")),
           blue(t.BTN_REFRESH, MgCB(action="refresh")))
    return kb.back(AdminCB(section="home")).markup()


def bot_view(b: ManagedBot) -> InlineKeyboardMarkup:
    kb = Kb()
    if b.status in (M.STATUS_RUNNING, M.STATUS_PROVISIONING):
        kb.row(red(t.BTN_STOP, MgCB(action="stop", id=b.id)), green(t.BTN_RESTART, MgCB(action="restart", id=b.id)))
    else:
        kb.row(green(t.BTN_START, MgCB(action="start", id=b.id)), green(t.BTN_RESTART, MgCB(action="restart", id=b.id)))
    kb.row(green(t.BTN_REBUILD, MgCB(action="reprovision", id=b.id)))
    kb.row(blue(t.BTN_LOGS, MgCB(action="logs", id=b.id)), blue(t.BTN_REFRESH, MgCB(action="bot", id=b.id)))
    kb.row(red(t.BTN_REMOVE, MgCB(action="remove", id=b.id)))
    return kb.back(MgCB(action="home"), t.BTN_BACK).markup()


def confirm_remove(bot_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_REMOVE_YES, MgCB(action="remove_yes", id=bot_id)))
        .back(MgCB(action="bot", id=bot_id), t.BTN_BACK)
        .markup()
    )


def back_only() -> InlineKeyboardMarkup:
    return Kb().back(MgCB(action="home"), t.BTN_BACK).markup()
