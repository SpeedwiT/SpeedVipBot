"""Main-menu keyboard mode: inline (glass) buttons, or a persistent reply keyboard under the input.

When the admin turns on reply mode, the main menu's entry points are shown as a Telegram reply
keyboard that stays beneath the message box. Tapping one sends its label as a plain message; this
router matches that label back to the matching menu callback and re-dispatches it, so the whole
existing inline flow runs unchanged. Deep, in-flow screens keep their inline keyboards (reply buttons
can't carry the dynamic data those need).
"""

from __future__ import annotations

import contextlib

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.filters import IsPrivate
from app.services.settings import K

router = Router(name="user.keyboard_mode")
router.message.filter(IsPrivate())


async def is_reply_mode(app: App) -> bool:
    return str(await app.settings.get(K.KEYBOARD_MODE) or "inline") == "reply"


# Reply-keyboard buttons carry the SAME native style (green/blue/red) as the glass/inline menu, so they
# are coloured the same way automatically — no emoji markers.
def _strip_square(text: str) -> str:
    # Backward-compat: older persistent keyboards (cached on the client) may still carry a color square.
    return text.lstrip("🟢🔵🔴").strip()


def entries_from_markup(markup: InlineKeyboardMarkup) -> list[list[tuple[str, str, str, str]]]:
    """Rows of (label, kind, value, style) taken from a main-menu inline markup. kind is 'cb' or 'url'.

    Reusing the real markup keeps the reply keyboard and the router perfectly in sync with whatever
    the main menu currently shows (featured categories, enabled sections, the admin button, …) — and
    carries each button's color so the reply keyboard matches the glass one."""
    rows: list[list[tuple[str, str, str, str]]] = []
    for row in markup.inline_keyboard:
        erow: list[tuple[str, str, str, str]] = []
        for b in row:
            style = str(getattr(b, "style", "") or "")
            if b.callback_data:
                erow.append((b.text, "cb", b.callback_data, style))
            elif b.url:
                erow.append((b.text, "url", b.url, style))
        if erow:
            rows.append(erow)
    return rows


def reply_markup(rows: list[list[tuple[str, str, str, str]]], *, persistent: bool = False) -> ReplyKeyboardMarkup:
    keyboard = [
        [KeyboardButton(text=_strip_square(label), style=(style or None)) for (label, _kind, _value, style) in row]
        for row in rows
    ]
    # persistent=False lets the user collapse the keyboard (Telegram's keyboard toggle) and type freely;
    # /menu brings it back. persistent=True keeps it always open.
    return ReplyKeyboardMarkup(
        keyboard=keyboard or [[KeyboardButton(text="/menu")]],
        resize_keyboard=True,
        is_persistent=persistent,
        input_field_placeholder="یک گزینه را انتخاب کن…",
    )


async def is_persistent_kb(app: App) -> bool:
    return bool(await app.settings.get(K.KEYBOARD_PERSISTENT))


def _lookup(rows: list[list[tuple[str, str, str, str]]], text: str) -> tuple[str, str] | None:
    # Match on the button's letters-only identity: the text Telegram sends back on a tap has been
    # through the color/premium-emoji pipeline (color square added, mapped emojis turned into custom
    # icons and stripped), so comparing the raw label fails — but the letters are unchanged.
    from app.ui.emoji import normalize_label

    key = normalize_label(text or "")
    if not key:
        return None
    for row in rows:
        for (label, kind, value, _style) in row:
            if normalize_label(label) == key:
                return kind, value
    return None


async def show_home_reply(event: Message | CallbackQuery, app: App, text: str,
                          rows: list[list[tuple[str, str, str]]]) -> Message:
    """Send the home text with the persistent reply keyboard (it can't be attached via an edit)."""
    from app.ui import screen

    markup = reply_markup(rows, persistent=await is_persistent_kb(app))
    if isinstance(event, CallbackQuery):
        with contextlib.suppress(Exception):
            await event.answer()
        msg = event.message
        chat_id = msg.chat.id
        with contextlib.suppress(Exception):
            await msg.delete()
        bot = event.bot
    else:
        chat_id = event.chat.id
        bot = event.bot
        prev = await screen._previous(app, chat_id)
        if prev:
            with contextlib.suppress(Exception):
                await bot.delete_message(chat_id, prev)
    new = await bot.send_message(chat_id, text, reply_markup=markup)
    await screen._remember(app, chat_id, new.message_id)
    return new


async def clear_reply_keyboard(message: Message, text: str) -> None:
    """Drop the persistent reply keyboard (used when switching back to inline mode)."""
    with contextlib.suppress(Exception):
        await message.answer(text, reply_markup=ReplyKeyboardRemove())


@router.message(StateFilter(None), F.text)
async def reply_menu_router(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User, is_admin: bool
) -> object:
    """Translate a reply-keyboard tap into its main-menu callback. Only acts in reply mode and only
    on an exact main-menu label; anything else is passed through to the normal handlers."""
    from aiogram.dispatcher.event.bases import UNHANDLED

    if not await is_reply_mode(app):
        return UNHANDLED
    from app.handlers.user.start import main_menu_markup

    rows = entries_from_markup(await main_menu_markup(app, session, is_admin))
    hit = _lookup(rows, message.text or "")
    if hit is None:
        return UNHANDLED
    kind, value = hit
    if kind == "url":
        await message.answer(value)
        return True
    # Commit the current transaction first: the re-dispatched callback opens its own session and
    # upserts the same user row, so holding this one open would deadlock on that row lock.
    with contextlib.suppress(Exception):
        await session.commit()
    # re-dispatch the user's tap as the matching menu callback
    query = CallbackQuery(
        id=f"rk{message.message_id}",
        from_user=message.from_user,
        chat_instance=str(message.chat.id),
        data=value,
        message=message,
    )
    await app.dp.feed_update(message.bot, Update(update_id=message.message_id, callback_query=query))
    return True
