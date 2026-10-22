"""Payments (section='payments'): cards (FSM), min/max/presets, gateways, USD rate, pending receipts review, invoice search by TXN code.

Owner: feature A.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.payments")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
