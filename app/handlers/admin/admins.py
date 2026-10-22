"""Admins (section='admins'): add/remove extra admins via FSM.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.admins")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
