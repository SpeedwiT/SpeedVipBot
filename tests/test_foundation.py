"""Foundation tests: main menu, VipBot transforms, wallet/purchase services, guards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from aiogram.methods import EditMessageText, SendMessage

from tests.tg import TEXT_METHODS
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, ProductKind
from app.db.models import DiscountCode, ForceJoinChannel, Invoice, User, WalletTransaction
from app.keyboards.common import MenuCB
from app.services import purchase, wallet
from app.services.settings import K
from app.texts import common
from app.ui.buttons import MAX_LABEL, Kb, green
from app.ui.emoji import EmojiMap, apply_to_html, apply_to_markup
from app.utils.codes import new_txn_code, normalize_txn, valid_username
from app.utils.jalali import jdatetime_str, remaining_days
from app.utils.text import parse_int
from tests.factories import make_category, make_user

# ---------------------------------------------------------------- main menu / navigation


async def test_start_shows_main_menu_without_removed_buttons(tg):
    await tg.send("/start")
    screen = tg.screen()
    labels = screen.labels()
    for expected in (common.BTN_BUY_VPN, common.BTN_TEST, common.BTN_WALLET, common.BTN_SUPPORT, common.BTN_MY_SERVICES):
        assert expected in labels
    joined = " ".join(labels)
    for removed in ("زبان", "گردونه", "نماینده ربات"):
        assert removed not in joined
    assert common.BTN_ADMIN not in labels  # regular user
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[common.BTN_BUY_VPN] == "success"
    assert styles[common.BTN_MY_SERVICES] == "danger"
    assert styles[common.BTN_WALLET] == "primary"


async def test_admin_sees_admin_button(admin):
    await admin.send("/start")
    assert common.BTN_ADMIN in admin.screen().labels()


async def test_inline_navigation_edits_in_place(tg):
    await tg.send("/start")
    menu = tg.screen()
    requests = await tg.click(common.BTN_ACCOUNT)
    assert any(isinstance(r, EditMessageText) and r.message_id == menu.message_id for r in requests)
    assert not any(isinstance(r, SendMessage) for r in requests)
    assert "حساب کاربری" in tg.screen().text
    await tg.click(common.BTN_BACK)
    assert tg.screen().message_id == menu.message_id
    assert len(tg.texts()) == 1  # still a single message in the chat


async def test_start_replaces_previous_menu(tg):
    await tg.send("/start")
    first = tg.screen()
    await tg.send("/start")
    assert first.deleted
    assert len(tg.texts()) == 1


async def test_my_services_empty(tg):
    await tg.send("/start")
    await tg.click(common.BTN_MY_SERVICES)
    assert "هیچ سرویسی" in tg.screen().text


async def test_unknown_callback_returns_to_menu(tg):
    await tg.send("/start")
    await tg.click_data("does-not-exist:1")
    assert common.BTN_WALLET in tg.screen().labels()


async def test_featured_category_on_main_menu(tg, session):
    await make_category(session, title="گیمینگ", icon="🎮", is_featured=True)
    await tg.send("/start")
    assert any("گیمینگ" in label for label in tg.screen().labels())


async def test_referral_attached_on_first_start(tg, session):
    await make_user(session, 4242, full_name="Inviter")
    await tg.send("/start ref_4242")
    user = await session.get(User, tg.user_id)
    await session.refresh(user)
    assert user.referred_by == 4242
    assert any(int(r.chat_id) == 4242 for r in tg.sent(SendMessage))


async def test_banned_user_blocked(tg, session):
    await make_user(session, tg.user_id, is_banned=True)
    await tg.send("/start")
    assert common.BANNED in tg.texts()[-1]


async def test_maintenance_mode(tg, app):
    await app.settings.set(K.MAINTENANCE, True)
    await tg.send("/start")
    assert common.MAINTENANCE in tg.texts()[-1]


async def test_force_join_never_blocks_start_but_gates_buttons(tg, session, mock_session):
    session.add(ForceJoinChannel(chat_id=-100123, title="کانال ما", invite_link="https://t.me/example"))
    await session.commit()
    mock_session.member_status[(-100123, tg.user_id)] = "left"
    await tg.send("/start")
    assert common.BTN_WALLET in tg.screen().labels()  # /start still works
    await tg.click(common.BTN_ACCOUNT)
    assert common.FORCE_JOIN in tg.screen().text
    mock_session.member_status[(-100123, tg.user_id)] = "member"
    await tg.click(common.BTN_JOINED)
    assert common.BTN_WALLET in tg.screen().labels()


# ---------------------------------------------------------------- VipBot transforms


def test_emoji_html_transform_skips_code_and_tags():
    emojis = EmojiMap.build({"🛒": "111", "☎️": "222"})
    html = '<b>خرید 🛒</b> <code>🛒</code> <a href="https://x/🛒">لینک</a> ☎'
    out = apply_to_html(html, emojis)
    assert '<b>خرید <tg-emoji emoji-id="111">🛒</tg-emoji></b>' in out
    assert "<code>🛒</code>" in out
    assert 'href="https://x/🛒"' in out
    assert '<tg-emoji emoji-id="222">☎</tg-emoji>' in out


def test_button_icon_and_color_modes():
    emojis = EmojiMap.build({"💳": "999"})
    markup = Kb().row(green("کیف پول 💳", "x")).markup()
    out = apply_to_markup(markup, emojis, "native")
    btn = out.inline_keyboard[0][0]
    assert btn.icon_custom_emoji_id == "999" and btn.text == "کیف پول" and btn.style == "success"
    assert markup.inline_keyboard[0][0].text == "کیف پول 💳"  # original untouched
    out = apply_to_markup(markup, EmojiMap.build({}), "emoji")
    assert out.inline_keyboard[0][0].text.startswith("🟢") and out.inline_keyboard[0][0].style is None


async def test_vipbot_applies_premium_emoji_to_outgoing(tg, app, mock_session):
    await app.emoji.upsert("💳", "5555")
    await tg.send("/start")
    sent = [r for r in tg.sent(TEXT_METHODS)][-1]
    wallet_btn = [b for row in sent.reply_markup.inline_keyboard for b in row if b.icon_custom_emoji_id == "5555"]
    assert wallet_btn and wallet_btn[0].text == "کیف پول"


def test_static_button_labels_fit():
    for name in dir(common):
        if name.startswith("BTN_"):
            assert len(getattr(common, name)) <= MAX_LABEL, name


async def test_vipbot_call_accepts_request_timeout_and_kwargs(bot):
    from aiogram.methods import GetMe

    me = await bot(GetMe(), request_timeout=5, extra_flag=True)
    assert me.username == "SpeedVipBot"


# ---------------------------------------------------------------- services


async def test_wallet_change_balance_and_ledger(session):
    await make_user(session, 1, balance=1000)
    await wallet.change_balance(session, 1, 500, reason="topup")
    with pytest.raises(wallet.InsufficientBalance):
        await wallet.change_balance(session, 1, -5000, reason="purchase")
    await session.commit()
    user = await session.get(User, 1)
    await session.refresh(user)
    assert user.balance == 1500
    entries = (await session.execute(select(WalletTransaction))).scalars().all()
    assert [e.balance_after for e in entries] == [1500]


async def test_topup_invoice_paid_once(session):
    await make_user(session, 1)
    from app.db.enums import PaymentMethod

    invoice = await wallet.create_invoice(session, user_id=1, kind=InvoiceKind.TOPUP, method=PaymentMethod.CARD, amount=70_000)
    assert invoice.code.startswith("TXN-") and len(invoice.code) == 14
    await wallet.mark_invoice_paid(session, invoice, reviewed_by=1000)
    await wallet.mark_invoice_paid(session, invoice, reviewed_by=1000)  # idempotent
    await session.commit()
    user = await session.get(User, 1)
    await session.refresh(user)
    assert user.balance == 70_000


async def test_checkout_with_discount_and_referral(session, app):
    await make_user(session, 10, balance=0)
    await make_user(session, 11, balance=100_000, referred_by=10)
    session.add(DiscountCode(code="OFF20", percent=20))
    await session.commit()
    quote = await purchase.quote_price(session, user_id=11, kind=ProductKind.VPN, base_price=50_000, code="off20")
    assert quote.final_price == 40_000
    result = await purchase.checkout(session, app, user_id=11, kind=ProductKind.VPN, quote=quote, title="20 گیگ")
    await session.commit()
    buyer, inviter = await session.get(User, 11), await session.get(User, 10)
    await session.refresh(buyer)
    await session.refresh(inviter)
    assert buyer.balance == 60_000
    assert inviter.balance == 4_000 and result.referral_amount == 4_000
    with pytest.raises(purchase.DiscountError) as err:
        await purchase.quote_price(session, user_id=11, kind=ProductKind.VPN, base_price=50_000, code="OFF20")
    assert err.value.reason == "already_used"
    invoices = (await session.execute(select(func.count()).select_from(Invoice))).scalar_one()
    assert invoices == 2


async def test_checkout_insufficient_balance(session, app):
    await make_user(session, 12, balance=1000)
    quote = purchase.Quote(base_price=5000)
    with pytest.raises(wallet.InsufficientBalance) as err:
        await purchase.checkout(session, app, user_id=12, kind=ProductKind.VPN, quote=quote, title="x")
    assert err.value.missing == 4000


async def test_settings_roundtrip_and_secret(app, session):
    assert await app.settings.get(K.TOPUP_MIN) == 50_000
    await app.settings.set(K.ZARINPAL_MERCHANT, "merchant-123")
    app.settings.clear_cache()
    assert await app.settings.get(K.ZARINPAL_MERCHANT) == "merchant-123"
    from app.db.models import Setting

    row = await session.get(Setting, K.ZARINPAL_MERCHANT)
    assert "merchant-123" not in str(row.value)


# ---------------------------------------------------------------- utils


def test_utils():
    assert parse_int("۱۰۰٬۰۰۰") == 100_000
    assert parse_int("50,000 ") == 50_000
    assert parse_int("abc") is None
    assert normalize_txn("8D0F2B8147") == "TXN-8d0f2b8147"
    assert normalize_txn("TXN-zzz") is None
    assert new_txn_code().startswith("TXN-")
    for good in ("ali12", "mahdi", "ws1_ksdf"):
        assert valid_username(good)
    for bad in ("ali_", "tele@", "_mahdi", "محسن", "a b"):
        assert not valid_username(bad)
    when = datetime(2026, 10, 22, 10, 30, tzinfo=timezone.utc)
    assert jdatetime_str(when) == "1405/07/30 - 14:00"
    assert remaining_days(datetime.now(timezone.utc) + timedelta(hours=30)) == 2
    assert remaining_days(datetime.now(timezone.utc) - timedelta(hours=1)) == 0


async def test_menu_callback_is_compact():
    assert len(MenuCB(action="services", arg=12).pack().encode()) <= 64


async def test_one_refused_premium_emoji_does_not_turn_the_others_off(tg, app, mock_session):
    """A newly added emoji Telegram refuses is left out; every other premium emoji keeps working."""
    await app.emoji.upsert("💳", "1111")
    await app.emoji.upsert("🌍", "2222")
    await app.emoji.upsert("🛒", "9999")  # the new one: Telegram does not know it
    mock_session.reject_emoji_ids = {"9999"}
    mock_session.unknown_emoji_ids = {"9999"}
    await tg.send("/start")
    icons = {b.icon_custom_emoji_id for row in tg.sent(TEXT_METHODS)[-1].reply_markup.inline_keyboard for b in row}
    assert {"1111", "2222"} <= icons and "9999" not in icons
    assert "🛒" in app.emoji.blocked
    await tg.send("/start")  # the next messages go straight out with the remaining premium emojis
    icons = {b.icon_custom_emoji_id for row in tg.sent(TEXT_METHODS)[-1].reply_markup.inline_keyboard for b in row}
    assert {"1111", "2222"} <= icons


async def test_refused_emoji_that_telegram_knows_is_found_as_the_newest(tg, app, mock_session):
    await app.emoji.upsert("💳", "1111")
    await app.emoji.upsert("🌍", "3333")  # newest; known to Telegram but refused in messages
    mock_session.reject_emoji_ids = {"3333"}
    await tg.send("/start")
    icons = {b.icon_custom_emoji_id for row in tg.sent(TEXT_METHODS)[-1].reply_markup.inline_keyboard for b in row}
    assert "1111" in icons and "3333" not in icons
    assert list(app.emoji.blocked) == ["🌍"]
    await app.emoji.upsert("🌍", "4444")  # re-adding it with another premium emoji clears the mark
    assert not app.emoji.blocked


def test_custom_emojis_capped_per_message():
    from app.ui.emoji import MAX_CUSTOM_EMOJIS

    out = apply_to_html("💳" * (MAX_CUSTOM_EMOJIS + 5), EmojiMap.build({"💳": "1"}))
    assert out.count("<tg-emoji") == MAX_CUSTOM_EMOJIS
