"""Feature F: general settings, reminder days, color mode, premium emoji, button theme and QR card."""

from __future__ import annotations

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import MessageEntity

from app.handlers.admin.emoji import is_single_emoji
from app.handlers.admin.settings import reminder_days_text
from app.handlers.admin.theme import key_hash
from app.keyboards.admin import ColorModeCB, SettingsCB, ThemeCB
from app.keyboards.common import AdminCB
from app.services import theme
from app.services.settings import DEFAULT_WELCOME, DEFAULTS, K
from app.texts import admin as t
from app.texts import common
from tests.tg import TEXT_METHODS


def _menu_button(tg, label: str):
    sent = tg.sent(TEXT_METHODS)[-1]
    return [b for row in sent.reply_markup.inline_keyboard for b in row if label in b.text or b.text == label]


async def _settings(admin):
    await admin.send("/admin")
    await admin.click(t.BTN_SETTINGS)


# ---------------------------------------------------------------- general settings


async def test_settings_home_shows_values(admin, app):
    await app.settings.set(K.SUPPORT_USERNAME, "@HelpDesk")
    await _settings(admin)
    text = admin.screen().text
    assert "نام فروشگاه: <b>SpeedVipBot</b>" in text
    assert "@HelpDesk" in text
    assert "یادآوری انقضا: 3 و 1 روز مانده" in text
    assert t.BTN_MAINT_OFF in admin.screen().labels()


async def test_shop_name_fsm(admin, app, tg):
    await _settings(admin)
    await admin.click(t.BTN_SET_SHOP)
    await admin.send("x")
    assert "بین 2 تا 40" in admin.screen().text
    await admin.send("نام\nدو خطی")
    assert "بین 2 تا 40" in admin.screen().text
    await admin.send("اسپید <VIP>")
    assert "اسپید &lt;VIP&gt;" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.SHOP_NAME) == "اسپید <VIP>"
    assert "اسپید &lt;VIP&gt;" in admin.screen().text
    await tg.send("/start")
    assert "اسپید &lt;VIP&gt;" in tg.screen().text

    await admin.click(t.BTN_SET_SHOP)
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert "تنظیمات عمومی" in admin.screen().text


async def test_welcome_text_keeps_formatting_and_reset(admin, app, tg):
    await _settings(admin)
    await admin.click(t.BTN_SET_WELCOME)
    assert t.WELCOME_DEFAULT in admin.screen().text
    await admin.click(t.BTN_WELCOME_EDIT)
    await admin.send_photo()
    assert t.TEXT_ONLY in admin.screen().text
    await admin.send_message_object(text="سلام دوستان", entities=[MessageEntity(type="bold", offset=0, length=4)])
    assert "<b>سلام</b> دوستان" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    await app.settings.get(K.WELCOME_TEXT) == "<b>سلام</b> دوستان"
    assert await app.settings.get(K.WELCOME_TEXT) == "<b>سلام</b> دوستان"
    await tg.send("/start")
    assert "<b>سلام</b> دوستان" in tg.screen().text
    await admin.click(t.BTN_WELCOME_RESET)
    assert t.WELCOME_RESET_DONE in admin.alerts()
    app.settings.clear_cache()
    assert await app.settings.get(K.WELCOME_TEXT) == DEFAULT_WELCOME


async def test_support_group_fsm_validates_with_test_message(admin, app, mock_session):
    await _settings(admin)
    await admin.click(t.BTN_SET_GROUP)
    await admin.click(t.BTN_GROUP_SET)
    assert "مرحله 1 از 2" in admin.screen().text
    await admin.click(t.BTN_CONTINUE)
    assert "مرحله 2 از 2" in admin.screen().text
    await admin.send("12345")
    assert t.GROUP_INVALID in admin.screen().text
    mock_session.fail_with[SendMessage] = TelegramBadRequest(method=None, message="Bad Request: chat not found")
    await admin.send("-1001234567890")
    assert t.GROUP_SEND_FAILED in admin.screen().text
    assert await app.settings.get(K.SUPPORT_CHAT_ID) is None
    await admin.send("-1001234567890")
    assert any(int(r.chat_id) == -1001234567890 for r in admin.sent(SendMessage))
    assert "تأیید گروه پشتیبانی" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.SUPPORT_CHAT_ID) == -1001234567890
    assert t.BTN_GROUP_CLEAR in admin.screen().labels()
    await admin.click(t.BTN_GROUP_CLEAR)
    assert await app.settings.get(K.SUPPORT_CHAT_ID) is None


