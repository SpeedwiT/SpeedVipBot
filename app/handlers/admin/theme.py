"""Theme (section='theme'): every button's color / label / premium icon, QR card design, color mode.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.theme")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
