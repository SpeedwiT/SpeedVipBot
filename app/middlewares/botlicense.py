"""Bot license gate (outer, after UserMiddleware): an installation without an active license does nothing
for its users. Admins only see the activation screen; creators (and the seller's bot) are never blocked.

Always let through: `/creator`, the `bl:` buttons, a pasted license code and the license/creator forms,
so a fresh installation can be activated and a creator can log in.
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.context import App
from app.keyboards.botlicense import BlCB
from app.middlewares.base import Handler, _event_user_and_chat
from app.services import botlicense as bl
from app.states.botlicense import BotLicenseForm
from app.texts import botlicense as t

logger = logging.getLogger(__name__)

_FORM_STATES = {state.state for state in BotLicenseForm.__all_states__}


async def _always_open(event: TelegramObject, data: dict[str, Any]) -> bool:
    if isinstance(event, CallbackQuery):
        return bool(event.data and event.data.startswith(BlCB.__prefix__ + ":"))
    if isinstance(event, Message):
        text = (event.text or "").strip()
        if text and text.split(maxsplit=1)[0].split("@")[0] == "/creator":
            return True
        if bl.looks_like_license(text):
            return True
        state = data.get("state")
        return state is not None and await state.get_state() in _FORM_STATES
    return False


class BotLicenseMiddleware(BaseMiddleware):
    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        app: App = data["app"]
        status = await bl.status(app)
        if status.active:
            return await handler(event, data)
        from_user, chat = _event_user_and_chat(event)
        if from_user is None or from_user.is_bot:
            return None
        if await bl.is_creator(app, from_user.id):
            return await handler(event, data)
        if chat is not None and chat.type != ChatType.PRIVATE:
            return None  # groups (support chat) stay silent
        if await _always_open(event, data):
            return await handler(event, data)
        try:
            if data.get("is_admin"):
                from app.handlers.botlicense import show_activation  # avoid an import cycle

                state = data.get("state")
                if state is not None:
                    await state.clear()
                if isinstance(event, CallbackQuery):
                    await event.answer()
                await show_activation(event, app, data["bot"], status)
            elif isinstance(event, CallbackQuery):
                await event.answer(t.USER_INACTIVE, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(t.USER_INACTIVE)
        except TelegramAPIError:
            logger.debug("Could not answer while the bot is not licensed", exc_info=True)
        return None
