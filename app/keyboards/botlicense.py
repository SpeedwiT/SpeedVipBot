"""Keyboards of the bot license: `bl` activation/creator screens, `vd` seller panel, `bs` seller shop."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import BotLicensePlan, IssuedBotLicense
from app.keyboards.common import AdminCB, MenuCB
from app.texts import botlicense as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit, money


class BlCB(CallbackData, prefix="bl"):
    """action: home | code | creator | lock | unlock | lock_skip | logout | cancel."""

    action: str


class VdCB(CallbackData, prefix="vd"):
    """Seller panel. action: home | issue | perm | skip | ok | issued | card | token | token_all | plans | plan |
    plan_add | plan_toggle | plan_del | plan_del_ok | cancel."""

    action: str
    id: int = 0


class BsCB(CallbackData, prefix="bs"):
    """Seller shop. action: plans | plan | pay. bot = customer's bot id."""

    action: str
    bot: int = 0
    id: int = 0
    token: str = ""


def kind(days: int) -> str:
    return t.PERMANENT if days == 0 else t.DAYS.format(days=days)


# ---------------------------------------------------------------------------- customer bot


def activation(buy_link: str | None, *, can_enter: bool = True) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_enter:
        kb.row(green(t.BTN_BL_SEND_CODE, BlCB(action="code")))
    if buy_link:
        kb.row(blue(t.BTN_BL_BUY, url=buy_link))
    kb.row(blue(t.BTN_BL_REFRESH, BlCB(action="home")))
    return kb.markup()


def cancel_code() -> InlineKeyboardMarkup:
    return Kb().cancel(BlCB(action="cancel"), t.BTN_BL_CANCEL).markup()


def status(buy_link: str | None, *, vendor: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if not vendor:
        kb.row(green(t.BTN_BL_RENEW, BlCB(action="code")))
        if buy_link:
            kb.row(blue(t.BTN_BL_BUY, url=buy_link))
    return kb.back(AdminCB(section="home")).markup()


def after_activation() -> InlineKeyboardMarkup:
    return Kb().row(blue(common.BTN_HOME, MenuCB(action="home"))).markup()


def creator_panel(locked: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_CR_UNLOCK, BlCB(action="unlock")) if locked else red(t.BTN_CR_LOCK, BlCB(action="lock")))
        .row(green(t.BTN_BL_SEND_CODE, BlCB(action="code")), blue(t.BTN_BL_STATUS, BlCB(action="status")))
        .row(blue(t.BTN_CR_ADMIN, AdminCB(section="home")))
        .row(red(t.BTN_CR_LOGOUT, BlCB(action="logout")))
        .markup()
    )


def lock_reason() -> InlineKeyboardMarkup:
    return Kb().row(blue(t.BTN_CR_SKIP, BlCB(action="lock_skip"))).cancel(BlCB(action="creator"), t.BTN_BL_CANCEL).markup()


# ---------------------------------------------------------------------------- seller panel


def vendor_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_VD_ISSUE, VdCB(action="issue")))
        .row(blue(t.BTN_VD_ISSUED, VdCB(action="issued")), blue(t.BTN_VD_PLANS, VdCB(action="plans")))
        .row(blue(t.BTN_VD_TOKEN, VdCB(action="token")))
        .back(AdminCB(section="home"))
        .markup()
    )


def vd_step(*, permanent: bool = False, skip: bool = False, all_bots: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if permanent:
        kb.row(blue(t.BTN_VD_PERMANENT, VdCB(action="perm")))
    if skip:
        kb.row(blue(t.BTN_VD_SKIP, VdCB(action="skip")))
    if all_bots:
        kb.row(blue(t.BTN_VD_ALL_BOTS, VdCB(action="token_all")))
    return kb.cancel(VdCB(action="cancel")).markup()


def vd_confirm() -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_VD_CONFIRM, VdCB(action="ok"))).cancel(VdCB(action="cancel")).markup()


def vd_back() -> InlineKeyboardMarkup:
    return Kb().back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def issued_list(items: list[IssuedBotLicense], page: int, pages: int) -> InlineKeyboardMarkup:
    kb = Kb()
    for item in items:
        label = t.ISSUED_BUTTON.format(bot_id=item.bot_id, kind=kind(item.days), id=item.id)
        kb.row(blue(fit(label, 40), VdCB(action="card", id=item.id)))
    kb.row(
        blue(common.BTN_PREV, VdCB(action="issued", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, VdCB(action="issued", id=page + 1)) if page + 1 < pages else None,
    )
    return kb.back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def issued_card() -> InlineKeyboardMarkup:
    return Kb().back(VdCB(action="issued")).markup()


def vd_plans(items: list[BotLicensePlan]) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        label = t.VD_PLAN_BUTTON.format(mark="" if plan.is_active else "⏸ ", title=plan.title, kind=kind(plan.days),
                                        price=money(plan.price))
        kb.row(blue(fit(label, 40), VdCB(action="plan", id=plan.id)))
    kb.row(green(t.BTN_VD_ADD_PLAN, VdCB(action="plan_add")))
    return kb.back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def vd_plan(plan: BotLicensePlan) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_VD_PLAN_OFF if plan.is_active else t.BTN_VD_PLAN_ON, VdCB(action="plan_toggle", id=plan.id)))
        .row(red(t.BTN_VD_PLAN_DEL, VdCB(action="plan_del", id=plan.id)))
        .back(VdCB(action="plans"))
        .markup()
    )


def vd_plan_delete(plan_id: int) -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_VD_DEL_OK, VdCB(action="plan_del_ok", id=plan_id))).back(VdCB(action="plan", id=plan_id)).markup()


# ---------------------------------------------------------------------------- seller shop


def shop_plans(bot_id: int, items: list[BotLicensePlan]) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        label = t.VD_PLAN_BUTTON.format(mark="", title=plan.title, kind=kind(plan.days), price=money(plan.price))
        kb.row(green(fit(label, 40), BsCB(action="plan", bot=bot_id, id=plan.id)))
    return kb.back(MenuCB(action="home")).markup()


def shop_confirm(bot_id: int, plan_id: int, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_SHOP_PAY, BsCB(action="pay", bot=bot_id, id=plan_id, token=token)))
        .back(BsCB(action="plans", bot=bot_id))
        .markup()
    )


def shop_ask_bot() -> InlineKeyboardMarkup:
    return Kb().cancel(MenuCB(action="home")).markup()
