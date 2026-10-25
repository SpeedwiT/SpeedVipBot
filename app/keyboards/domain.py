"""Domain keyboards and callback data.

Prefixes (feature C2): d (user navigation), ds (a user's domain: NS / renewal steps),
ad (admin orders / domains), adt (admin TLD prices).
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.enums import DomainStatus, ServiceStatus
from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.texts import common
from app.texts import domain as texts
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit, money, num

PAGE_SIZE = 10

# where an admin domain screen was opened from (its back button returns there)
ORIGIN_ALL = 0
ORIGIN_ORDERS = 1
ORIGIN_NS = 2
ORIGIN_MENU = 3


class DomCB(CallbackData, prefix="d"):
    """User navigation. action: search | years(arg=years) | result | details | disc | buy | prices |
    mine(arg=page)."""

    action: str
    arg: int = 0


class DomSvcCB(CallbackData, prefix="ds"):
    """A user's domain. action: nsdone | nssend | ry(arg=years) | rdisc(arg=years) | rpay(arg=years, tok)."""

    id: int
    action: str
    arg: int = 0
    tok: int = 0  # renewal token (expiry timestamp) against double payments


class AdDomCB(CallbackData, prefix="ad"):
    """Admin orders/domains. action: sales | orders | nsr | all (arg=page) | search | view | ok | no |
    nsok | nsno | rskip | st | set(v=status index) | ns | nsdone | nssave | whois (id=service, arg=origin)."""

    action: str
    id: int = 0
    arg: int = 0
    v: int = 0


class AdTldCB(CallbackData, prefix="adt"):
    """Admin TLD prices. action: list | view | add | save | edit(arg=field) | toggle | del | delok."""

    action: str
    id: int = 0
    arg: int = 0


TLD_FIELDS = {1: "tld", 2: "register", 3: "renew"}


def with_count(label: str, count: int) -> str:
    """'سفارش‌های در انتظار 📥' + 3 -> 'سفارش‌های در انتظار (3) 📥'."""
    if not count:
        return label
    head, _, emoji = label.rpartition(" ")
    return texts.COUNT_LABEL.format(label=head, count=count, emoji=emoji) if head else f"{label} ({count})"


def back_to(callback: CallbackData | str, label: str | None = None) -> InlineKeyboardMarkup:
    return Kb().back(callback, label).markup()


def cancel_to(callback: CallbackData | str) -> InlineKeyboardMarkup:
    return Kb().cancel(callback).markup()


# ======================================================================================= user


def home(can_search: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_search:
        kb.row(green(texts.BTN_SEARCH, DomCB(action="search")))
    kb.row(blue(texts.BTN_MY_DOMAINS, DomCB(action="mine")), blue(texts.BTN_PRICES, DomCB(action="prices")))
    return kb.back(MenuCB(action="home")).markup()


def search_prompt() -> InlineKeyboardMarkup:
    return cancel_to(MenuCB(action="domain"))


def search_again() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_SEARCH_AGAIN, DomCB(action="search")))
        .back(MenuCB(action="domain"))
        .markup()
    )


def already_yours(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_DOMAIN, ServiceCB(kind="domain", id=service_id)))
        .row(blue(texts.BTN_SEARCH_AGAIN, DomCB(action="search")))
        .back(MenuCB(action="domain"))
        .markup()
    )


def years_label(years: int, price: int) -> str:
    return texts.YEARS_LABEL.format(years=years, price=money(price))


def offer(years_prices: list[tuple[int, int]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for years, price in years_prices:
        kb.row(blue(years_label(years, price), DomCB(action="years", arg=years)))
    kb.row(blue(texts.BTN_SEARCH_AGAIN, DomCB(action="search")))
    return kb.back(MenuCB(action="domain")).markup()


def order_details() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_PAY, DomCB(action="buy")))
        .row(blue(common.BTN_DISCOUNT, DomCB(action="disc")))
        .back(DomCB(action="result"))
        .markup()
    )


def order_placed(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_DOMAIN, ServiceCB(kind="domain", id=service_id)))
        .row(blue(texts.BTN_MY_DOMAINS, DomCB(action="mine")))
        .back(MenuCB(action="home"))
        .markup()
    )


