"""Tutorials admin (section='tutorials'): FSM add (title -> content), list, delete, tutorial channel.

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.tutorials")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