async def test_support_username_fsm(admin, app):
    await _settings(admin)
    await admin.click(t.BTN_SET_SUPPORT)
    await admin.click(t.BTN_SUPPORT_SET)
    await admin.send("@ab")
    assert t.SUPPORT_INVALID in admin.screen().text
    await admin.send("پشتیبانی")
    assert t.SUPPORT_INVALID in admin.screen().text
    await admin.send("SpeedSupport")
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.SUPPORT_USERNAME) == "@SpeedSupport"
    await admin.click(t.BTN_SUPPORT_CLEAR)
    assert await app.settings.get(K.SUPPORT_USERNAME) is None


async def test_maintenance_and_force_join_toggles(admin, app, tg):
    await _settings(admin)
    await admin.click(t.BTN_MAINT_OFF)
    assert await app.settings.get(K.MAINTENANCE) is True
    assert t.BTN_MAINT_ON in admin.screen().labels()
    await tg.send("/start")
    assert common.MAINTENANCE in tg.texts()[-1]
    await admin.click(t.BTN_MAINT_ON)
    assert await app.settings.get(K.MAINTENANCE) is False
    await admin.click(t.BTN_FJ_ON)
    assert await app.settings.get(K.FORCE_JOIN_ENABLED) is False


async def test_color_mode_changes_main_menu(admin, app, tg):
    await _settings(admin)
    await admin.click(t.BTN_SET_COLORS)
    assert f"{t.BTN_COLOR_NATIVE} ✅" in " ".join(admin.screen().labels())
    await admin.click(t.BTN_COLOR_EMOJI)
    assert await app.settings.get(K.BUTTON_COLOR_MODE) == "emoji"
    await tg.send("/start")
    wallet = _menu_button(tg, common.BTN_WALLET)[0]
    assert wallet.text.startswith("🔵") and wallet.style is None
    await admin.click(t.BTN_COLOR_BOTH)
    await tg.send("/start")
    wallet = _menu_button(tg, common.BTN_WALLET)[0]
    assert wallet.text.startswith("🔵") and wallet.style == "primary"
    await admin.click_data(ColorModeCB(mode="rainbow"))
    assert await app.settings.get(K.BUTTON_COLOR_MODE) == "both"
    # also reachable from the theme menu, with its own back target
    await admin.click_data(ColorModeCB(back="theme"))
    back = [b for b in admin.screen().buttons() if common.BTN_BACK in b.text][0]
    assert back.callback_data == AdminCB(section="theme").pack()


async def test_reminder_days_editor(admin, app):
    assert reminder_days_text([1, 3]) == "3 و 1 روز مانده"
    assert reminder_days_text([]) == t.REMINDERS_DISABLED
    await _settings(admin)
    await admin.click(t.BTN_SET_REMINDERS)
    assert "یادآوری انقضا: <b>3 و 1 روز مانده</b>" in admin.screen().text
    await admin.click(t.BTN_REMINDER_ADD)
    await admin.send("0")
    assert "بین 1 تا 60" in admin.screen().text
    await admin.send("3")
    assert "از قبل وجود دارد" in admin.screen().text
    await admin.send("7")
    assert "7 و 3 و 1 روز مانده" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.EXPIRY_REMINDER_DAYS) == [7, 3, 1]
    await admin.click(t.REMINDER_DELETE.format(days=3))
    assert await app.settings.get(K.EXPIRY_REMINDER_DAYS) == [7, 1]
    await admin.click_data(SettingsCB(action="rem_del", arg=99))
    assert common.NOT_FOUND in admin.alerts()


# ---------------------------------------------------------------- premium emoji


def test_single_emoji_validation():
    for good in ("🛒", "☎️", "👨‍💻", "🇮🇷", "👍🏽", "❤️"):
        assert is_single_emoji(good), good
    for bad in ("a", "🛒🛒", "خرید", "1", "🛒 x", "", "1️⃣"):
        assert not is_single_emoji(bad), bad


async def test_emoji_add_fsm_and_outgoing_tg_emoji(admin, app, tg, mock_session):
    await admin.send("/admin")
    await admin.click(t.BTN_EMOJI)
    assert t.EMOJI_EMPTY in admin.screen().text and "Fragment" in admin.screen().text
    await admin.click(t.BTN_EMOJI_ADD)
    await admin.send("abc")
    assert t.EMOJI_INVALID in admin.screen().text
    await admin.send("🛒")
    assert "مرحله 2 از 2" in admin.screen().text
    await admin.send("🛒")  # no premium entity
    assert t.EMOJI_NO_PREMIUM in admin.screen().text
    await admin.send_message_object(
        text="🛒", entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="123")]
    )
    assert 'emoji-id="123"' in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert "ایموجی پریمیوم ذخیره شد" in admin.screen().text
    rows = await app.emoji.list()
    assert [(r.emoji, r.custom_emoji_id) for r in rows] == [("🛒", "123")]

    await tg.send("/start")
    buy = [b for b in tg.sent(TEXT_METHODS)[-1].reply_markup.inline_keyboard[0] if b.icon_custom_emoji_id == "123"]
    assert buy  # main menu "خرید اشتراک 🛒" got the premium icon
    await tg.click(common.BTN_ACCOUNT)
    await admin.click(common.BTN_BACK)
    from tests.tg import msg_text
    listing = [r for r in mock_session.requests if "ایموجی‌های ثبت‌شده" in msg_text(r)][-1]
    assert '<tg-emoji emoji-id="123">🛒</tg-emoji>' in msg_text(listing)
    assert "<code>🛒</code>" in msg_text(listing)

    # delete with confirmation
    await admin.click("حذف")
    await admin.click(t.BTN_DELETE_CONFIRM)
    assert t.EMOJI_DELETED in admin.alerts()
    assert await app.emoji.list() == []


