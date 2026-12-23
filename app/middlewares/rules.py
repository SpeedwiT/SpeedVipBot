"""Bot Rules gate middleware: when RULES_ENABLED and RULES_FORCE are ON, blocks all bot
menus/buttons until the user accepts the rules (both new and existing users)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.context import App
from app.handlers.user.rules import RulesCB
from app.services import rules as rules_svc
from app.ui.screen import render

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


class RulesMiddleware(BaseMiddleware):
    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        if data.get("is_admin"):
            return await handler(event, data)
        if isinstance(event, Message):
            if event.chat.type != ChatType.PRIVATE or event.contact is not None:
                return await handler(event, data)
        elif isinstance(event, CallbackQuery):
            if event.message is not None and event.message.chat.type != ChatType.PRIVATE:
                return await handler(event, data)
            if (event.data or "").startswith(("rules:", "fj:")):
                return await handler(event, data)
        else:
            return await handler(event, data)

        user = data.get("user")
        if user is None:
            return await handler(event, data)

        app: App = data["app"]
        if not await rules_svc.is_enabled(app) or not await rules_svc.is_forced(app):
            return await handler(event, data)
        if await rules_svc.has_accepted(app, user.id):
            return await handler(event, data)

        text = await rules_svc.rules_text(app)
        markup = await rules_svc.accept_markup(app, RulesCB(action="accept"))
        if isinstance(event, CallbackQuery):
            try:
                await event.answer("⚠️ لطفاً ابتدا قوانین ربات را تایید کنید.", show_alert=True)
            except Exception:
                pass
        await render(event, app, text, markup)
        return None
