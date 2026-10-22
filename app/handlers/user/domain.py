"""Domains: WHOIS availability check, purchase, nameserver submission, domain service view (ServiceCB kind='domain'). Entry point: MenuCB(action='domain').

Owner: feature C2.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.domain")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