async def test_emoji_shortcut_with_premium_in_step_one(admin, app):
    await admin.send("/admin")
    await admin.click(t.BTN_EMOJI)
    await admin.click(t.BTN_EMOJI_ADD)
    await admin.send_message_object(
        text="💳", entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="555")]
    )
    assert "تأیید ایموجی پریمیوم" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert [(r.emoji, r.custom_emoji_id) for r in await app.emoji.list()] == [("💳", "555")]


# ---------------------------------------------------------------- button theme


async def test_theme_change_color_label_icon_and_reset(admin, app, tg):
    wallet_key = key_hash("کیف پول")
    await admin.send("/admin")
    await admin.click(t.BTN_THEME)
    assert "دکمه‌های قابل تنظیم" in admin.screen().text
    await admin.click(t.BTN_THEME_BUTTONS)
    assert any("منوی اصلی و عمومی" in label for label in admin.screen().labels())
    assert any("پنل مدیریت" in label for label in admin.screen().labels())
    await admin.click("منوی اصلی و عمومی")
    assert "صفحه 1 از" in admin.screen().text
    await admin.click_data(ThemeCB(action="btn", key=wallet_key))
    screen = admin.screen()
    assert "ویرایش دکمه" in screen.text and "کیف پول 💳" in screen.text
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[t.BTN_STYLE_GREEN] == "success" and styles[t.BTN_STYLE_RED] == "danger"
    assert styles[f"{t.BTN_STYLE_DEFAULT} ✅"] is None

    await admin.click(t.BTN_STYLE_RED)
    assert (await theme.get_theme(app))["کیف پول"]["style"] == "danger"
    assert f"{t.BTN_STYLE_RED} ✅" in admin.screen().labels()
    preview = admin.screen().buttons()[0]
    assert preview.style == "danger"

    await admin.click(t.BTN_LABEL_EDIT)
    await admin.send("x" * 40)
    assert "بین 1 تا 32" in admin.screen().text
    await admin.send("ولت من 💰")
    await admin.click(common.BTN_CONFIRM)
    assert (await theme.get_theme(app))["کیف پول"]["text"] == "ولت من 💰"
    assert admin.screen().buttons()[0].text == "ولت من 💰"  # live preview went through the theme

    await admin.click(t.BTN_ICON_SET)
    await admin.send("💰")
    assert t.EMOJI_NO_PREMIUM in admin.screen().text
    await admin.send_message_object(
        text="💰", entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="777")]
    )
    await admin.click(common.BTN_CONFIRM)
    assert (await theme.get_theme(app))["کیف پول"]["icon"] == "777"

    await tg.send("/start")
    button = [b for row in tg.sent(TEXT_METHODS)[-1].reply_markup.inline_keyboard for b in row if b.icon_custom_emoji_id == "777"]
    assert button and button[0].text == "ولت من" and button[0].style == "danger"

    await admin.click(t.BTN_ICON_REMOVE)
    assert "icon" not in (await theme.get_theme(app))["کیف پول"]
    await admin.click(t.BTN_BUTTON_RESET)
    assert "کیف پول" not in await theme.get_theme(app)
    await tg.send("/start")
    assert _menu_button(tg, common.BTN_WALLET)[0].style == "primary"


async def test_theme_reset_all_and_unknown_button(admin, app):
    await theme.set_override(app, common.BTN_WALLET, style="success")
    await theme.set_override(app, common.BTN_SUPPORT, text="کمک")
    await admin.send("/admin")
    await admin.click(t.BTN_THEME)
    await admin.click(t.BTN_THEME_RESET_ALL)
    assert "هر 2 دکمه" in admin.screen().text
    await admin.click(t.BTN_RESET_CONFIRM)
    assert await theme.get_theme(app) == {}
    await admin.click(t.BTN_THEME_RESET_ALL)
    assert t.THEME_NOTHING_CUSTOM in admin.alerts()
    await admin.click_data(ThemeCB(action="btn", key="ffffffffff"))
    assert t.THEME_UNKNOWN_BUTTON in admin.alerts()
    await admin.click_data(ThemeCB(action="style", key=key_hash("کیف پول"), style="purple"))
    assert await theme.get_theme(app) == {}


