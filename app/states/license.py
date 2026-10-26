"""FSM states of the bot license feature."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class LicenseCode(StatesGroup):
    """User: type a license code."""

    code = State()


class LicenseAdmin(StatesGroup):
    plan_title = State()
    plan_days = State()
    plan_price = State()
    plan_confirm = State()
    gen_days = State()
    gen_count = State()
    gen_deadline = State()
    gen_note = State()
    gen_confirm = State()
    search = State()
    extend = State()
    info = State()
