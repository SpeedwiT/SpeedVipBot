"""VPN products (section='vpn'): categories & plans CRUD (FSM), custom plan pricing, test account settings, reset a user's test account.

Owner: feature B3.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.vpn")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
