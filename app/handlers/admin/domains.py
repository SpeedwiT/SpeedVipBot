"""Domains admin (section='domains'): TLD prices CRUD, approve/reject orders, review nameservers.

Owner: feature C2.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.domains")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
