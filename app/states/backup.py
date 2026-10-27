"""FSM states of the admin section "💾 پشتیبان‌گیری" (feature H)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class BackupStates(StatesGroup):
    interval = State()  # custom automatic-backup interval (hours)
    keep = State()  # how many files to keep
    channel = State()  # backup destination: forwarded post / @username / numeric id
    upload = State()  # waiting for a backup file to restore
    confirm = State()  # restore summary shown; waiting for the two confirmations
    config_upload = State()  # waiting for a settings backup (.json) to restore
