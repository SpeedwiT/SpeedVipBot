"""License gate: when `K.LICENSE_ENABLED` is on, users without an active license only reach the license,
wallet, support, tutorials and main-menu screens. Admins and group chats are never gated.

It is an inner middleware, so it runs after a handler matched and decides by the handler's router.
"""

from __future__ import annotations

from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.context import App
from app.db.models import User
from app.keyboards.common import MenuCB
from app.middlewares.base import Handler
from app.services import license as lic

OPEN_ROUTERS = frozenset(
    {"user.license", "user.wallet", "user.support", "user.tutorials", "user.botshop", "botlicense", "fallback"}
)
OPEN_START_ACTIONS = frozenset({"home", "account"})  # from user.start; "my services" stays locked


def _is_open(event: TelegramObject, data: dict[str, Any]) -> bool:
    router = data.get("event_router")
    name = getattr(router, "name", "")
    if name in OPEN_ROUTERS or name.startswith("admin."):
        return True
    if name != "user.start":
        return False
    if isinstance(event, Message):
        return True  # /start, /menu
    callback = data.get("callback_data")
    if isinstance(callback, MenuCB):
        return callback.action in OPEN_START_ACTIONS
    return True  # the force-join check


class LicenseMiddleware(BaseMiddleware):
    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        user: User | None = data.get("user")
        if user is None or data.get("is_admin") or _is_open(event, data):
            return await handler(event, data)
        app: App = data["app"]
        if await lic.has_access(app, data["session"], user.id):
            return await handler(event, data)
        from app.handlers.user.license import show_gate  # avoid an import cycle

        state = data.get("state")
        if state is not None:
            await state.clear()
        if isinstance(event, CallbackQuery):
            await event.answer()
        await show_gate(event, app)
        return None