def prices(can_search: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_search:
        kb.row(green(texts.BTN_SEARCH, DomCB(action="search")))
    return kb.back(MenuCB(action="domain")).markup()


def my_domains(items: list[tuple[int, str]], page: int, has_next: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for service_id, label in items:
        kb.row(blue(label, ServiceCB(kind="domain", id=service_id)))
    kb.row(
        blue(common.BTN_PREV, DomCB(action="mine", arg=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, DomCB(action="mine", arg=page + 1)) if has_next else None,
    )
    return kb.back(MenuCB(action="domain")).markup()


def no_domains(can_search: bool) -> InlineKeyboardMarkup:
    return prices(can_search)


def domain_view(service_id: int, *, can_ns: bool, can_cancel_ns: bool, can_renew: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_ns:
        kb.row(green(texts.BTN_SET_NS, ServiceCB(kind="domain", id=service_id, action="ns")))
    if can_cancel_ns:
        kb.row(red(texts.BTN_NS_CANCEL_REQUEST, ServiceCB(kind="domain", id=service_id, action="nscancel")))
    kb.row(
        green(texts.BTN_RENEW, ServiceCB(kind="domain", id=service_id, action="renew")) if can_renew else None,
        blue(texts.BTN_WHOIS, ServiceCB(kind="domain", id=service_id, action="whois")),
    )
    return kb.back(DomCB(action="mine")).markup()


def view_button(service_id: int) -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_VIEW_DOMAIN, ServiceCB(kind="domain", id=service_id))).markup()


def set_ns_button(service_id: int, resubmit: bool = False) -> InlineKeyboardMarkup:
    label = texts.BTN_RESUBMIT_NS if resubmit else texts.BTN_SET_NS
    return (
        Kb()
        .row(green(label, ServiceCB(kind="domain", id=service_id, action="ns")))
        .row(blue(texts.BTN_VIEW_DOMAIN, ServiceCB(kind="domain", id=service_id)))
        .markup()
    )


def rejected_order() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_SEARCH, DomCB(action="search"))).markup()


def ns_step(service_id: int, step: int) -> InlineKeyboardMarkup:
    kb = Kb()
    if step > 2:
        kb.row(blue(texts.BTN_NS_DONE, DomSvcCB(id=service_id, action="nsdone")))
    return kb.cancel(ServiceCB(kind="domain", id=service_id)).markup()


def ns_confirm(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_NS_SUBMIT, DomSvcCB(id=service_id, action="nssend")))
        .cancel(ServiceCB(kind="domain", id=service_id))
        .markup()
    )


def whois_view(service_id: int) -> InlineKeyboardMarkup:
    return back_to(ServiceCB(kind="domain", id=service_id))


def renew_years(service_id: int, years_prices: list[tuple[int, int]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for years, price in years_prices:
        kb.row(blue(years_label(years, price), DomSvcCB(id=service_id, action="ry", arg=years)))
    return kb.back(ServiceCB(kind="domain", id=service_id)).markup()


def renew_details(service_id: int, years: int, token: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_PAY_RENEW, DomSvcCB(id=service_id, action="rpay", arg=years, tok=token)))
        .row(blue(common.BTN_DISCOUNT, DomSvcCB(id=service_id, action="rdisc", arg=years)))
        .back(ServiceCB(kind="domain", id=service_id, action="renew"))
        .markup()
    )


def renew_done(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_DOMAIN, ServiceCB(kind="domain", id=service_id)))
        .back(DomCB(action="mine"))
        .markup()
    )


# ======================================================================================= admin


def admin_home(counts: dict[str, int], sales_enabled: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(blue(texts.BTN_ADM_TLDS, AdTldCB(action="list")))
    kb.row(blue(with_count(texts.BTN_ADM_PENDING, counts.get("pending", 0)), AdDomCB(action="orders")))
    kb.row(blue(with_count(texts.BTN_ADM_NS_REVIEWS, counts.get("ns_review", 0)), AdDomCB(action="nsr")))
    kb.row(blue(texts.BTN_ADM_ALL, AdDomCB(action="all")), blue(texts.BTN_ADM_SEARCH, AdDomCB(action="search")))
    if sales_enabled:
        kb.row(red(texts.BTN_ADM_SALES_OFF, AdDomCB(action="sales")))
    else:
        kb.row(green(texts.BTN_ADM_SALES_ON, AdDomCB(action="sales")))
    return kb.back(AdminCB(section="home")).markup()


def admin_tlds(items: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for tld_id, label in items:
        kb.row(blue(label, AdTldCB(action="view", id=tld_id)))
    kb.row(green(texts.BTN_ADM_TLD_ADD, AdTldCB(action="add")))
    return kb.back(AdminCB(section="domains")).markup()


def tld_label(tld: str, price: int, active: bool) -> str:
    return fit(texts.TLD_LABEL.format(tld=tld, price=num(price), icon="✅" if active else "⛔️"), 32)


def admin_tld(tld_id: int, active: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(
        blue(texts.BTN_ADM_TLD_REGISTER, AdTldCB(action="edit", id=tld_id, arg=2)),
        blue(texts.BTN_ADM_TLD_RENEW, AdTldCB(action="edit", id=tld_id, arg=3)),
    )
    kb.row(blue(texts.BTN_ADM_TLD_NAME, AdTldCB(action="edit", id=tld_id, arg=1)))
    kb.row(
        red(texts.BTN_ADM_TLD_DISABLE, AdTldCB(action="toggle", id=tld_id))
        if active
        else green(texts.BTN_ADM_TLD_ENABLE, AdTldCB(action="toggle", id=tld_id)),
        red(texts.BTN_ADM_TLD_DELETE, AdTldCB(action="del", id=tld_id)),
    )
    return kb.back(AdTldCB(action="list")).markup()


def admin_tld_delete(tld_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(texts.BTN_ADM_DELETE_CONFIRM, AdTldCB(action="delok", id=tld_id)))
        .back(AdTldCB(action="view", id=tld_id))
        .markup()
    )


def admin_tld_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_ADM_SAVE, AdTldCB(action="save")))
        .cancel(AdTldCB(action="list"))
        .markup()
    )


