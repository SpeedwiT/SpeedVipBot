"""FSM states of the admin data center (feature H)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class DataStates(StatesGroup):
    search = State()  # global search query
    extend_days = State()  # manual extension: number of days
    note = State()  # admin note text
    confirm = State()  # summary shown (extend / note); waiting for 🟢 confirm
