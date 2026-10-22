"""General settings (section='settings'): shop name, welcome text, support group, support username, maintenance, button color mode, force-join toggle.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.settings")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