def origin_back(origin: int) -> CallbackData:
    if origin == ORIGIN_ORDERS:
        return AdDomCB(action="orders")
    if origin == ORIGIN_NS:
        return AdDomCB(action="nsr")
    if origin == ORIGIN_MENU:
        return AdminCB(section="domains")
    return AdDomCB(action="all")


def admin_list(
    items: list[tuple[int, str]], action: str, page: int, has_next: bool, origin: int
) -> InlineKeyboardMarkup:
    kb = Kb()
    for service_id, label in items:
        kb.row(blue(label, AdDomCB(action="view", id=service_id, arg=origin)))
    kb.row(
        blue(common.BTN_PREV, AdDomCB(action=action, arg=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AdDomCB(action=action, arg=page + 1)) if has_next else None,
    )
    if action == "all":
        kb.row(blue(texts.BTN_ADM_SEARCH, AdDomCB(action="search")))
    return kb.back(AdminCB(section="domains")).markup()


def admin_search_results(items: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for service_id, label in items:
        kb.row(blue(label, AdDomCB(action="view", id=service_id, arg=ORIGIN_ALL)))
    return kb.back(AdDomCB(action="all")).markup()


def admin_domain(service_id: int, order_status: str, service_status: str, origin: int) -> InlineKeyboardMarkup:
    kb = Kb()
    if order_status == DomainStatus.AWAITING_ADMIN.value and service_status == ServiceStatus.PENDING.value:
        kb.row(
            green(texts.BTN_ADM_APPROVE_ORDER, AdDomCB(action="ok", id=service_id, arg=origin)),
            red(texts.BTN_ADM_REJECT, AdDomCB(action="no", id=service_id, arg=origin)),
        )
    if order_status == DomainStatus.NS_REVIEW.value:
        kb.row(green(texts.BTN_ADM_APPROVE_NS, AdDomCB(action="nsok", id=service_id, arg=origin)))
        kb.row(red(texts.BTN_ADM_REJECT_NS, AdDomCB(action="nsno", id=service_id, arg=origin)))
    kb.row(
        blue(texts.BTN_ADM_SET_STATUS, AdDomCB(action="st", id=service_id, arg=origin)),
        blue(texts.BTN_ADM_EDIT_NS, AdDomCB(action="ns", id=service_id, arg=origin)),
    )
    kb.row(blue(texts.BTN_WHOIS, AdDomCB(action="whois", id=service_id, arg=origin)))
    return kb.back(origin_back(origin)).markup()


def admin_view_button(service_id: int, origin: int = ORIGIN_MENU) -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_ADM_VIEW, AdDomCB(action="view", id=service_id, arg=origin))).markup()


def admin_reason(service_id: int, origin: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(common.BTN_SKIP, AdDomCB(action="rskip", id=service_id, arg=origin)))
        .cancel(AdDomCB(action="view", id=service_id, arg=origin))
        .markup()
    )


def admin_status(service_id: int, origin: int, options: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for index, label in options:
        kb.row(blue(label, AdDomCB(action="set", id=service_id, arg=origin, v=index)))
    return kb.back(AdDomCB(action="view", id=service_id, arg=origin)).markup()


def admin_ns_step(service_id: int, origin: int, step: int) -> InlineKeyboardMarkup:
    kb = Kb()
    if step > 2:
        kb.row(blue(texts.BTN_NS_DONE, AdDomCB(action="nsdone", id=service_id, arg=origin)))
    return kb.cancel(AdDomCB(action="view", id=service_id, arg=origin)).markup()


def admin_ns_confirm(service_id: int, origin: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_ADM_SAVE, AdDomCB(action="nssave", id=service_id, arg=origin)))
        .cancel(AdDomCB(action="view", id=service_id, arg=origin))
        .markup()
    )


def admin_back_to_domain(service_id: int, origin: int) -> InlineKeyboardMarkup:
    return back_to(AdDomCB(action="view", id=service_id, arg=origin))
