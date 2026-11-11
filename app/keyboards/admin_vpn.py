"""Callback data and keyboards of the admin VPN sections (panels, VPN products).

Prefixes (all start with "av", feature B3):
  avp   AvPanelCB      panel list / detail / test / status / edit / toggle / delete
  avpf  AvPanelFormCB  buttons inside the panel forms (type, skip, SSL, inbound toggles, save)
  avv   AvVpnCB        VPN products home, custom plan and test-account settings
  avc   AvCatCB        VPN categories
  avl   AvPlanCB       VPN plans
  avf   AvFormCB       buttons inside the category / plan / setting forms (skip, unlimited, choices, save)
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.enums import PanelType
from app.keyboards.common import AdminCB
from app.texts import admin_vpn as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit


class AvPanelCB(CallbackData, prefix="avp"):
    """action: list | view | add | test | status | status_all | edit | edit_field | ssl | toggle |
    delete | delete_ok. `arg` carries a field name or the screen to go back to."""

    action: str
    id: int = 0
    arg: str = ""


class AvPanelFormCB(CallbackData, prefix="avpf"):
    """action: type | skip | ssl | inb | all | none | done | refetch | manual | more | finish |
    nosave | save | clear."""

    action: str
    arg: str = ""


class AvVpnCB(CallbackData, prefix="avv"):
    """action: home | custom | custom_toggle | test | test_toggle | reset_user | reset_all |
    reset_all_ok | set (arg = setting key)."""

    action: str
    arg: str = ""


class AvCatCB(CallbackData, prefix="avc"):
    """action: list | view | add | edit (arg = field) | toggle (arg = field) | move (arg = up/down) |
    delete | delete_ok."""

    action: str
    id: int = 0
    arg: str = ""


class AvPlanCB(CallbackData, prefix="avl"):
    """action: cats | list (id = category) | view | add (id = category) | edit (arg = field) |
    toggle | move (arg = up/down) | delete | delete_ok."""

    action: str
    id: int = 0
    arg: str = ""


class AvFormCB(CallbackData, prefix="avf"):
    """action: skip | unl | pick (arg = choice value) | save."""

    action: str
    arg: str = ""


PANEL_TYPE_BUTTONS = (
    (PanelType.MARZBAN.value, t.BTN_TYPE_MARZBAN),
    (PanelType.XUI.value, t.BTN_TYPE_XUI),
    (PanelType.PASARGUARD.value, t.BTN_TYPE_PASARGUARD),
    (PanelType.HMPANEL.value, t.BTN_TYPE_HMPANEL),
    (PanelType.NOVA.value, t.BTN_TYPE_NOVA),
)


def admin_home() -> InlineKeyboardButton:
    return red(common.BTN_BACK, AdminCB(section="home"))


def label_with(text: str, suffix: str, limit: int = 32) -> str:
    """Dynamic label: `text` shortened so that `suffix` (status emoji, price...) always fits."""
    suffix = suffix.strip()
    if not suffix:
        return fit(text, limit)
    return f"{fit(text, max(4, limit - len(suffix) - 1))} {suffix}"


# ---------------------------------------------------------------- panels


def panel_form_step(cancel: CallbackData, *, skip: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if skip:
        kb.row(blue(common.BTN_SKIP, AvPanelFormCB(action="skip")))
    return kb.cancel(cancel).markup()


def panel_types(cancel: CallbackData) -> InlineKeyboardMarkup:
    kb = Kb()
    for value, label in PANEL_TYPE_BUTTONS:
        kb.row(blue(label, AvPanelFormCB(action="type", arg=value)))
    return kb.cancel(cancel).markup()


def panel_ssl(cancel: CallbackData) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_SSL_ON, AvPanelFormCB(action="ssl", arg="1")))
        .row(blue(t.BTN_SSL_OFF, AvPanelFormCB(action="ssl", arg="0")))
        .cancel(cancel)
        .markup()
    )


def panel_summary(cancel: CallbackData) -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_SAVE_PANEL, AvPanelFormCB(action="save"))).cancel(cancel).markup()


def confirm_save(save: CallbackData, cancel: CallbackData) -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_SAVE, save)).cancel(cancel).markup()


def manual_more(cancel: CallbackData) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            green(t.BTN_ADD_ANOTHER_ID, AvPanelFormCB(action="more")),
            green(t.BTN_FINISH, AvPanelFormCB(action="finish")),
        )
        .cancel(cancel)
        .markup()
    )


# ---------------------------------------------------------------- VPN products


def form_step(
    cancel: CallbackData,
    *,
    choices: list[tuple[str, str]] | None = None,
    skip: bool = False,
    unlimited: bool = False,
    clear: bool = False,
) -> InlineKeyboardMarkup:
    """Keyboard of one form question: choice buttons, ♾ / skip / clear, red cancel."""
    kb = Kb()
    for label, value in choices or []:
        kb.row(blue(label, AvFormCB(action="pick", arg=value)))
    if unlimited:
        kb.row(blue(t.BTN_UNLIMITED, AvFormCB(action="unl")))
    if skip:
        kb.row(blue(common.BTN_SKIP, AvFormCB(action="skip")))
    if clear:
        kb.row(red(t.BTN_CLEAR_VALUE, AvFormCB(action="clear")))
    return kb.cancel(cancel).markup()


def form_confirm(label: str, cancel: CallbackData) -> InlineKeyboardMarkup:
    return Kb().row(green(label, AvFormCB(action="save"))).cancel(cancel).markup()


def toggle_button(active: bool, callback: CallbackData, on: str = t.BTN_DISABLE, off: str = t.BTN_ENABLE):
    """Active row: red "disable"; inactive row: blue "enable"."""
    return red(on, callback) if active else blue(off, callback)


__all__ = [
    "AvCatCB",
    "AvFormCB",
    "AvPanelCB",
    "AvPanelFormCB",
    "AvPlanCB",
    "AvVpnCB",
    "PANEL_TYPE_BUTTONS",
    "admin_home",
    "confirm_save",
    "form_confirm",
    "form_step",
    "label_with",
    "manual_more",
    "panel_form_step",
    "panel_ssl",
    "panel_summary",
    "panel_types",
    "toggle_button",
]


class AvDeliverCB(CallbackData, prefix="avd"):
    """Manual delivery of a VPN order (from the admin sale notification)."""

    action: str  # start | cancel
    id: int = 0


def deliver_kb(service_id: int) -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_DELIVER, AvDeliverCB(action="start", id=service_id))).markup()
