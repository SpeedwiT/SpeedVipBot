"""FSM states of the VPS feature (user purchase/requests and admin forms)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class VpsShop(StatesGroup):
    """User: typing a discount code for a plan purchase or a renewal."""

    discount = State()


class VpsReq(StatesGroup):
    """User: settings-change / problem request form."""

    details = State()
    photo = State()
    confirm = State()


class AdminVpsForm(StatesGroup):
    """Admin: generic step-by-step form (locations, plans, delivery, server edits, request answers)."""

    input = State()
    confirm = State()


class AdminVpsSearch(StatesGroup):
    query = State()


class AdminVpsOs(StatesGroup):
    """Admin: add / edit a VPS OS option."""

    version = State()
    label = State()
    description = State()
    edit_label = State()
    edit_description = State()
