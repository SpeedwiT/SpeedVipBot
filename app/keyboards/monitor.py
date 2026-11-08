"""Keyboards for the server/config monitoring section (prefix `mon`)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import Panel
from app.keyboards.common import AdminCB
from app.texts import monitor as t
from app.ui.buttons import Kb, blue, green
from app.utils.text import fit


class MonCB(CallbackData, prefix="mon"):
    action: str  # home | panel | all
    id: int = 0


def section(panels: list[Panel], style: str = "intel") -> InlineKeyboardMarkup:
    kb = Kb()
    for p in panels:
        mark = "" if p.is_active else "⏸ "
        kb.row(blue(fit(f"{mark}{p.name}", 34), MonCB(action="panel", id=p.id)))
    if panels:
        kb.row(green(t.BTN_ALL, MonCB(action="all")))
    kb.row(blue(t.BTN_STYLE.format(style=t.STYLE_NAMES.get(style, style)), MonCB(action="style")))
    return kb.back(AdminCB(section="home")).markup()


def result(panel_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_RECHECK, MonCB(action="panel", id=panel_id)))
        .back(MonCB(action="home"), t.BTN_BACK)
        .markup()
    )


def all_result() -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_RECHECK_ALL, MonCB(action="all"))).back(MonCB(action="home"), t.BTN_BACK).markup()
