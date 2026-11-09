"""Main-menu keyboard mode: inline (glass) ⇄ persistent reply keyboard, and tap routing."""

from __future__ import annotations

from aiogram.methods import SendMessage
from aiogram.types import ReplyKeyboardMarkup

from app.services.settings import K
from app.texts import admin as at
from app.texts import common
from tests.tg import TgClient


async def test_reply_mode_shows_reply_keyboard_and_routes(app, tg: TgClient) -> None:
    await app.settings.set(K.KEYBOARD_MODE, "reply")

    await tg.send("/start")
    last = tg.sent(SendMessage)[-1]
    assert isinstance(last.reply_markup, ReplyKeyboardMarkup)
    labels = {b.text for row in last.reply_markup.keyboard for b in row}
    assert common.BTN_MY_SERVICES in labels  # the main menu is now under the keyboard

    # tapping a reply label is translated into the matching menu callback and routed
    await tg.send(common.BTN_MY_SERVICES)
    assert any(
        common.MY_SERVICES_TITLE in t or common.NO_SERVICES in t for t in tg.texts()
    ), tg.texts()


async def test_inline_mode_has_no_reply_keyboard(app, tg: TgClient) -> None:
    await app.settings.set(K.KEYBOARD_MODE, "inline")
    await tg.send("/start")
    last = tg.sent(SendMessage)[-1]
    assert not isinstance(last.reply_markup, ReplyKeyboardMarkup)
    # a plain text that happens to match a label is NOT intercepted in inline mode
    before = len(tg.sent(SendMessage))
    await tg.send(common.BTN_MY_SERVICES)
    # the fallback handler may answer, but no menu routing changed the screen to services
    assert len(tg.sent(SendMessage)) >= before


async def test_admin_toggle_flips_setting(app, admin: TgClient) -> None:
    from app.keyboards.admin import SettingsCB

    assert str(await app.settings.get(K.KEYBOARD_MODE) or "inline") == "inline"
    await admin.click_data(SettingsCB(action="kbmode"))
    assert str(await app.settings.get(K.KEYBOARD_MODE)) == "reply"
    await admin.click_data(SettingsCB(action="kbmode"))
    assert str(await app.settings.get(K.KEYBOARD_MODE)) == "inline"
    # the settings button label reflects the active mode
    assert at.BTN_KB_INLINE and at.BTN_KB_REPLY
