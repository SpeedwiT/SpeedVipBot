"""Callback data and keyboards of the reseller-panel feature.

Prefixes: `r` (user screens), `ar` (admin screens). Every handler re-loads rows and checks
ownership/state; callback data is never trusted.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.texts import common
from app.texts import reseller as texts
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit


class ResellerCB(CallbackData, prefix="r"):
    """User screens. action: home | info | shop | prod | disc | buy | rand | rpw | pay | accts (id=page) |
    rdisc | rpay (id=service)."""

    action: str
    id: int = 0


class AdminResellerCB(CallbackData, prefix="ar"):
    """Admin screens and form buttons. `id` is a product/service id or a page; `arg` a field name."""

    action: str
    id: int = 0
    arg: str = ""


R = ResellerCB
A = AdminResellerCB


def _login_button(url: str | None) -> InlineKeyboardButton | None:
    return blue(texts.BTN_LOGIN, url=url) if url else None


def _pager(kb: Kb, make: type[CallbackData], action: str, page: int, has_next: bool) -> None:
    kb.row(
        blue(common.BTN_PREV, make(action=action, id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, make(action=action, id=page + 1)) if has_next else None,
    )


# ======================================================================= user


def home_kb(*, nova_test: bool = False) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_SHOP, R(action="shop")), blue(texts.BTN_MY_ACCOUNTS, R(action="accts")))
    if nova_test:
        kb.row(green(texts.BTN_NOVA_TEST, R(action="test")))
    return kb.row(blue(texts.BTN_INFO, R(action="info"))).back(MenuCB(action="home")).markup()


def test_username_kb() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_RANDOM_NAME, R(action="trand")))
        .cancel(R(action="home"))
        .markup()
    )


def back_home_kb() -> InlineKeyboardMarkup:
    return Kb().back(R(action="home")).markup()


def shop_kb(items: Iterable[tuple[int, str]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for product_id, label in items:
        kb.row(blue(label, R(action="prod", id=product_id)))
    return kb.back(R(action="home")).markup()


def product_kb(product_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_BUY, R(action="buy", id=product_id)))
        .row(blue(common.BTN_DISCOUNT, R(action="disc", id=product_id)))
        .back(R(action="shop"))
        .markup()
    )


def cancel_kb(callback: CallbackData) -> InlineKeyboardMarkup:
    return Kb().cancel(callback).markup()


def username_kb(product_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_RANDOM_NAME, R(action="rand", id=product_id)))
        .cancel(R(action="prod", id=product_id))
        .markup()
    )


def password_kb(product_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_USER_RANDOM_PASSWORD, R(action="rpw", id=product_id)))
        .cancel(R(action="prod", id=product_id))
        .markup()
    )


def confirm_kb(product_id: int) -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_PAY, R(action="pay", id=product_id))).cancel(R(action="prod", id=product_id)).markup()


def delivered_kb(service_id: int, url: str | None) -> InlineKeyboardMarkup:
    """Shown with the credentials (user screen or notification)."""
    return (
        Kb()
        .row(_login_button(url))
        .row(blue(texts.BTN_VIEW_ACCOUNT, ServiceCB(kind="reseller", id=service_id, action="view")))
        .back(R(action="home"))
        .markup()
    )


def credentials_notification_kb(service_id: int, url: str | None) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(_login_button(url))
        .row(blue(texts.BTN_VIEW_ACCOUNT, ServiceCB(kind="reseller", id=service_id, action="view")))
        .markup()
    )


def order_registered_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_ACCOUNT, ServiceCB(kind="reseller", id=service_id, action="view")))
        .back(R(action="home"))
        .markup()
    )


def accounts_kb(items: Sequence[tuple[int, str]], page: int, has_next: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for service_id, label in items:
        kb.row(blue(label, ServiceCB(kind="reseller", id=service_id, action="view")))
    _pager(kb, R, "accts", page, has_next)
    return kb.back(R(action="home")).markup()


def accounts_empty_kb() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_SHOP, R(action="shop"))).back(R(action="home")).markup()


def account_kb(service_id: int, url: str | None, renewable: bool, usage: bool = False) -> InlineKeyboardMarkup:
    """`usage`: the account lives on a panel the bot can read live traffic / users from."""
    return (
        Kb()
        .row(blue(texts.BTN_USAGE, ServiceCB(kind="reseller", id=service_id, action="usage")) if usage else None)
        .row(_login_button(url))
        .row(green(texts.BTN_RENEW, ServiceCB(kind="reseller", id=service_id, action="renew")) if renewable else None)
        .row(blue(texts.BTN_TRANSFER, ServiceCB(kind="reseller", id=service_id, action="xfer")))
        .back(R(action="accts"))
        .markup()
    )


def usage_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_USAGE_REFRESH, ServiceCB(kind="reseller", id=service_id, action="usage")))
        .back(ServiceCB(kind="reseller", id=service_id, action="view"))
        .markup()
    )


def renew_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_RENEW_PAY, R(action="rpay", id=service_id)))
        .row(blue(common.BTN_DISCOUNT, R(action="rdisc", id=service_id)))
        .back(ServiceCB(kind="reseller", id=service_id, action="view"))
        .markup()
    )


def renew_discount_kb(service_id: int) -> InlineKeyboardMarkup:
    return cancel_kb(ServiceCB(kind="reseller", id=service_id, action="renew"))


def renewed_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_ACCOUNT, ServiceCB(kind="reseller", id=service_id, action="view")))
        .back(R(action="accts"))
        .markup()
    )


def view_service_kb(service_id: int) -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_VIEW_ACCOUNT, ServiceCB(kind="reseller", id=service_id, action="view"))).markup()


# ======================================================================= admin


def admin_home_kb(*, has_nova: bool = False) -> InlineKeyboardMarkup:
    kb = (
        Kb()
        .row(blue(texts.BTN_ADMIN_PRODUCTS, A(action="prods")), blue(texts.BTN_ADMIN_PENDING, A(action="pending")))
        .row(blue(texts.BTN_ADMIN_ACCOUNTS, A(action="accounts")), blue(texts.BTN_ADMIN_INFO, A(action="info")))
    )
    if has_nova:
        kb.row(blue(texts.BTN_ADMIN_NOVA_TEST, A(action="novatest")))
    return kb.back(AdminCB(section="home")).markup()


def nova_test_admin_kb(enabled: bool) -> InlineKeyboardMarkup:
    toggle = (
        red(texts.BTN_NT_TOGGLE_OFF, A(action="nttog"))
        if enabled
        else green(texts.BTN_NT_TOGGLE_ON, A(action="nttog"))
    )
    return (
        Kb()
        .row(toggle)
        .row(blue(texts.BTN_NT_EDIT_GB, A(action="ntgb")), blue(texts.BTN_NT_EDIT_DAYS, A(action="ntdays")))
        .row(blue(texts.BTN_NT_PICK_PANEL, A(action="ntpanel")))
        .back(A(action="home"))
        .markup()
    )


def nova_test_panels_kb(panels: Sequence[tuple[int, str]], selected_id: int) -> InlineKeyboardMarkup:
    kb = Kb().row(
        (green if selected_id == 0 else blue)(texts.BTN_NT_PANEL_AUTO, A(action="ntsetpanel", id=0))
    )
    for pid, name in panels:
        mark = "✅ " if pid == selected_id else ""
        style = green if pid == selected_id else blue
        kb.row(style(f"{mark}{name}", A(action="ntsetpanel", id=pid)))
    return kb.back(A(action="novatest")).markup()


def admin_back_kb(callback: CallbackData | None = None) -> InlineKeyboardMarkup:
    return Kb().back(callback or A(action="home")).markup()


def admin_products_kb(items: Sequence[tuple[int, str]], page: int, has_next: bool) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_ADD_PRODUCT, A(action="padd")))
    for product_id, label in items:
        kb.row(blue(label, A(action="prod", id=product_id)))
    _pager(kb, A, "prods", page, has_next)
    return kb.back(A(action="home")).markup()


def admin_product_kb(product_id: int, is_active: bool) -> InlineKeyboardMarkup:
    def edit(label: str, field: str) -> InlineKeyboardButton:
        return blue(label, A(action="pedit", id=product_id, arg=field))

    toggle = (
        red(texts.BTN_DEACTIVATE, A(action="ptoggle", id=product_id))
        if is_active
        else green(texts.BTN_ACTIVATE, A(action="ptoggle", id=product_id))
    )
    return (
        Kb()
        .row(edit(texts.BTN_EDIT_TITLE, "title"), edit(texts.BTN_EDIT_PRICE, "price"))
        .row(edit(texts.BTN_EDIT_TRAFFIC, "traffic"), edit(texts.BTN_EDIT_USERS, "users"))
        .row(edit(texts.BTN_EDIT_DAYS, "days"), edit(texts.BTN_EDIT_PANEL_TYPE, "panel_type"))
        .row(edit(texts.BTN_EDIT_DELIVERY, "delivery"), edit(texts.BTN_EDIT_DESCRIPTION, "description"))
        .row(toggle, red(texts.BTN_DELETE_PRODUCT, A(action="pdel", id=product_id)))
        .back(A(action="prods"))
        .markup()
    )


def delete_confirm_kb(product_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(texts.BTN_DELETE_CONFIRM, A(action="pdelok", id=product_id)))
        .cancel(A(action="prod", id=product_id))
        .markup()
    )


def form_step_kb(
    cancel: CallbackData,
    *,
    unlimited: bool = False,
    skip: bool = False,
    clear: bool = False,
    suggested: bool = False,
) -> InlineKeyboardMarkup:
    kb = Kb()
    if suggested:
        kb.row(green(texts.BTN_USE_SUGGESTED, A(action="f_sugg")))
    if unlimited:
        kb.row(blue(texts.BTN_UNLIMITED, A(action="f_unl")))
    if skip:
        kb.row(blue(common.BTN_SKIP, A(action="f_skip")))
    if clear:
        kb.row(red(texts.BTN_CLEAR_DESCRIPTION, A(action="f_skip")))
    return kb.cancel(cancel).markup()


def delivery_choice_kb(panels: Iterable[tuple[int, str]], cancel: CallbackData) -> InlineKeyboardMarkup:
    kb = Kb()
    for panel_id, name in panels:
        kb.row(blue(f"خودکار روی {fit(name, 18)} ⚡", A(action="f_mode", id=panel_id)))
    kb.row(blue(texts.BTN_MANUAL_DELIVERY, A(action="f_mode", id=0)))
    return kb.cancel(cancel).markup()


def form_confirm_kb() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_SAVE_PRODUCT, A(action="f_save"))).cancel(A(action="prods")).markup()


def admin_services_kb(
    items: Sequence[tuple[int, str]], action: str, page: int, has_next: bool
) -> InlineKeyboardMarkup:
    kb = Kb()
    for service_id, label in items:
        kb.row(blue(label, A(action="acc", id=service_id)))
    _pager(kb, A, action, page, has_next)
    return kb.back(A(action="home")).markup()


def admin_account_kb(
    service_id: int, *, pending: bool, delivered: bool, can_retry: bool, status: str, url: str | None
) -> InlineKeyboardMarkup:
    kb = Kb()
    if pending and not delivered:
        kb.row(green(texts.BTN_DELIVER, A(action="deliver", id=service_id)))
        if can_retry:
            kb.row(blue(texts.BTN_RETRY_AUTO, A(action="retry", id=service_id)))
        kb.row(red(texts.BTN_REJECT, A(action="reject", id=service_id)))
        return kb.back(A(action="pending")).markup()
    kb.row(_login_button(url))
    if delivered and status != "cancelled":
        kb.row(blue(texts.BTN_EDIT_CREDENTIALS, A(action="cred", id=service_id)))
    if status == "active":
        kb.row(red(texts.BTN_SUSPEND, A(action="susp", id=service_id)))
    elif status == "suspended":
        kb.row(green(texts.BTN_UNSUSPEND, A(action="unsusp", id=service_id)))
    return kb.back(A(action="accounts")).markup()


def notify_manual_kb(service_id: int, can_retry: bool) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_DELIVER, A(action="deliver", id=service_id)))
    if can_retry:
        kb.row(blue(texts.BTN_RETRY_AUTO, A(action="retry", id=service_id)))
    return kb.row(red(texts.BTN_REJECT, A(action="reject", id=service_id))).markup()


def notify_view_kb(service_id: int) -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_VIEW_ORDER, A(action="acc", id=service_id))).markup()


def deliver_step_kb(
    service_id: int,
    *,
    suggested: bool = False,
    requested: bool = False,
    random_password: bool = False,
    skip: bool = False,
    keep: bool = False,
    clear: bool = False,
) -> InlineKeyboardMarkup:
    kb = Kb()
    if suggested:
        kb.row(green(texts.BTN_USE_SUGGESTED, A(action="d_sugg", id=service_id)))
    if requested:
        kb.row(green(texts.BTN_USE_REQUESTED, A(action="d_req", id=service_id)))
    if random_password:
        kb.row(green(texts.BTN_RANDOM_PASSWORD, A(action="d_rand", id=service_id)))
    if skip:
        kb.row(blue(common.BTN_SKIP, A(action="d_skip", id=service_id)))
    if keep:
        kb.row(blue(texts.BTN_KEEP_CURRENT, A(action="d_skip", id=service_id)))
    if clear:
        kb.row(red(texts.BTN_CLEAR_DESCRIPTION, A(action="d_clear", id=service_id)))
    return kb.cancel(A(action="acc", id=service_id)).markup()


def deliver_confirm_kb(service_id: int, editing: bool) -> InlineKeyboardMarkup:
    label = texts.BTN_SAVE_CHANGES if editing else texts.BTN_CONFIRM_DELIVERY
    return Kb().row(green(label, A(action="d_ok", id=service_id))).cancel(A(action="acc", id=service_id)).markup()


def reject_confirm_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_CONFIRM_REFUND, A(action="rj_ok", id=service_id)))
        .cancel(A(action="acc", id=service_id))
        .markup()
    )


def admin_result_kb(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_ORDER, A(action="acc", id=service_id)))
        .row(blue(texts.BTN_ADMIN_PENDING, A(action="pending")))
        .back(A(action="home"))
        .markup()
    )


def info_edit_kb() -> InlineKeyboardMarkup:
    return Kb().cancel(A(action="home")).markup()
