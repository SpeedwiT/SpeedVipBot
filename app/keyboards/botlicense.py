"""Keyboards of the bot license: `bl` activation/creator screens, `vd` seller panel, `bs` seller shop."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import BotLicensePlan, IssuedBotLicense
from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.texts import botlicense as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit, money


class BlCB(CallbackData, prefix="bl"):
    """action: home | code | creator | lock | unlock | lock_skip | logout | cancel."""

    action: str


class VdCB(CallbackData, prefix="vd"):
    """Seller panel. action: home | issue | nobot | perm | skip | ok | issued | card | revoke | unrevoke | unbind |
    extend | token | token_all | plans | plan | plan_add | plan_toggle | plan_del | plan_del_ok | shopinfo | cancel |
    del | del_ok (delete a code) | addr | addr_set | addr_clear | addr_detect | hostpkg | hostguide."""

    action: str
    id: int = 0


class BsCB(CallbackData, prefix="bs"):
    """Seller shop («خرید ربات»). action: plans | plan | pay; svc = the service being renewed (0 = new)."""

    action: str
    id: int = 0
    token: str = ""
    svc: int = 0


class BlRelayCB(CallbackData, prefix="blr"):
    """Downstream admin bot relay. action: send | poll."""

    action: str
    id: int = 0


def kind(days: int) -> str:
    return t.PERMANENT if days == 0 else t.DAYS.format(days=days)


# ---------------------------------------------------------------------------- customer bot


def activation(buy_link: str | None, *, can_enter: bool = True, reason: str = "missing",
               support_link: str | None = None) -> InlineKeyboardMarkup:
    """Locked screen: what the admin can do depends on why the bot is not active."""
    kb = Kb()
    if reason == "expired" and buy_link:
        kb.row(green(t.BTN_BL_EXTEND, url=buy_link))
    if can_enter:
        label = t.BTN_BL_SEND_CODE if reason == "missing" else t.BTN_BL_NEW
        kb.row(green(label, BlCB(action="code")) if reason != "expired" else blue(label, BlCB(action="code")))
    if reason == "offline":
        kb.row(blue(t.BTN_BL_SERVER, BlCB(action="server")))
    if buy_link and reason in ("missing", "deleted", "used"):
        kb.row(blue(t.BTN_BL_BUY, url=buy_link))
    if support_link and reason not in ("missing", "clock"):
        kb.row(blue(t.BTN_BL_SUPPORT, url=support_link))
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


def vendor_home(*, pending_relays: int = 0) -> InlineKeyboardMarkup:
    relay_label = f"درخواست‌های ادمین‌ها ({pending_relays}) 📥" if pending_relays else "درخواست‌های ادمین‌ها 📥"
    return (
        Kb()
        .row(green(t.BTN_VD_ISSUE, VdCB(action="issue")), blue(t.BTN_VD_ISSUED, VdCB(action="issued")))
        .row(blue(t.BTN_VD_PLANS, VdCB(action="plans")), blue(t.BTN_VD_SHOP_INFO, VdCB(action="shopinfo")))
        .row(blue(t.BTN_VD_TOKEN, VdCB(action="token")), blue(t.BTN_VD_ADDRESS, VdCB(action="addr")))
        .row((green if pending_relays else blue)(relay_label, VdCB(action="relays")))
        .back(AdminCB(section="home"))
        .markup()
    )


def vd_step(*, permanent: bool = False, skip: bool = False, all_bots: bool = False,
            no_bot: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if no_bot:
        kb.row(blue(t.BTN_VD_NO_BOT, VdCB(action="nobot")))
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
        mark = "⛔️ " if item.revoked else ("🟢 " if item.bound_bot_id else "⚪️ ")
        label = t.ISSUED_BUTTON.format(mark=mark, id=item.id, kind=kind(item.days),
                                       bot=item.bound_username or item.bound_bot_id or item.note or "—")
        kb.row(blue(fit(label, 28), VdCB(action="card", id=item.id)))
    kb.row(
        blue(common.BTN_PREV, VdCB(action="issued", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, VdCB(action="issued", id=page + 1)) if page + 1 < pages else None,
    )
    return kb.back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def issued_card(item: IssuedBotLicense) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(
        green(t.BTN_VD_UNREVOKE, VdCB(action="unrevoke", id=item.id)) if item.revoked
        else red(t.BTN_VD_REVOKE, VdCB(action="revoke", id=item.id)),
        green(t.BTN_VD_EXTEND, VdCB(action="extend", id=item.id)) if item.bound_bot_id and not item.revoked else None,
    )
    if item.bound_bot_id is not None and item.bot_id == 0:
        kb.row(blue(t.BTN_VD_UNBIND, VdCB(action="unbind", id=item.id)))
    kb.row(
        red(t.BTN_VD_SITE_OFF, VdCB(action="site", id=item.id)) if item.site_enabled
        else green(t.BTN_VD_SITE_ON, VdCB(action="site", id=item.id))
    )
    kb.row(green(t.BTN_DOWNLOAD_HOST_ZIP, VdCB(action="hostpkg", id=item.id)))
    kb.row(blue(t.BTN_VD_HOST_GUIDE, VdCB(action="hostguide", id=item.id)))
    kb.row(red(t.BTN_VD_DELETE, VdCB(action="del", id=item.id)))
    return kb.back(VdCB(action="issued")).markup()


def issued_delete(item_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_VD_DEL_OK, VdCB(action="del_ok", id=item_id)))
        .cancel(VdCB(action="card", id=item_id), t.BTN_BL_CANCEL)
        .markup()
    )


def vd_address(has_custom: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_VD_ADDR_SET, VdCB(action="addr_set")))
    kb.row(blue(t.BTN_VD_ADDR_DETECT, VdCB(action="addr_detect")))
    if has_custom:
        kb.row(red(t.BTN_VD_ADDR_CLEAR, VdCB(action="addr_clear")))
    return kb.back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def vd_plans(items: list[BotLicensePlan]) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        mark = "" if plan.is_active else "⏸ "
        label = f"{mark}{fit(plan.title, 12)} · {plan.price:,} ت"
        kb.row(blue(fit(label, 32), VdCB(action="plan", id=plan.id)))
    kb.row(green(t.BTN_VD_ADD_PLAN, VdCB(action="plan_add")))
    return kb.back(VdCB(action="home"), t.BTN_VD_BACK).markup()


def vd_plan(plan: BotLicensePlan) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            blue("✏️ ویرایش نام", VdCB(action="plan_edit_title", id=plan.id)),
            blue("📅 ویرایش روز", VdCB(action="plan_edit_days", id=plan.id)),
        )
        .row(
            blue("💰 ویرایش قیمت", VdCB(action="plan_edit_price", id=plan.id)),
            blue(t.BTN_VD_PLAN_OFF if plan.is_active else t.BTN_VD_PLAN_ON, VdCB(action="plan_toggle", id=plan.id)),
        )
        .row(red(t.BTN_VD_PLAN_DEL, VdCB(action="plan_del", id=plan.id)))
        .back(VdCB(action="plans"))
        .markup()
    )


def vd_plan_delete(plan_id: int) -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_VD_DEL_OK, VdCB(action="plan_del_ok", id=plan_id))).back(VdCB(action="plan", id=plan_id)).markup()


# ---------------------------------------------------------------------------- seller shop


def shop_plans(items: list[BotLicensePlan], svc: int = 0) -> InlineKeyboardMarkup:
    kb = Kb()
    for plan in items:
        label = t.SHOP_PLAN_BUTTON.format(title=plan.title, price=money(plan.price))
        kb.row(green(fit(label, 30), BsCB(action="plan", id=plan.id, svc=svc)))
    back = ServiceCB(kind="botlicense", id=svc) if svc else MenuCB(action="home")
    return kb.back(back).markup()


def shop_confirm(plan_id: int, token: str, svc: int = 0) -> InlineKeyboardMarkup:
    back = ServiceCB(kind="botlicense", id=svc, action="renew") if svc else BsCB(action="plans")
    return (
        Kb()
        .row(green(t.BTN_SHOP_PAY, BsCB(action="pay", id=plan_id, token=token, svc=svc)))
        .back(back)
        .markup()
    )
