"""Tickets admin (section='tickets'): open tickets by priority, reply (threaded), close.

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.tickets")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
