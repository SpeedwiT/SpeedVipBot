"""Shared "glass" inline-button builder used by both the channel-post composer and the
broadcast composer.

A button is either a deep link into a bot section (``t.me/<bot>?start=go-<target>`` — tapping it
opens the bot straight on that section) or a custom URL, rendered in one of three Telegram button
colours (blue / green / red). The message body itself carries any premium emoji; button *labels*
are plain text (Telegram does not render custom emoji inside inline buttons).

Each button is a plain dict so it serialises straight into FSM state and JSON columns:
    {"label": str, "color": "blue"|"green"|"red", "target": <deeplink key>}
    {"label": str, "color": ..., "url": "https://…"}
"""

from __future__ import annotations

import contextlib
from typing import Any

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from app.core.context import App
from app.services import deeplink
from app.services.settings import K
from app.ui.buttons import Kb, blue, green, red

# colour key -> (swatch shown in the builder list, button helper that renders that colour)
COLORS: dict[str, tuple[str, Any]] = {
    "blue": ("🔵", blue),
    "green": ("🟢", green),
    "red": ("🔴", red),
}
DEFAULT_COLOR = "blue"
MAX_BUTTONS = 8


def color_of(button: dict) -> str:
    color = str(button.get("color") or DEFAULT_COLOR)
    return color if color in COLORS else DEFAULT_COLOR


async def bot_username(app: App, bot: Bot) -> str:
    name = str(await app.settings.get(K.BOT_USERNAME) or "").lstrip("@")
    if not name:
        with contextlib.suppress(Exception):
            name = (await bot.me()).username or ""
    return name


def button_url(username: str, button: dict) -> str | None:
    """The URL a glass button carries: a custom URL, a deep link into a bot section, or None (display-only)."""
    if button.get("url"):
        return str(button["url"])
    if button.get("target"):
        return f"https://t.me/{username}?start={deeplink.payload_for(button['target'])}"
    return None


def target_label(button: dict) -> str:
    """Human label for a button's destination (for the builder list)."""
    if button.get("url"):
        return str(button["url"])
    if button.get("target"):
        return deeplink.TARGETS.get(button.get("target", ""), button.get("target") or "")
    return "بدون مقصد (نمایشی)"


def build_markup(username: str, buttons: list[dict]) -> InlineKeyboardMarkup | None:
    """Render the inline keyboard for a finished post/broadcast. None when there are no buttons."""
    if not buttons:
        return None
    kb = Kb()
    for b in buttons:
        helper = COLORS[color_of(b)][1]
        icon = b.get("icon") or None
        url = button_url(username, b)
        if url is not None:
            kb.row(helper(b["label"], url=url, icon_custom_emoji_id=icon))
        else:
            kb.row(helper(b["label"], "gb:noop", icon_custom_emoji_id=icon))
    return kb.markup()


async def markup_for(app: App, bot: Bot, buttons: list[dict]) -> InlineKeyboardMarkup | None:
    """Convenience: resolve the bot username and build the markup."""
    if not buttons:
        return None
    return build_markup(await bot_username(app, bot), buttons)
