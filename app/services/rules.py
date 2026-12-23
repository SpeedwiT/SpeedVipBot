"""Bot Rules / Terms acceptance service (قوانین ربات)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.core.context import App
from app.services.settings import K
from app.ui.buttons import Kb, Style, button

COLORS: dict[str, tuple[str, Style]] = {
    "green": ("🟢 سبز", Style.GREEN),
    "blue": ("🔵 آبی", Style.BLUE),
    "red": ("🔴 قرمز", Style.RED),
}
COLOR_ORDER: tuple[str, ...] = ("green", "blue", "red")


async def is_enabled(app: App) -> bool:
    return bool(await app.settings.get(K.RULES_ENABLED))


async def is_forced(app: App) -> bool:
    return bool(await app.settings.get(K.RULES_FORCE))


async def rules_text(app: App) -> str:
    return str(await app.settings.get(K.RULES_TEXT) or "")


async def accepted_users(app: App) -> list[int]:
    raw = await app.settings.get(K.RULES_ACCEPTED_USERS)
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for x in raw:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out


async def has_accepted(app: App, user_id: int) -> bool:
    return int(user_id) in set(await accepted_users(app))


async def accept(app: App, user_id: int) -> None:
    cur = await accepted_users(app)
    uid = int(user_id)
    if uid not in cur:
        cur.append(uid)
        await app.settings.set(K.RULES_ACCEPTED_USERS, cur)


async def reset_all(app: App) -> None:
    await app.settings.set(K.RULES_ACCEPTED_USERS, [])


async def accept_button(app: App, callback: CallbackData | str) -> InlineKeyboardButton:
    label = str(await app.settings.get(K.RULES_BTN_TEXT) or "قوانین را مطالعه و تایید می‌کنم").strip()
    emoji = str(await app.settings.get(K.RULES_BTN_EMOJI) or "").strip()
    ceid = str(await app.settings.get(K.RULES_BTN_CUSTOM_EMOJI) or "").strip() or None
    color_key = str(await app.settings.get(K.RULES_BTN_COLOR) or "green")
    _, style = COLORS.get(color_key, ("", Style.GREEN))
    full_label = f"{label} {emoji}".strip() if (emoji and not ceid) else label
    return button(full_label, callback, style=style, icon_custom_emoji_id=ceid)


async def accept_markup(app: App, callback: CallbackData | str, *, extra_home: CallbackData | None = None) -> InlineKeyboardMarkup:
    kb = Kb().row(await accept_button(app, callback))
    if extra_home is not None:
        kb.row(button("🏠 ورود به منوی اصلی", extra_home, style=Style.BLUE))
    return kb.markup()
