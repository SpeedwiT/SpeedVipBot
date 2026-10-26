"""VipBot: aiogram Bot with premium emojis and button colors applied to every outgoing request."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetCustomEmojiStickers, TelegramMethod
from aiogram.methods.base import Response, TelegramType

from app.services.emoji import EmojiService
from app.ui.emoji import EMPTY, EmojiMap, UiStyle, apply_to_html, apply_to_markup

logger = logging.getLogger(__name__)

EMOJI_COOLDOWN = 600  # seconds premium emojis stay off when Telegram refuses all of them
PLAIN_FALLBACK_LIMIT = 5  # messages in a row refused with any premium emoji before that happens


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


_EMOJI_ID_RE = re.compile(r'emoji-id="([^"]+)"')


def used_custom_ids(method: TelegramMethod[Any]) -> set[str]:
    """Custom emoji ids a (transformed) method sends: <tg-emoji> tags and button icons."""
    ids: set[str] = set()
    for name in ("text", "caption"):
        value = getattr(method, name, None)
        if isinstance(value, str):
            ids.update(_EMOJI_ID_RE.findall(value))
    markup = getattr(method, "reply_markup", None)
    rows = getattr(markup, "inline_keyboard", None) or getattr(markup, "keyboard", None) or []
    for row in rows:
        for button in row:
            icon = getattr(button, "icon_custom_emoji_id", None)
            if icon:
                ids.add(str(icon))
    return ids


class PremiumEmojiMiddleware(BaseRequestMiddleware):
    """Outgoing-request middleware: scans every message/caption/keyboard the bot sends.

    When Telegram refuses a message with premium emojis, only that message is retried: first without the
    emojis Telegram does not know (checked with getCustomEmojiStickers), then without the most recently
    added emoji of the message, and finally with normal emojis. A refused emoji is left out from then on
    (shown in the admin's emoji list); the other premium emojis keep working everywhere. Only when
    Telegram refuses custom emojis altogether (e.g. no Premium) are they turned off for a while."""

    def __init__(self, emoji_service: EmojiService) -> None:
        self.emoji_service = emoji_service
        self._disabled_until = 0.0
        self._plain_fallbacks = 0  # consecutive messages that only went out with normal emojis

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
            response = await make_request(bot, transformed)
        except TelegramBadRequest as exc:
            ids = used_custom_ids(transformed)
            if not ids or "not modified" in str(exc).lower():
                raise
            return await self._recover(make_request, bot, method, style, ids, exc)
        if used_custom_ids(transformed):
            self._plain_fallbacks = 0
        return response

    async def _unknown_ids(self, bot: Bot, ids: set[str]) -> set[str]:
        try:
            stickers = await bot(GetCustomEmojiStickers(custom_emoji_ids=sorted(ids)[:200]))
        except Exception:  # cannot tell: assume they are fine
            logger.warning("getCustomEmojiStickers failed", exc_info=True)
            return set()
        known = {str(s.custom_emoji_id) for s in stickers or [] if getattr(s, "custom_emoji_id", None)}
        return ids - known

    async def _recover(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
        style: UiStyle,
        ids: set[str],
        exc: TelegramBadRequest,
    ) -> Response[TelegramType]:
        service = self.emoji_service
        reason = str(exc)
        # 1) emojis Telegram does not know
        unknown = await self._unknown_ids(bot, ids)
        if unknown:
            bad = service.emojis_for_ids(unknown)
            service.block(bad, reason)
            logger.warning("Premium emojis %s rejected by Telegram (%s); left out", bad, reason)
            theme = {k: v for k, v in style.theme.items() if str(v.get("icon") or "") not in unknown}
            retry = transform_method(bot, method, UiStyle((await service.current()).emojis, style.color_mode, theme))
            try:
                response = await make_request(bot, retry)
            except TelegramBadRequest as again:
                reason = str(again)
            else:
                self._plain_fallbacks = 0
                return response
        # 2) the most recently added emoji of this message
        current = await service.current()
        suspect = service.newest(service.emojis_for_ids(ids - unknown))
        if suspect is not None:
            mapping = {k: v for k, v in current.emojis.mapping.items() if k != suspect}
            retry = transform_method(bot, method, UiStyle(EmojiMap.build(mapping), style.color_mode, style.theme))
            if used_custom_ids(retry):
                try:
                    response = await make_request(bot, retry)
                except TelegramBadRequest:
                    pass
                else:
                    service.block([suspect], reason)
                    logger.warning("Premium emoji %s made Telegram refuse a message (%s); left out", suspect, reason)
                    self._plain_fallbacks = 0
                    return response
        # 3) this message with normal emojis
        plain = transform_method(bot, method, UiStyle(EMPTY, style.color_mode, _without_icons(style.theme)))
        response = await make_request(bot, plain)
        self._plain_fallbacks += 1
        logger.warning("A message was refused with premium emojis (%s); sent with normal emojis", reason)
        if self._plain_fallbacks >= PLAIN_FALLBACK_LIMIT:
            # Telegram refuses every custom emoji (e.g. the bot owner has no Premium): stop trying for a while.
            self._disabled_until = time.monotonic() + EMOJI_COOLDOWN
            self._plain_fallbacks = 0
            logger.warning("Premium emojis keep being refused; disabled for %ss", EMOJI_COOLDOWN)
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
