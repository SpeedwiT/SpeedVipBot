"""Discount codes (section='discounts'): FSM create, list, toggle, delete.

Owner: feature A.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.discounts")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
