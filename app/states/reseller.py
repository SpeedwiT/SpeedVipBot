"""FSM states of the reseller-panel feature (user purchase/renewal and admin forms)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class ResellerBuy(StatesGroup):
    """User purchase: panel username and password (automatic products) and discount code."""

    username = State()
    password = State()
    discount = State()


class ResellerRenew(StatesGroup):
    discount = State()


class ResellerProductForm(StatesGroup):
    """Admin: add a product, one question per step."""

    title = State()
    traffic = State()
    users = State()
    delivery = State()
    panel_type = State()
    days = State()
    price = State()
    description = State()
    confirm = State()


class ResellerProductEdit(StatesGroup):
    """Admin: edit one field of an existing product."""

    value = State()


class ResellerDeliver(StatesGroup):
    """Admin: deliver a pending order manually, or edit the credentials of a delivered account."""

    url = State()
    username = State()
    password = State()
    notes = State()
    confirm = State()


class ResellerReject(StatesGroup):
    """Admin: reject a pending order and refund it."""

    reason = State()
    confirm = State()


class ResellerInfo(StatesGroup):
    """Admin: edit the "توضیحات" text (K.RESELLER_INFO)."""

    text = State()


class ResellerTest(StatesGroup):
    """User: desired username for Nova test panel."""

    username = State()


class NovaTestConfig(StatesGroup):
    """Admin: edit Nova test panel GB or days."""

    value = State()
