"""Reseller admin (section='reseller'): plans CRUD, deliver pending orders (FSM).

Owner: feature D.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.reseller")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
