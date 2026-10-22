"""VPS admin (section='vps'): plans CRUD, deliver pending orders (FSM: IP -> user -> password), handle rebuild/shutdown/restart requests.

Owner: feature C1.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.vps")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
