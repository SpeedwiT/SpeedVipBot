"""Per-user trace (troubleshooting): for users an admin chose to trace, record which handler answered each
message / button and the form state before and after (app.services.diagnostics)."""

from __future__ import annotations

import time
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.context import App
from app.middlewares.base import Handler
from app.services import diagnostics


def _handler_name(data: dict[str, Any]) -> str:
    handler = data.get("handler")
    callback = getattr(handler, "callback", None)
    if callback is None:
        return "?"
    module = str(getattr(callback, "__module__", "")).removeprefix("app.handlers.")
    return f"{module}.{getattr(callback, '__name__', '?')}"


class TraceMiddleware(BaseMiddleware):
    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        app: App = data["app"]
        user = getattr(event, "from_user", None)
        if user is None or not await diagnostics.is_traced(app, user.id):
            return await handler(event, data)
        state = data.get("state")
        before = await state.get_state() if state is not None else None
        if isinstance(event, CallbackQuery):
            kind, what = "callback", event.data or ""
        elif isinstance(event, Message):
            kind, what = "message", (event.text or event.caption or event.content_type or "")
        else:
            kind, what = type(event).__name__, ""
        entry: dict[str, Any] = {"at": int(time.time()), "kind": kind, "what": what[:60], "handler": _handler_name(data),
                                 "before": before}
        try:
            return await handler(event, data)
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            raise
        finally:
            entry["after"] = await state.get_state() if state is not None else None
            await diagnostics.add_trace(app, user.id, entry)
