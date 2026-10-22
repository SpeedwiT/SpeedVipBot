"""Admin home menu (AdminCB section='home') and statistics (section='stats'). /admin command.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.home")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
