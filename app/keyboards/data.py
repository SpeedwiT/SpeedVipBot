"""Keyboards of the admin data center "📂 مرکز داده" (feature H).

Callback prefixes: dc (DataCB). The orders list/card use the shared AdminListCB(what="orders"|"order").

Filter token of the orders list (`AdminListCB.f`): "<kind>.<status>", kind in KIND_TOKENS, status in
STATUS_TOKENS (e.g. "vps.act"; "" = "all.all"). A card carries the list state to return to as
f = "<kind>.<status>.<user filter>" and page = list page.
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.enums import ServiceStatus
from app.keyboards.common import AdminCB, AdminListCB
from app.texts import common
from app.texts import data as t
from app.ui.buttons import Kb, blue, green, red

ORDERS_PAGE = 10
KIND_TOKENS: dict[str, str | None] = {"all": None, "vpn": "vpn", "vps": "vps", "dom": "domain", "res": "reseller", "vir": "virtual", "bl": "botlicense"}
STATUS_TOKENS: dict[str, str | None] = {
    "all": None,
    "act": ServiceStatus.ACTIVE.value,
    "pen": ServiceStatus.PENDING.value,
    "exp": ServiceStatus.EXPIRED.value,
    "sus": ServiceStatus.SUSPENDED.value,
    "can": ServiceStatus.CANCELLED.value,
    "fail": ServiceStatus.FAILED.value,
}


class DataCB(CallbackData, prefix="dc"):
    """action: search | exp (choose dataset) | expd (arg=dataset) | expp (arg="dataset.period") |
    ext / st / note / notedel (id=service, arg=list state, page) | sts (arg="status~state") |
    ok (id=service, arg=token: confirm an FSM form) | del (id=service, arg=list state) |
    delok (id=service, arg="bot|panel~state") | refresh."""

    action: str
    arg: str = ""
    id: int = 0
    page: int = 0


def parse_filter(token: str) -> tuple[str, str]:
    parts = (token or "").split(".")
    kind = parts[0] if parts and parts[0] in KIND_TOKENS else "all"
    status = parts[1] if len(parts) > 1 and parts[1] in STATUS_TOKENS else "all"
    return kind, status


def parse_state(token: str) -> tuple[str, int]:
    """Card return state "kind.status.uid" -> ("kind.status", uid)."""
    parts = (token or "").split(".")
    kind, status = parse_filter(".".join(parts[:2]))
    try:
        uid = max(0, int(parts[2])) if len(parts) > 2 else 0
    except ValueError:
        uid = 0
    return f"{kind}.{status}", uid


def state_token(filter_token: str, uid: int) -> str:
    kind, status = parse_filter(filter_token)
    return f"{kind}.{status}.{uid}"


def home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_ALL_USERS, AdminListCB(what="users")), blue(t.BTN_ALL_INVOICES, AdminListCB(what="invoices")))
        .row(blue(t.BTN_ALL_ORDERS, AdminListCB(what="orders")), blue(t.BTN_ALL_TX, AdminListCB(what="tx")))
        .row(blue(t.BTN_SEARCH, DataCB(action="search")), blue(t.BTN_EXPORT, DataCB(action="exp")))
        .row(blue(t.BTN_REFRESH, DataCB(action="refresh")))
        .back(AdminCB(section="home"))
        .markup()
    )


def back_to_home() -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_BACK_TO_DATA, AdminCB(section="data"))).markup()


def orders(
    items: list[tuple[str, int]],
    *,
    uid: int,
    kind: str,
    status: str,
    page: int,
    pages: int,
    kind_counts: dict[str, int],
    status_counts: dict[str, int],
) -> InlineKeyboardMarkup:
    kb = Kb()
    kind_buttons = []
    for token, value in KIND_TOKENS.items():
        name = t.FILTER_ALL if value is None else t.KIND_NAMES[value]
        label = t.KIND_FILTER_LABEL.format(mark=t.FILTER_MARK if token == kind else "", name=name, count=kind_counts.get(token, 0))
        kind_buttons.append(blue(label, AdminListCB(what="orders", id=uid, f=f"{token}.{status}")))
    kb.rows(kind_buttons, width=3)
    status_buttons = []
    for token, value in STATUS_TOKENS.items():
        name = t.FILTER_ALL if value is None else t.STATUS_SHORT[value]
        label = t.KIND_FILTER_LABEL.format(mark=t.FILTER_MARK if token == status else "", name=name, count=status_counts.get(token, 0))
        status_buttons.append(blue(label, AdminListCB(what="orders", id=uid, f=f"{kind}.{token}")))
    kb.rows(status_buttons, width=4)
    back_state = f"{kind}.{status}.{uid}"
    for label, service_id in items:
        kb.row(blue(label, AdminListCB(what="order", id=service_id, f=back_state, page=page)))
    kb.row(
        blue(common.BTN_PREV, AdminListCB(what="orders", id=uid, f=f"{kind}.{status}", page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AdminListCB(what="orders", id=uid, f=f"{kind}.{status}", page=page + 1)) if page + 1 < pages else None,
    )
    if uid:
        kb.row(
            blue(t.BTN_OWNER, AdminListCB(what="user", id=uid)),
            blue(t.BTN_CLEAR_USER, AdminListCB(what="orders", f=f"{kind}.{status}")),
        )
    kb.row(red(t.BTN_BACK_TO_DATA, AdminCB(section="data")))
    return kb.markup()


def list_back(state: str, page: int) -> AdminListCB:
    filter_token, uid = parse_state(state)
    return AdminListCB(what="orders", id=uid, f=filter_token, page=page)


def back_to_list(state: str, page: int) -> InlineKeyboardMarkup:
    """Only a way back to the order list — used after the order itself has been deleted."""
    return Kb().row(red(t.BTN_BACK_TO_ORDERS, list_back(state, page))).markup()


def order(service_id: int, user_id: int, state: str, page: int, invoices: list[tuple[str, int]]) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(blue(t.BTN_OWNER, AdminListCB(what="user", id=user_id)), blue(t.BTN_USER_ORDERS, AdminListCB(what="orders", id=user_id)))
    for label, invoice_id in invoices[:5]:
        kb.row(blue(label, AdminListCB(what="invoice", id=invoice_id)))
    kb.row(
        blue(t.BTN_EXTEND, DataCB(action="ext", id=service_id, arg=state, page=page)),
        blue(t.BTN_STATUS, DataCB(action="st", id=service_id, arg=state, page=page)),
    )
    kb.row(blue(t.BTN_NOTE, DataCB(action="note", id=service_id, arg=state, page=page)))
    kb.row(red(t.BTN_BACK_TO_ORDERS, list_back(state, page)))
    return kb.markup()


def card_cb(service_id: int, state: str, page: int) -> AdminListCB:
    return AdminListCB(what="order", id=service_id, f=state, page=page)


def back_to_card(service_id: int, state: str, page: int) -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_BACK_TO_ORDER, card_cb(service_id, state, page))).markup()


def cancel_to_card(service_id: int, state: str, page: int, *, delete_note: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if delete_note:
        kb.row(red(t.BTN_NOTE_DELETE, DataCB(action="notedel", id=service_id, arg=state, page=page)))
    return kb.cancel(card_cb(service_id, state, page)).markup()


def confirm(service_id: int, token: str, state: str, page: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_CONFIRM, DataCB(action="ok", id=service_id, arg=token)))
        .cancel(card_cb(service_id, state, page))
        .markup()
    )


def statuses(service_id: int, current: str, state: str, page: int) -> InlineKeyboardMarkup:
    buttons = [
        blue(("✅ " if s.value == current else "") + common.SERVICE_STATUS.get(s.value, s.value),
             DataCB(action="sts", id=service_id, arg=f"{s.value}~{state}", page=page))
        for s in ServiceStatus
    ]
    return (
        Kb()
        .rows(buttons, width=2)
        .row(red(t.BTN_DELETE, DataCB(action="del", id=service_id, arg=state, page=page)))
        .row(red(t.BTN_BACK_TO_ORDER, card_cb(service_id, state, page)))
        .markup()
    )


def delete_order(service_id: int, state: str, page: int, *, on_panel: bool) -> InlineKeyboardMarkup:
    """Confirm deleting an order. A VPN order with a live panel account also offers removing the
    account from the panel, so the admin is never left with an orphan user there."""
    kb = Kb()
    if on_panel:
        kb.row(red(t.BTN_DELETE_WITH_PANEL, DataCB(action="delok", id=service_id, arg=f"panel~{state}", page=page)))
    kb.row(red(t.BTN_DELETE_ONLY, DataCB(action="delok", id=service_id, arg=f"bot~{state}", page=page)))
    return kb.row(blue(t.BTN_BACK_TO_ORDER, card_cb(service_id, state, page))).markup()


def search_results(buttons: list) -> InlineKeyboardMarkup:  # noqa: ANN001
    kb = Kb().rows(buttons, width=1)
    return kb.row(red(t.BTN_BACK_TO_DATA, AdminCB(section="data"))).markup()


def search_cancel() -> InlineKeyboardMarkup:
    return Kb().cancel(AdminCB(section="data")).markup()


def export_datasets() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_EXPORT_USERS, DataCB(action="expd", arg="users")), blue(t.BTN_EXPORT_INVOICES, DataCB(action="expd", arg="invoices")))
        .row(blue(t.BTN_EXPORT_ORDERS, DataCB(action="expd", arg="orders")), blue(t.BTN_EXPORT_TX, DataCB(action="expd", arg="tx")))
        .row(red(t.BTN_BACK_TO_DATA, AdminCB(section="data")))
        .markup()
    )


def export_periods(dataset: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_PERIOD_TODAY, DataCB(action="expp", arg=f"{dataset}.today")),
             green(t.BTN_PERIOD_7D, DataCB(action="expp", arg=f"{dataset}.7d")))
        .row(green(t.BTN_PERIOD_30D, DataCB(action="expp", arg=f"{dataset}.30d")),
             green(t.BTN_PERIOD_ALL, DataCB(action="expp", arg=f"{dataset}.all")))
        .row(red(common.BTN_BACK, DataCB(action="exp")))
        .markup()
    )
