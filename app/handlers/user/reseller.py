"""Reseller panel: plans, purchase (manual delivery), my reseller accounts (ServiceCB kind='reseller'). Entry point: MenuCB(action='reseller').

Owner: feature D.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.reseller")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
