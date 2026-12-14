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
from aiogram.methods import EditMessageText, GetCustomEmojiStickers, SendMessage, SendRichMessage, TelegramMethod
from aiogram.methods.base import Response, TelegramType
from aiogram.types import ForceReply, ReplyKeyboardMarkup, ReplyKeyboardRemove

from app.services.emoji import EmojiService
from app.ui.emoji import EMPTY, EmojiMap, UiStyle, apply_to_html, apply_to_markup
from app.ui.rich import build_rich_message, html_to_rich_html, used_custom_ids_in_rich

logger = logging.getLogger(__name__)

EMOJI_COOLDOWN = 600  # seconds premium emojis stay off when Telegram refuses all of them
PLAIN_FALLBACK_LIMIT = 5  # messages in a row refused with any premium emoji before that happens


def _resolve_parse_mode(bot: Bot, value: Any) -> str | None:
    if isinstance(value, Default):
        return bot.default[value.name] if bot.default else None
    return value


_SEND_RICH_SHARED_FIELDS = (
    "chat_id",
    "business_connection_id",
    "message_thread_id",
    "direct_messages_topic_id",
    "disable_notification",
    "protect_content",
    "allow_paid_broadcast",
    "message_effect_id",
    "suggested_post_parameters",
    "reply_parameters",
    "ephemeral_message_parameters",
)


def _is_rich_method(method: TelegramMethod[Any]) -> bool:
    return isinstance(method, SendRichMessage) or getattr(method, "rich_message", None) is not None


def _to_send_rich(method: SendMessage, rich_html: str, markup: Any) -> SendRichMessage:
    kwargs: dict[str, Any] = {}
    for field in _SEND_RICH_SHARED_FIELDS:
        if hasattr(method, field):
            val = getattr(method, field)
            if val is not None:
                kwargs[field] = val
    kwargs["rich_message"] = build_rich_message(rich_html, is_rtl=True)
    if markup is not None:
        kwargs["reply_markup"] = markup
    return SendRichMessage(**kwargs)


def transform_method(bot: Bot, method: TelegramMethod[Any], style: UiStyle) -> TelegramMethod[Any]:
    """Return a copy of `method` with premium emojis, button theme, color markers and Rich UI applied."""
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
            new_markup = apply_to_markup(
                markup,
                emojis,
                style.color_mode,
                style.theme,
                colored_buttons=style.colored_buttons,
                color_scheme=style.color_scheme,
            )
            if new_markup is not markup:
                update["reply_markup"] = new_markup

    if style.rich_ui and html_mode and not getattr(method, "entities", None):
        markup_for_rich = update.get("reply_markup", getattr(method, "reply_markup", None))
        is_ephemeral = getattr(method, "ephemeral_message_parameters", None) is not None
        if (
            isinstance(method, SendMessage)
            and isinstance(method.text, str)
            and not is_ephemeral
            and not isinstance(markup_for_rich, (ReplyKeyboardMarkup, ReplyKeyboardRemove, ForceReply))
        ):
            source_html = update.get("text", method.text)
            rich_html = html_to_rich_html(source_html)
            if rich_html is not None:
                return _to_send_rich(method, rich_html, markup_for_rich)
        elif (
            isinstance(method, EditMessageText)
            and getattr(method, "rich_message", None) is None
            and isinstance(method.text, str)
        ):
            source_html = update.get("text", method.text)
            rich_html = html_to_rich_html(source_html)
            if rich_html is not None:
                update.pop("text", None)
                update["rich_message"] = build_rich_message(rich_html, is_rtl=True)
                update["text"] = None
                update["parse_mode"] = None

    return method.model_copy(update=update) if update else method


def _without_icons(theme: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {k: {kk: vv for kk, vv in v.items() if kk != "icon"} for k, v in theme.items()}


_EMOJI_ID_RE = re.compile(r'emoji-id="([^"]+)"')


def used_custom_ids(method: TelegramMethod[Any]) -> set[str]:
    """Custom emoji ids a (transformed) method sends: <tg-emoji> tags, rich HTML and button icons."""
    ids: set[str] = set()
    for name in ("text", "caption"):
        value = getattr(method, name, None)
        if isinstance(value, str):
            ids.update(_EMOJI_ID_RE.findall(value))
    ids.update(used_custom_ids_in_rich(getattr(method, "rich_message", None)))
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
            style = UiStyle(EMPTY, style.color_mode, _without_icons(style.theme), rich_ui=style.rich_ui, colored_buttons=style.colored_buttons, color_scheme=style.color_scheme)
        transformed = transform_method(bot, method, style)
        if transformed is method:
            return await make_request(bot, method)
        try:
            response = await make_request(bot, transformed)
        except TelegramBadRequest as exc:
            if "not modified" in str(exc).lower():
                raise
            ids = used_custom_ids(transformed)
            converted_to_rich = _is_rich_method(transformed) and not _is_rich_method(method)
            if ids:
                try:
                    return await self._recover(make_request, bot, method, style, ids, exc)
                except TelegramBadRequest:
                    if not converted_to_rich:
                        raise
            elif not converted_to_rich:
                raise
            # Rich payload rejected by Telegram: retry with classic SendMessage / EditMessageText.
            classic_style = UiStyle(style.emojis, style.color_mode, style.theme, rich_ui=False, colored_buttons=style.colored_buttons, color_scheme=style.color_scheme)
            classic = transform_method(bot, method, classic_style)
            try:
                return await make_request(bot, classic)
            except TelegramBadRequest as classic_exc:
                classic_ids = used_custom_ids(classic)
                if not classic_ids or "not modified" in str(classic_exc).lower():
                    raise
                return await self._recover(make_request, bot, method, classic_style, classic_ids, classic_exc)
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
            retry = transform_method(
                bot, method, UiStyle((await service.current()).emojis, style.color_mode, theme, rich_ui=style.rich_ui, colored_buttons=style.colored_buttons, color_scheme=style.color_scheme)
            )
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
            retry = transform_method(
                bot, method, UiStyle(EmojiMap.build(mapping), style.color_mode, style.theme, rich_ui=style.rich_ui, colored_buttons=style.colored_buttons, color_scheme=style.color_scheme)
            )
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
        plain = transform_method(
            bot, method, UiStyle(EMPTY, style.color_mode, _without_icons(style.theme), rich_ui=style.rich_ui, colored_buttons=style.colored_buttons, color_scheme=style.color_scheme)
        )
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