# ---------------------------------------------------------------- QR card


async def _qr(admin):
    await admin.send("/admin")
    await admin.click(t.BTN_THEME)
    await admin.click(t.BTN_THEME_QR)


async def test_qr_brand_and_subtitle_fsms(admin, app, monkeypatch):
    captured: dict = {}

    def fake_render(data, *, title, subtitle, lines, background):
        captured.update(data=data, title=title, subtitle=subtitle, lines=lines)
        return b"\x89PNG-fake"

    monkeypatch.setattr("app.services.qr.render_qr_card", fake_render)
    await _qr(admin)
    assert "SpeedVipBot</b> (نام فروشگاه)" in admin.screen().text

    await admin.click(t.BTN_QR_BRAND)
    assert t.BTN_QR_USE_SHOP_NAME in admin.screen().labels()
    await admin.send("x" * 41)
    assert "بین 1 تا 40" in admin.screen().text
    await admin.send("Speed VIP ⚡")
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.QR_BRAND_NAME) == "Speed VIP ⚡"

    await admin.click(t.BTN_QR_SUBTITLE)
    await admin.send("y" * 61)
    assert "بین 1 تا 60" in admin.screen().text
    await admin.send("با یک اسکن وصل شوید")
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.QR_SUBTITLE) == "با یک اسکن وصل شوید"

    await admin.click(t.BTN_QR_PREVIEW)
    assert captured["title"] == "Speed VIP ⚡" and captured["subtitle"] == "با یک اسکن وصل شوید"
    assert captured["data"] == "https://example.com/sub/demo" and len(captured["lines"]) == 3
    assert admin.screen().kind == "photo"
    await admin.click(t.BTN_QR_BACK)
    assert "کارت QR اشتراک‌ها" in admin.screen().text

    # clear buttons
    await admin.click(t.BTN_QR_BRAND)
    await admin.click(t.BTN_QR_USE_SHOP_NAME)
    assert await app.settings.get(K.QR_BRAND_NAME) is None
    await admin.click(t.BTN_QR_SUBTITLE)
    await admin.click(t.BTN_QR_SUBTITLE_CLEAR)
    assert await app.settings.get(K.QR_SUBTITLE) == ""
    assert t.QR_SUBTITLE_NONE in admin.screen().text
    await admin.click(t.BTN_QR_SUBTITLE)
    await admin.click(t.BTN_QR_SUBTITLE_DEFAULT)
    app.settings.clear_cache()
    assert await app.settings.get(K.QR_SUBTITLE) == DEFAULTS[K.QR_SUBTITLE]
    await admin.click(t.BTN_QR_PREVIEW)
    assert captured["title"] == "SpeedVipBot" and captured["subtitle"] == DEFAULTS[K.QR_SUBTITLE]


async def test_qr_background_upload_toggle_and_real_preview(admin, app, mock_session):
    await _qr(admin)
    await admin.click(t.BTN_QR_UPLOAD)
    await admin.send("not a photo")
    assert t.QR_BG_INVALID in admin.screen().text
    await admin.send_photo("bg-photo-id")
    assert admin.screen().kind == "photo"
    await admin.click(common.BTN_CONFIRM)
    assert await app.settings.get(K.QR_BACKGROUND_FILE_ID) == "bg-photo-id"
    assert t.QR_BG_CUSTOM in admin.screen().text

    await admin.click(t.BTN_QR_PREVIEW)  # real renderer (unreadable background falls back to the default design)
    photo = admin.sent(SendPhoto, chat_id=1000)[-1]
    assert photo.caption.startswith("👁")
    await admin.click(t.BTN_QR_BACK)
    await admin.click(t.BTN_QR_REMOVE_BG)
    assert await app.settings.get(K.QR_BACKGROUND_FILE_ID) is None

    await admin.click(t.BTN_QR_ON)
    assert await app.settings.get(K.QR_CARD_ENABLED) is False
    assert t.BTN_QR_OFF in admin.screen().labels()

    # double submit of a confirmation is refused
    await admin.click(t.BTN_QR_BRAND)
    await admin.send("Brand")
    await admin.click(common.BTN_CONFIRM)
    await admin.click_data(ThemeCB(action="qr_brand_ok"))
    assert t.FORM_EXPIRED in admin.alerts()
