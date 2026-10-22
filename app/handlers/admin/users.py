"""Users: search by id/username, profile, balance +/- (FSM), ban/unban, user's services/invoices (section='users').

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.users")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
