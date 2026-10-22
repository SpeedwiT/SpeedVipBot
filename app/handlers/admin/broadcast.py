"""Broadcast (section='broadcast'): FSM to collect the message, confirm, queue the worker job.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.broadcast")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
