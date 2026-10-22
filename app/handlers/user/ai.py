"""AI support chat (OpenRouter): new chat, previous chats, escalation to a ticket.

Owner: feature E.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.ai")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
