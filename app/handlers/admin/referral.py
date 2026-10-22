"""Referral settings (section='referral'): enable, commission percent.

Owner: feature A.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.referral")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
