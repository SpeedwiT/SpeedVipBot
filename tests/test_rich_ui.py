"""Tests for Telegram Rich UI (`SendRichMessage` / `InputRichMessage`), converter and admin toggles."""

from __future__ import annotations

from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText, SendMessage, SendRichMessage
from aiogram.types import InputRichBlockTable

from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Category, Product, Service, User
from app.services.settings import K
from app.texts import admin as admin_t
from app.texts import common as common_t
from app.ui.rich import build_rich_message, grid_table, html_to_rich_html, kv_table, rich_message_to_html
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


def test_build_rich_message_emits_native_bordered_striped_tables():
    src = "\n\n".join([
        "<h2>📦 لیست پلن‌ها</h2>",
        grid_table(["📦 پلن", "⏳ حجم", "💰 قیمت"], [["VIP-1", "30 گیگ", "80,000 تومان"]]),
        kv_table([("💰 موجودی", "250,000 تومان")]),
    ])
    rich = build_rich_message(src)
    assert rich is not None
    assert rich.is_rtl is True
    assert rich.blocks is not None
    tables = [b for b in rich.blocks if isinstance(b, InputRichBlockTable)]
    assert len(tables) == 2
    for tbl in tables:
        assert tbl.is_bordered is True
        assert tbl.is_striped is True
        assert tbl.is_compact is False
        assert all(c.align == "center" and c.valign == "middle" for row in tbl.cells for c in row)
    # grid_table marks the header row with is_header=True
    assert all(c.is_header is True for c in tables[0].cells[0])
    assert all(not c.is_header for c in tables[0].cells[1])


def _last_rich_msg(tg, chat_id: int = USER_ID):
    reqs = [
        r for r in tg.session.requests
        if isinstance(r, (SendRichMessage, EditMessageText)) and r.chat_id == chat_id and r.rich_message is not None
    ]
    assert reqs, f"expected SendRichMessage or rich EditMessageText for chat_id={chat_id}"
    return reqs[-1].rich_message


async def test_rich_main_menu_account_and_services_e2e(tg, admin, session, app):
    # Rich UI is enabled by default
    assert bool(await app.settings.get(K.RICH_UI_ENABLED)) is True

    # Seed user
    await tg.send("/start")
    rich_sends = tg.sent(SendRichMessage, chat_id=USER_ID)
    assert rich_sends, "main menu should be sent as SendRichMessage when rich UI is enabled"
    rich_msg = rich_sends[-1].rich_message
    assert rich_msg.is_rtl is True
    assert any(isinstance(b, InputRichBlockTable) and b.is_bordered and b.is_striped for b in (rich_msg.blocks or []))
    html = rich_message_to_html(rich_msg)
    assert "<h2>" in html
    assert "<table>" in html
    assert "موجودی کیف پول" in html
    assert "سرویس‌های فعال" in html

    # Empty My Services still shows a bordered status table + classic quote
    await tg.click(common_t.BTN_MY_SERVICES)
    empty_svc = tg.screen()
    empty_rich = _last_rich_msg(tg)
    assert any(isinstance(b, InputRichBlockTable) and b.is_bordered and b.is_striped for b in (empty_rich.blocks or []))
    assert common_t.NO_SERVICES in empty_svc.text

    # Wallet, Support, Referral all render native bordered/striped tables
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_WALLET)
    assert any(isinstance(b, InputRichBlockTable) and b.is_bordered and b.is_striped for b in (_last_rich_msg(tg).blocks or []))
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_SUPPORT)
    assert any(isinstance(b, InputRichBlockTable) and b.is_bordered and b.is_striped for b in (_last_rich_msg(tg).blocks or []))
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_REFERRAL)
    assert any(isinstance(b, InputRichBlockTable) and b.is_bordered and b.is_striped for b in (_last_rich_msg(tg).blocks or []))

    # Seed services + VPN catalog, check Account (2 tables), populated Services (2 tables), and VPN categories/plans
    db_user = await session.get(User, USER_ID)
    assert db_user is not None
    db_user.balance = 250000
    cat = Category(kind=ProductKind.VPN.value, title="تانل VIP", icon="💎", is_active=True)
    session.add(cat)
    await session.flush()
    session.add(
        Product(
            kind=ProductKind.VPN.value,
            category_id=cat.id,
            title="30 گیگ ماهانه",
            price=120_000,
            data_gb=30,
            days=30,
            is_active=True,
        )
    )
    session.add_all(
        [
            Service(user_id=USER_ID, kind="vpn", title="VIP-1", status=ServiceStatus.ACTIVE.value),
            Service(user_id=USER_ID, kind="vpn", title="VIP-2", status=ServiceStatus.PENDING.value),
        ]
    )
    await session.commit()

    # Clicking account edits the rich message in-place via EditMessageText(rich_message=...) with 2 tables
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_ACCOUNT)
    edits = [r for r in tg.session.requests if isinstance(r, EditMessageText) and r.chat_id == USER_ID]
    assert edits and edits[-1].rich_message is not None
    acct_tables = [b for b in (edits[-1].rich_message.blocks or []) if isinstance(b, InputRichBlockTable)]
    assert len(acct_tables) == 2 and all(t.is_bordered and t.is_striped for t in acct_tables)
    acct_html = rich_message_to_html(edits[-1].rich_message)
    assert "<h2>👤 حساب کاربری</h2>" in acct_html
    assert "<h2>📊 خلاصه فعالیت حساب</h2>" in acct_html
    assert edits[-1].text is None

    # Navigate home, then services -> shows active/pending summary + service table in-place
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_MY_SERVICES)
    svc_screen = tg.screen()
    svc_html = rich_message_to_html(_last_rich_msg(tg))
    assert "<h2>🌍 سرویس‌های من</h2>" in svc_html
    assert "<table>" in svc_html
    assert "VIP-1" in svc_html and "VIP-1" in " ".join(svc_screen.labels())

    # VPN categories & 3-column plan table
    await tg.click(common_t.BTN_BACK)
    await tg.click(common_t.BTN_BUY_VPN)
    cat_tables = [b for b in (_last_rich_msg(tg).blocks or []) if isinstance(b, InputRichBlockTable)]
    assert cat_tables and all(t.is_bordered and t.is_striped for t in cat_tables)
    await tg.click("تانل VIP")
    plan_tables = [b for b in (_last_rich_msg(tg).blocks or []) if isinstance(b, InputRichBlockTable)]
    assert plan_tables and plan_tables[0].is_bordered and plan_tables[0].is_striped
    assert len(plan_tables[0].cells[0]) == 3 and all(c.is_header for c in plan_tables[0].cells[0])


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
