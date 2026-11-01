"""Keyboards of the smart troubleshooting section."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.keyboards.common import AdminCB
from app.texts import diagnostics as texts
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit


class DiagCB(CallbackData, prefix="dg"):
    """home | run | fix (key) | fixall | errors | errclear | user | uview (id) | ureset (id) | utrace (id) |
    ushow (id) | caches | autoheal (toggle)"""

    action: str
    key: str = ""
    id: int = 0


def home(auto_heal: bool = True) -> InlineKeyboardMarkup:
    heal = texts.BTN_AUTOHEAL_ON if auto_heal else texts.BTN_AUTOHEAL_OFF
    return (
        Kb()
        .row(green(texts.BTN_RUN, DiagCB(action="run")))
        .row(blue(texts.BTN_ERRORS, DiagCB(action="errors")), blue(texts.BTN_USER, DiagCB(action="user")))
        .row((green if auto_heal else red)(heal, DiagCB(action="autoheal")))
        .row(blue(texts.BTN_CACHES, DiagCB(action="fix", key="caches")))
        .back(AdminCB(section="home"))
        .markup()
    )


def report(fixes: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for key, title in fixes:
        kb.row(green(fit(texts.BTN_FIX.format(title=title), 32), DiagCB(action="fix", key=key)))
    if len(fixes) > 1:
        kb.row(green(texts.BTN_FIX_ALL, DiagCB(action="fixall")))
    kb.row(blue(texts.BTN_RUN, DiagCB(action="run")))
    return kb.row(red(texts.BTN_BACK, DiagCB(action="home"))).markup()


def back() -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_RUN, DiagCB(action="run"))).row(red(texts.BTN_BACK, DiagCB(action="home"))).markup()


def errors(has_items: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if has_items:
        kb.row(red(texts.BTN_ERRORS_CLEAR, DiagCB(action="errclear")))
    return kb.row(red(texts.BTN_BACK, DiagCB(action="home"))).markup()


def cancel() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_BACK, DiagCB(action="home"))).markup()


def user(user_id: int, traced: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_USER_RESET, DiagCB(action="ureset", id=user_id)))
        .row(
            red(texts.BTN_TRACE_OFF, DiagCB(action="utrace", id=user_id))
            if traced
            else blue(texts.BTN_TRACE_ON, DiagCB(action="utrace", id=user_id)),
            blue(texts.BTN_TRACE_SHOW, DiagCB(action="ushow", id=user_id)),
        )
        .row(blue(texts.BTN_USER_REFRESH, DiagCB(action="uview", id=user_id)))
        .row(red(texts.BTN_BACK, DiagCB(action="home")))
        .markup()
    )


def trace(user_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_USER_REFRESH, DiagCB(action="ushow", id=user_id)))
        .row(red(texts.BTN_BACK, DiagCB(action="uview", id=user_id)))
        .markup()
    )
