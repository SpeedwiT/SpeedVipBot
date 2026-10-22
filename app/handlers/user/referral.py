"""Referral (زیرمجموعه گیری): invite link, stats, earnings. Entry point: MenuCB(action='referral').

Owner: feature A.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.referral")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
