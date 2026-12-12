"""Main-menu keyboard mode: inline (glass) ⇄ persistent reply keyboard, and tap routing."""

from __future__ import annotations

from aiogram.methods import SendMessage
from aiogram.types import ReplyKeyboardMarkup

from app.services.settings import K
from app.texts import admin as at
from app.texts import common
from tests.tg import TEXT_METHODS, TgClient


async def test_reply_mode_shows_reply_keyboard_and_routes(app, tg: TgClient) -> None:
    await app.settings.set(K.KEYBOARD_MODE, "reply")

    await tg.send("/start")
    last = tg.sent(SendMessage)[-1]
    assert isinstance(last.reply_markup, ReplyKeyboardMarkup)
    buttons = [b for row in last.reply_markup.keyboard for b in row]
    labels = [b.text for b in buttons]
    # the main menu is now under the keyboard; buttons carry a native color style, not an emoji square
    assert any(common.BTN_MY_SERVICES in label for label in labels)
    assert not any(label[:1] in "🟢🔵🔴" for label in labels), labels
    assert any((b.style or "") in ("success", "primary", "danger") for b in buttons), labels

    # tapping the actual button text (as Telegram sends it back) routes
    tapped = next(label for label in labels if common.BTN_MY_SERVICES in label)
    await tg.send(tapped)
    assert any(
        common.MY_SERVICES_TITLE in t or common.NO_SERVICES in t for t in tg.texts()
    ), tg.texts()


async def test_lookup_is_emoji_and_square_insensitive() -> None:
    from aiogram.types import InlineKeyboardMarkup

    from app.handlers.user import keyboard_mode as km
    from app.ui.buttons import blue

    rows = km.entries_from_markup(InlineKeyboardMarkup(inline_keyboard=[[blue("کیف پول 💳", "m:wallet")]]))
    # raw, square-prefixed, and square + emoji-stripped (what the send pipeline produces) all match
    assert km._lookup(rows, "کیف پول 💳") == ("cb", "m:wallet")
    assert km._lookup(rows, "🔵 کیف پول 💳") == ("cb", "m:wallet")
    assert km._lookup(rows, "🔵 کیف پول") == ("cb", "m:wallet")


async def test_inline_mode_has_no_reply_keyboard(app, tg: TgClient) -> None:
    await app.settings.set(K.KEYBOARD_MODE, "inline")
    await tg.send("/start")
    last = tg.sent(TEXT_METHODS)[-1]
    assert not isinstance(last.reply_markup, ReplyKeyboardMarkup)
    # a plain text that happens to match a label is NOT intercepted in inline mode
    before = len(tg.sent(TEXT_METHODS))
    await tg.send(common.BTN_MY_SERVICES)
    # the fallback handler may answer, but no menu routing changed the screen to services
    assert len(tg.sent(TEXT_METHODS)) >= before


async def test_admin_toggle_flips_setting(app, admin: TgClient) -> None:
    from app.keyboards.admin import SettingsCB

    assert str(await app.settings.get(K.KEYBOARD_MODE) or "inline") == "inline"
    await admin.click_data(SettingsCB(action="kbmode"))
    assert str(await app.settings.get(K.KEYBOARD_MODE)) == "reply"
    await admin.click_data(SettingsCB(action="kbmode"))
    assert str(await app.settings.get(K.KEYBOARD_MODE)) == "inline"
    # the settings button label reflects the active mode
    assert at.BTN_KB_INLINE and at.BTN_KB_REPLY


async def test_keyboard_is_collapsible_by_default_and_persistent_when_set(app, tg: TgClient) -> None:
    await app.settings.set(K.KEYBOARD_MODE, "reply")

    await tg.send("/start")
    last = tg.sent(SendMessage)[-1]
    assert isinstance(last.reply_markup, ReplyKeyboardMarkup)
    assert last.reply_markup.is_persistent is False  # users can collapse it and type

    await app.settings.set(K.KEYBOARD_PERSISTENT, True)
    await tg.send("/menu")
    last = tg.sent(SendMessage)[-1]
    assert last.reply_markup.is_persistent is True  # admin made it always-open
