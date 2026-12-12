"""Foundation tests for the button theme, QR cards and expiry reminders."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage
from sqlalchemy import select

from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Service, User
from app.services import theme
from app.services.expiry import reset_reminders, send_expiry_reminders
from app.services.qr import subscription_qr
from app.services.settings import K
from app.texts import common
from app.ui.buttons import Kb, green
from app.ui.emoji import EMPTY, apply_to_markup, normalize_label
from app.utils.qrcard import render_qr_card
from tests.factories import make_service, make_user
from tests.tg import TEXT_METHODS, msg_text


def test_normalize_label():
    assert normalize_label("کیف پول 💳") == "کیف پول"
    assert normalize_label("🟢 خرید اشتراک 🛒") == "خرید اشتراک"
    assert normalize_label("سرویس‌های من 🌍") == "سرویس‌های من"


def test_theme_override_applies_style_text_icon():
    markup = Kb().row(green("کیف پول 💳", "x")).markup()
    themed = apply_to_markup(markup, EMPTY, "native", {"کیف پول": {"style": "danger", "icon": "77", "text": "ولت من 💰"}})
    btn = themed.inline_keyboard[0][0]
    assert btn.style == "danger" and btn.icon_custom_emoji_id == "77" and btn.text == "ولت من"


async def test_theme_service_and_outgoing(tg, app):
    labels = {b.label for b in theme.known_buttons()}
    assert common.BTN_WALLET in labels and common.BTN_BACK in labels
    await theme.set_override(app, common.BTN_WALLET, style="success", icon="4242")
    await tg.send("/start")
    sent = tg.sent(TEXT_METHODS)[-1]
    wallet = [b for row in sent.reply_markup.inline_keyboard for b in row if b.icon_custom_emoji_id == "4242"]
    assert wallet and wallet[0].style == "success" and wallet[0].text == "کیف پول"
    await theme.set_override(app, common.BTN_WALLET, style="", icon="")
    assert common.BTN_WALLET not in str(await theme.get_theme(app))


def test_qr_card_png():
    png = render_qr_card("https://sub.example.com/sub/abc", lines=["حجم: 50 گیگ", "انقضا: 1405/09/01"])
    assert png.startswith(b"\x89PNG") and len(png) > 10_000


async def test_subscription_qr_plain_when_disabled(app, bot):
    await app.settings.set(K.QR_CARD_ENABLED, False)
    png = await subscription_qr(app, bot, "https://sub.example.com/sub/abc")
    assert png.startswith(b"\x89PNG")


async def test_expiry_reminders_once_per_threshold(app, bot, session, mock_session):
    await make_user(session, 7001)
    now = datetime.now(timezone.utc)
    soon = await make_service(session, 7001, ProductKind.VPS, title="سرور آلمان", expires_at=now + timedelta(hours=60))
    later = await make_service(session, 7001, ProductKind.VPN, title="ali12", expires_at=now + timedelta(days=20))
    gone = await make_service(session, 7001, ProductKind.RESELLER, title="نمایندگی", expires_at=now - timedelta(hours=1))

    assert await send_expiry_reminders(app, bot, now) == 2  # 3-day reminder + expired notice
    assert await send_expiry_reminders(app, bot, now) == 0  # nothing twice
    assert await send_expiry_reminders(app, bot, now + timedelta(hours=40)) == 1  # 1-day reminder

    texts = [msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == 7001]
    assert sum("یادآوری تمدید" in t for t in texts) == 2
    assert any("منقضی شد" in t for t in texts)
    admin_alerts = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == 1000]
    assert admin_alerts and "نمایندگی" in msg_text(admin_alerts[0])

    session.expire_all()
    rows = {s.id: s for s in (await session.execute(select(Service))).scalars()}
    assert rows[gone.id].status == ServiceStatus.EXPIRED.value
    assert rows[soon.id].reminders_sent == [3, 1]
    assert rows[later.id].reminders_sent == []
    reset_reminders(rows[soon.id])
    assert rows[soon.id].reminders_sent == []


async def test_qr_brand_name_setting(app, bot, monkeypatch):
    captured = {}

    def fake_render(data, *, title, subtitle, lines, background):
        captured.update(title=title, subtitle=subtitle)
        return b"\x89PNG-fake"

    monkeypatch.setattr("app.services.qr.render_qr_card", fake_render)
    await app.settings.set(K.SHOP_NAME, "فروشگاه من")
    await subscription_qr(app, bot, "https://sub.example.com/sub/abc")
    assert captured["title"] == "فروشگاه من"
    await app.settings.set(K.QR_BRAND_NAME, "Speed VIP ⚡")
    await app.settings.set(K.QR_SUBTITLE, "با یک اسکن وصل شوید")
    await subscription_qr(app, bot, "https://sub.example.com/sub/abc")
    assert captured == {"title": "Speed VIP ⚡", "subtitle": "با یک اسکن وصل شوید"}


async def test_restore_flag_blocks_updates_before_db(tg, app):
    from app.core.context import RESTORE_FLAG_KEY

    await app.redis.set(RESTORE_FLAG_KEY, "1", ex=60)
    await tg.send("/start")
    assert any(common.RESTORING in t for t in tg.texts())
    async with app.session_factory() as session:  # the DB was not touched: no user row yet
        assert await session.get(User, 5001) is None
    await app.redis.delete(RESTORE_FLAG_KEY)
    await tg.send("/start")
    async with app.session_factory() as session:
        assert await session.get(User, 5001) is not None


def test_random_password_policy():
    import string

    from app.utils.codes import random_password

    for _ in range(200):
        pw = random_password()
        assert len(pw) >= 12
        assert sum(c in string.ascii_uppercase for c in pw) >= 2
        assert sum(c in string.ascii_lowercase for c in pw) >= 2
        assert sum(c in string.digits for c in pw) >= 2
        assert any(c in "@#%+=_-" for c in pw)


async def test_checkout_insufficient_leaves_nothing_and_refund_reverts_extras(session, app):
    from sqlalchemy import func

    from app.db.enums import InvoiceKind, InvoiceStatus
    from app.db.models import DiscountCode, DiscountUsage, Invoice
    from app.services.purchase import checkout, quote_price, refund
    from app.services.wallet import InsufficientBalance

    inviter = await make_user(session, 7101, balance=0)
    buyer = await make_user(session, 7102, balance=50_000)
    buyer.referred_by = inviter.id
    code = DiscountCode(code="OFF10", percent=10, is_active=True)
    session.add(code)
    await session.commit()
    code_id = code.id

    quote = await quote_price(session, user_id=buyer.id, kind=ProductKind.VPN, base_price=500_000, code="OFF10")
    try:
        await checkout(session, app, user_id=buyer.id, kind=ProductKind.VPN, quote=quote, title="x")
        raise AssertionError("expected InsufficientBalance")
    except InsufficientBalance:
        pass
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(Invoice)) == 0

    quote = await quote_price(session, user_id=buyer.id, kind=ProductKind.VPN, base_price=40_000, code="OFF10")
    result = await checkout(session, app, user_id=buyer.id, kind=ProductKind.VPN, quote=quote, title="x")
    await session.commit()
    await session.refresh(inviter)
    assert inviter.balance == 3_600  # 10% of 36,000
    await refund(session, result.invoice, reason="delivery failed")
    await session.commit()
    session.expire_all()
    assert (await session.get(User, 7102)).balance == 50_000
    inviter = await session.get(User, 7101)
    assert inviter.balance == 0 and inviter.referral_earned == 0
    assert (await session.get(DiscountCode, code_id)).used_count == 0
    assert await session.scalar(select(func.count()).select_from(DiscountUsage)) == 0
    reward = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.REFERRAL.value))).scalar_one()
    assert reward.status == InvoiceStatus.CANCELLED.value
