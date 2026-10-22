"""VipBot: aiogram Bot with premium emojis and button colors applied to every outgoing request."""

from __future__ import annotations

import logging
import time
from typing import Any

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import TelegramMethod
from aiogram.methods.base import Response, TelegramType

from app.services.emoji import EmojiService
from app.ui.emoji import EMPTY, UiStyle, apply_to_html, apply_to_markup

logger = logging.getLogger(__name__)

EMOJI_COOLDOWN = 600  # seconds premium emojis stay off after Telegram rejected them


def _resolve_parse_mode(bot: Bot, value: Any) -> str | None:
    if isinstance(value, Default):
        return bot.default[value.name] if bot.default else None
    return value


def transform_method(bot: Bot, method: TelegramMethod[Any], style: UiStyle) -> TelegramMethod[Any]:
    """Return a copy of `method` with premium emojis, button theme and color markers applied."""
    if style.is_noop:
        return method
    emojis = style.emojis
    update: dict[str, Any] = {}
    fields = type(method).model_fields
    html_mode = "parse_mode" in fields and (
        (_resolve_parse_mode(bot, getattr(method, "parse_mode", None)) or "").lower() == "html"
    )
    if emojis and html_mode:
        for field in ("text", "caption"):
            value = getattr(method, field, None) if field in fields else None
            if isinstance(value, str) and value:
                new_value = apply_to_html(value, emojis)
                if new_value != value:
                    update[field] = new_value
    if "reply_markup" in fields:
        markup = getattr(method, "reply_markup", None)
        if markup is not None:
            new_markup = apply_to_markup(markup, emojis, style.color_mode, style.theme)
            if new_markup is not markup:
                update["reply_markup"] = new_markup
    return method.model_copy(update=update) if update else method


def _without_icons(theme: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {k: {kk: vv for kk, vv in v.items() if kk != "icon"} for k, v in theme.items()}


class PremiumEmojiMiddleware(BaseRequestMiddleware):
    """Outgoing-request middleware: scans every message/caption/keyboard the bot sends."""

    def __init__(self, emoji_service: EmojiService) -> None:
        self.emoji_service = emoji_service
        self._disabled_until = 0.0

    async def __call__(
        self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot, method: TelegramMethod[TelegramType]
    ) -> Response[TelegramType]:
        try:
            style = await self.emoji_service.current()
        except Exception:  # the database is down: send the message untouched rather than failing
            logger.exception("Could not load premium emoji settings")
            return await make_request(bot, method)
        if time.monotonic() < self._disabled_until:
            style = UiStyle(EMPTY, style.color_mode, _without_icons(style.theme))
        transformed = transform_method(bot, method, style)
        if transformed is method:
            return await make_request(bot, method)
        try:
            return await make_request(bot, transformed)
        except TelegramBadRequest as exc:
            uses_premium = bool(style.emojis) or any(v.get("icon") for v in style.theme.values())
            if not uses_premium or "not modified" in str(exc).lower():
                raise
            # Telegram may reject custom emojis (e.g. the bot owner has no Premium). Retry without them.
            plain = transform_method(bot, method, UiStyle(EMPTY, style.color_mode, _without_icons(style.theme)))
            response = await make_request(bot, plain)
            self._disabled_until = time.monotonic() + EMOJI_COOLDOWN
            logger.warning("Premium emojis rejected by Telegram (%s); disabled for %ss", exc, EMOJI_COOLDOWN)
            return response


class VipBot(Bot):
    def __init__(self, token: str, *, emoji_service: EmojiService | None = None, **kwargs: Any) -> None:
        super().__init__(token, **kwargs)
        self.emoji_service = emoji_service
        if emoji_service is not None:
            self.session.middleware(PremiumEmojiMiddleware(emoji_service))

    async def __call__(
        self, method: TelegramMethod[TelegramType], request_timeout: int | None = None, **kwargs: Any
    ) -> TelegramType:
        # aiogram passes request_timeout (and may pass more keyword arguments in future versions);
        # accept them all so overriding __call__ never breaks API calls.
        return await super().__call__(method, request_timeout=request_timeout)
