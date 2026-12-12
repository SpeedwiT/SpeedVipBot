"""Tests for Telegram Rich UI (`SendRichMessage` / `InputRichMessage`), converter and admin toggles."""

from __future__ import annotations

from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText, SendMessage, SendRichMessage

from app.db.enums import ServiceStatus
from app.db.models import Service, User
from app.services.settings import K
from app.texts import admin as admin_t
from app.texts import common as common_t
from app.ui.rich import html_to_rich_html
from tests.conftest import ADMIN_ID, USER_ID


def test_converter_transforms_headings_tables_callouts_dividers():
    src = (
        "⚙️ <b>تنظیمات عمومی</b>\n\n"
        "🏷 نام فروشگاه: <b>Speed</b>\n"
        "🛠 حالت تعمیرات: ❌ غیرفعال\n"
        "━━━━━━━━━━━━\n"
        "• گزینه اول\n"
        "• گزینه دوم\n\n"
        "برای تغییر روی دکمه بزنید 👇"
    )
    out = html_to_rich_html(src)
    assert out is not None
    assert "<h2>⚙️ تنظیمات عمومی</h2>" in out
    assert "<table><tr><td>🏷 نام فروشگاه</td><td><b>Speed</b></td></tr><tr><td>🛠 حالت تعمیرات</td><td>❌ غیرفعال</td></tr></table>" in out
    assert "<hr/>" in out
    assert "<ul><li>گزینه اول</li><li>گزینه دوم</li></ul>" in out
    assert "<blockquote>برای تغییر روی دکمه بزنید 👇</blockquote>" in out


def test_converter_preserves_urls_pre_code_and_plain_alerts():
    # Plain single-line status stays classic bubble
    assert html_to_rich_html("❗️ مبلغ واردشده نامعتبر است.") is None
    assert html_to_rich_html("✅ ذخیره شد.") is None

    # Preformatted config block and URLs must never be split into a table
    cfg = (
        "🔐 <b>سرویس آماده شد</b>\n\n"
        "🔗 آدرس ساب: <code>https://panel.example.com:8443/sub/abc123</code>\n"
        "⏳ انقضا: 14:30:00\n\n"
        "<pre><code>vless://uuid@example.com:443?type=ws#Speed</code></pre>"
    )
    out = html_to_rich_html(cfg)
    assert out is not None
    assert "<h2>🔐 سرویس آماده شد</h2>" in out
    assert "<code>https://panel.example.com:8443/sub/abc123</code>" in out
    assert "14:30:00" in out
    assert "<pre><code>vless://uuid@example.com:443?type=ws#Speed</code></pre>" in out


def test_converter_handles_label_with_colon_inside_bold():
    src = (
        "👤 <b>پروفایل</b>\n\n"
        "<b>شناسه:</b> 12345\n"
        "<b>موجودی:</b> ۵۰,۰۰۰ تومان"
    )
    out = html_to_rich_html(src)
    assert out is not None
    assert "<table><tr><td><b>شناسه</b></td><td>12345</td></tr><tr><td><b>موجودی</b></td><td>۵۰,۰۰۰ تومان</td></tr></table>" in out


async def test_rich_main_menu_account_and_services_e2e(tg, admin, session, app):
    # Rich UI is enabled by default
    assert bool(await app.settings.get(K.RICH_UI_ENABLED)) is True

    # Seed user and two services (1 active, 1 pending)
    await tg.send("/start")
    rich_sends = tg.sent(SendRichMessage, chat_id=USER_ID)
    assert rich_sends, "main menu should be sent as SendRichMessage when rich UI is enabled"
    html = rich_sends[-1].rich_message.html or ""
    assert rich_sends[-1].rich_message.is_rtl is True
    assert "<h2>" in html
    assert "<table>" in html
    assert "موجودی کیف پول" in html
    assert "سرویس‌های فعال" in html

    db_user = await session.get(User, USER_ID)
    assert db_user is not None
    db_user.balance = 250000
    session.add_all(
        [
            Service(user_id=USER_ID, kind="vpn", title="VIP-1", status=ServiceStatus.ACTIVE.value),
            Service(user_id=USER_ID, kind="vpn", title="VIP-2", status=ServiceStatus.PENDING.value),
        ]
    )
    await session.commit()

    # Clicking account edits the rich message in-place via EditMessageText(rich_message=...)
    await tg.click(common_t.BTN_ACCOUNT)
    edits = [r for r in tg.session.requests if isinstance(r, EditMessageText) and r.chat_id == USER_ID]
    assert edits and edits[-1].rich_message is not None
    assert "<h2>👤 حساب کاربری</h2>" in (edits[-1].rich_message.html or "")
    assert "<table>" in (edits[-1].rich_message.html or "")
    assert edits[-1].text is None

    # Navigate home, then services -> shows active/pending summary table in-place
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_MY_SERVICES)
    svc_screen = tg.screen()
    assert "<h2>🌍 سرویس‌های من</h2>" in (svc_screen.rich_html or "")
    assert "<table>" in (svc_screen.rich_html or "")
    assert "VIP-1" in " ".join(svc_screen.labels())


async def test_rich_ui_fallback_on_telegram_bad_request(tg, mock_session):
    mock_session.fail_with[SendRichMessage] = TelegramBadRequest(
        method=None, message="Bad Request: RICH_MESSAGE_INVALID"
    )
    await tg.send("/start")
    # Retried automatically as classic SendMessage without crashing
    plain_sends = tg.sent(SendMessage, chat_id=USER_ID)
    assert plain_sends
    assert "موجودی کیف پول" in plain_sends[-1].text


async def test_admin_toggles_rich_ui_from_theme_and_settings(admin, tg, app):
    await admin.send("/admin")
    # Toggle from Theme section
    await admin.click(admin_t.BTN_THEME)
    assert "روشن" in " ".join(admin.screen().labels())
    await admin.click(admin_t.BTN_RICH_UI_ON)
    assert bool(await app.settings.get(K.RICH_UI_ENABLED)) is False
    assert admin_t.BTN_RICH_UI_OFF in admin.screen().labels()

    # With Rich UI OFF, /start sends classic SendMessage (without table tags)
    await tg.send("/start")
    last_plain = tg.sent(SendMessage, chat_id=USER_ID)[-1]
    assert "<table>" not in last_plain.text
    assert "<h2>" not in last_plain.text

    # Re-enable from Settings section
    await admin.click(common_t.BTN_BACK)
    await admin.click(admin_t.BTN_SETTINGS)
    assert admin_t.BTN_RICH_UI_OFF in admin.screen().labels()
    await admin.click(admin_t.BTN_RICH_UI_OFF)
    assert bool(await app.settings.get(K.RICH_UI_ENABLED)) is True
    assert admin_t.BTN_RICH_UI_ON in admin.screen().labels()
    assert "<table>" in (admin.screen().rich_html or "")
