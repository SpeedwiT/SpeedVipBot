"""Force-join channels (section='force_join'): FSM add (forward/ID -> title -> link), toggle, delete.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.force_join")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
