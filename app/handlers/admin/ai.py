"""AI admin (section='ai'): enable/disable, daily limit, extra knowledge prompt, model info.

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.ai")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
