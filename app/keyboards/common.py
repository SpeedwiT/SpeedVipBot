"""Callback data shared across features (navigation entry points) and common keyboards.

Prefix registry (callback_data prefixes must be unique):
  m   MenuCB          main-menu entry points            (foundation)
  a   AdminCB         admin-panel section entry points  (foundation)
  sv  ServiceCB       a user's service (view/renew/...) (foundation list; per-kind handlers)
  top TopupCB         open wallet top-up with an amount (foundation shortcut; wallet feature)
  fj  ForceJoinCB     force-join check                  (foundation)
  al  AdminListCB     admin data browser (users / invoices / orders / ledger), shared by F, A, H
  Feature prefixes: w*/aw* wallet, v*/av* VPN, x*/ax* VPS, d*/ad* domains, r*/ar* reseller,
  tk*/q*/u*/at* support + AI + tutorials, h* admin shell (hst hu hb hs hc he ht hf hm),
  bk* backups, dc* data center.
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.texts import common
from app.ui.buttons import Kb, blue, green, red


class MenuCB(CallbackData, prefix="m"):
    """Main-menu entry points. action: home | buy | cat | test | vps | domain | reseller | services |
    renew | wallet | referral | account | tutorials | support | admin | virtual | botlic (seller's bot: buy a bot license). `arg` carries an id (e.g. category)."""

    action: str
    arg: int = 0


class AdminCB(CallbackData, prefix="a"):
    """Admin-panel sections. section: home | stats | users | broadcast | settings | emoji | theme |
    force_join | admins | payments | discounts | referral | panels | vpn | vps | domains | reseller |
    tickets | ai | tutorials | backup (H) | data (H: data center — orders, global search, exports) |
    botlicense | vendor (seller's bot) | virtual (virtual services shop) | updater."""

    section: str


class MenuToggleCB(CallbackData, prefix="mt"):
    """Admin: turn a main-menu button on/off. key = app.services.menu_items key."""

    key: str


class RestartCB(CallbackData, prefix="rst"):
    """Admin: confirm a full restart. do = all."""

    do: str = "all"


class ServiceCB(CallbackData, prefix="sv"):
    """A user's service. Each feature handles its own `kind` (vpn/vps/domain/reseller/virtual).
    action: view | renew | (feature-specific actions)."""

    kind: str
    id: int
    action: str = "view"


class AdminListCB(CallbackData, prefix="al"):
    """Admin data browser, shared so features can link to each other's lists and cards.

    what (owner):  users (F) list · user (F) one user's card, id = user id
                   invoices (A) list · invoice (A) one invoice, id = invoice id
                   tx (A) wallet ledger list
                   orders (H) list of services of every kind · order (H) one service, id = service id
    id:    for lists, a user-id filter (0 = all users); for single cards, the object id
    f:     filter token defined by the owner (e.g. "paid", "vps", "review"); "" = all
    page:  0-based page number
    """

    what: str
    id: int = 0
    f: str = ""
    page: int = 0


class TopupCB(CallbackData, prefix="top"):
    """Open the wallet top-up flow, optionally pre-filled with an amount (Toman)."""

    amount: int = 0


class ForceJoinCB(CallbackData, prefix="fj"):
    action: str = "check"


def home_button() -> object:
    return red(common.BTN_BACK, MenuCB(action="home"))


def back_to_menu() -> InlineKeyboardMarkup:
    return Kb().row(red(common.BTN_BACK, MenuCB(action="home"))).markup()


def insufficient_balance(missing: int, back: CallbackData | str) -> InlineKeyboardMarkup:
    """Shown by every purchase flow when the wallet balance is too low."""
    return (
        Kb()
        .row(green(common.BTN_TOPUP_MISSING, TopupCB(amount=missing)))
        .row(red(common.BTN_BACK, back))
        .markup()
    )


def admin_home_button() -> object:
    return red(common.BTN_BACK, AdminCB(section="home"))


def cancel_only(callback: CallbackData | str) -> InlineKeyboardMarkup:
    return Kb().row(red(common.BTN_CANCEL, callback)).markup()


__all__ = [
    "AdminCB",
    "AdminListCB",
    "ForceJoinCB",
    "MenuCB",
    "ServiceCB",
    "TopupCB",
    "admin_home_button",
    "back_to_menu",
    "blue",
    "cancel_only",
    "green",
    "home_button",
    "insufficient_balance",
    "red",
]
