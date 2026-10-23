"""Backups admin (section='backup'): manual backup, automatic schedule, server files, restore.

Owner: feature H.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.backup")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
