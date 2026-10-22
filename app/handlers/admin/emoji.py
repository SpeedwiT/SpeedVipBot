"""Premium emoji (section='emoji'): FSM normal emoji -> premium emoji message, list, delete.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.emoji")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
