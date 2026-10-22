"""Support menu (tickets + AI), tickets with priority, threaded replies. Entry point: MenuCB(action='support').

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.support")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
