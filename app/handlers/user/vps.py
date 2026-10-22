"""VPS: plans, Ubuntu version choice, purchase, VPS service view (ServiceCB kind='vps'), rebuild/shutdown/restart requests, host health check. Entry point: MenuCB(action='vps').

Owner: feature C1.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.vps")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
