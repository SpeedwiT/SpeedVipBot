"""Data center admin (section='data'): all orders of every kind, global search, Excel/CSV exports.

Owner: feature H.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.data")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
