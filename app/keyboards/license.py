"""Keyboards and callback data of the bot license feature (prefixes `lic` user, `alic` admin)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import License, LicensePlan
from app.keyboards.common import AdminCB, AdminListCB, MenuCB
from app.texts import common
from app.texts import license as t
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit, money


class LicCB(CallbackData, prefix="lic"):
    """User: action = home | plans | plan | pay | code."""

    action: str
    id: int = 0
    token: str = ""


class AlicCB(CallbackData, prefix="alic"):
    """Admin: action = home | toggle | plans | plan | plan_add | plan_toggle | plan_del | plan_del_ok |
    gen | list | card | search | extend | revoke | info | ok | skip | cancel."""

    action: str
    id: int = 0
    arg: str = ""


# ---------------------------------------------------------------------------- user


def gate(back_home: bool = True) -> InlineKeyboardMarkup:
    kb = (
        Kb()
        .row(green(t.BTN_BUY_LICENSE, LicCB(action="plans")))
        .row(blue(t.BTN_ENTER_CODE, LicCB(action="code")))
        .row(blue(t.BTN_LICENSE_WALLET, MenuCB(action="wallet")), blue(t.BTN_LICENSE_SUPPORT, MenuCB(action="support")))
    )
    if back_home:
        kb.back(MenuCB(action="home"))
    return kb.markup()


def plans(items: list[LicensePlan]) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        kb.row(blue(fit(t.PLAN_BUTTON.format(title=plan.title, price=money(plan.price)), 32), LicCB(action="plan", id=plan.id)))
    return kb.back(LicCB(action="home")).markup()


def plan_confirm(plan_id: int, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_LICENSE_PAY, LicCB(action="pay", id=plan_id, token=token)))
        .back(LicCB(action="plans"))
        .markup()
    )


def code_prompt() -> InlineKeyboardMarkup:
    return Kb().cancel(LicCB(action="home")).markup()


def done() -> InlineKeyboardMarkup:
    return Kb().row(blue(common.BTN_BACK, MenuCB(action="home"))).markup()


# ---------------------------------------------------------------------------- admin


def section(enabled: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_ADM_TOGGLE_ON if enabled else t.BTN_ADM_TOGGLE_OFF, AlicCB(action="toggle")))
        .row(green(t.BTN_ADM_GENERATE, AlicCB(action="gen")), blue(t.BTN_ADM_PLANS, AlicCB(action="plans")))
        .row(blue(t.BTN_ADM_LIST, AlicCB(action="list", arg="all")), blue(t.BTN_ADM_SEARCH, AlicCB(action="search")))
        .row(blue(t.BTN_ADM_INFO, AlicCB(action="info")))
        .back(AdminCB(section="home"))
        .markup()
    )


def admin_plans(items: list[LicensePlan]) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        label = t.ADM_PLAN_BUTTON.format(mark="" if plan.is_active else "⏸ ", title=plan.title, days=plan.days,
                                         price=money(plan.price))
        kb.row(blue(fit(label, 32), AlicCB(action="plan", id=plan.id)))
    kb.row(green(t.BTN_ADM_ADD_PLAN, AlicCB(action="plan_add")))
    return kb.back(AlicCB(action="home"), t.BTN_ADM_BACK_SECTION).markup()


def admin_plan(plan: LicensePlan) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_ADM_PLAN_TOGGLE_OFF if plan.is_active else t.BTN_ADM_PLAN_TOGGLE_ON,
                  AlicCB(action="plan_toggle", id=plan.id)))
        .row(red(t.BTN_ADM_PLAN_DELETE, AlicCB(action="plan_del", id=plan.id)))
        .back(AlicCB(action="plans"))
        .markup()
    )


def confirm_delete_plan(plan_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_ADM_DELETE_CONFIRM, AlicCB(action="plan_del_ok", id=plan_id)))
        .back(AlicCB(action="plan", id=plan_id))
        .markup()
    )


def form_step(*, skip: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if skip:
        kb.row(blue(t.BTN_ADM_SKIP, AlicCB(action="skip")))
    return kb.cancel(AlicCB(action="cancel")).markup()


def form_confirm() -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_ADM_CONFIRM, AlicCB(action="ok"))).cancel(AlicCB(action="cancel")).markup()


def back_to_section() -> InlineKeyboardMarkup:
    return Kb().back(AlicCB(action="home"), t.BTN_ADM_BACK_SECTION).markup()


FILTERS = ("all", "active", "unused", "lapsed", "expired", "revoked")


def admin_list(items: list[tuple[str, int]], filt: str, page: int, pages: int) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows(
        [blue(("✅ " if f == filt else "") + t.FILTER_NAMES[f], AlicCB(action="list", arg=f)) for f in FILTERS], width=3
    )
    for label, license_id in items:
        kb.row(blue(fit(label, 32), AlicCB(action="card", id=license_id, arg=f"{filt}.{page}")))
    kb.row(
        blue(common.BTN_PREV, AlicCB(action="list", id=page - 1, arg=filt)) if page > 0 else None,
        blue(common.BTN_NEXT, AlicCB(action="list", id=page + 1, arg=filt)) if page + 1 < pages else None,
    )
    return kb.back(AlicCB(action="home"), t.BTN_ADM_BACK_SECTION).markup()


def admin_card(item: License, back: str) -> InlineKeyboardMarkup:
    filt, _, page = back.partition(".")
    kb = Kb().row(green(t.BTN_ADM_EXTEND, AlicCB(action="extend", id=item.id)))
    kb.row(
        green(t.BTN_ADM_UNREVOKE, AlicCB(action="revoke", id=item.id, arg="0")) if item.revoked
        else red(t.BTN_ADM_REVOKE, AlicCB(action="revoke", id=item.id, arg="1"))
    )
    if item.user_id:
        kb.row(blue(t.BTN_ADM_USER, AdminListCB(what="user", id=item.user_id)))
    page_number = int(page) if page.isdigit() else 0
    return kb.back(AlicCB(action="list", id=page_number, arg=filt or "all"), t.BTN_ADM_BACK_LIST).markup()
