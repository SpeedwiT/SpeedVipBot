"""Tutorials list/details and the tutorial channel. Entry point: MenuCB(action='tutorials').

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.tutorials")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
