"""FSM states of the admin VPN forms: panels (add / edit / inbound selection) and VPN products.

Owner: feature B3.
"""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class PanelForm(StatesGroup):
    """Add a panel: one question per step, then a summary with save / cancel."""

    name = State()
    type = State()
    url = State()
    username = State()
    password = State()
    token = State()
    sub_url = State()
    ssl = State()
    confirm = State()


class PanelInbounds(StatesGroup):
    """Inbound / group selection after connecting to the panel (add and edit flows share it)."""

    pick = State()  # toggle buttons for the inbounds fetched from the panel
    failed = State()  # connecting failed: retry / manual IDs / save without test
    manual = State()  # 3x-ui: type one numeric inbound ID
    more = State()  # 3x-ui: "add another ID" / "finish"


class PanelEdit(StatesGroup):
    """Edit one field of a saved panel."""

    value = State()
    confirm = State()


class CategoryForm(StatesGroup):
    title = State()
    icon = State()
    description = State()
    panel_id = State()
    test_enabled = State()
    is_featured = State()
    confirm = State()


class PlanForm(StatesGroup):
    title = State()
    data_gb = State()
    days = State()
    user_limit = State()
    price = State()
    panel_id = State()
    description = State()
    stock = State()
    confirm = State()


class FieldEdit(StatesGroup):
    """Edit one field of a category / plan, or one VPN setting (custom plan, test account)."""

    value = State()
    confirm = State()


class TestReset(StatesGroup):
    """Reset one user's test account: user id (or a forwarded message) -> confirm."""

    user = State()
    confirm = State()


class ManualDeliver(StatesGroup):
    """Admin sends the config / sub link / QR to deliver a manual VPN order to the buyer."""

    content = State()
