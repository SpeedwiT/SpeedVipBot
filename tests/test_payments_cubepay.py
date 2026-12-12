"""CubePay (cubevps.ir): card-to-card top-ups confirmed automatically from the bank SMS."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage

from app.db.enums import InvoiceStatus, PaymentMethod
from app.db.models import Invoice
from app.jobs import payments as jobs
from app.keyboards.wallet import PayAdminCB
from app.services.settings import K
from app.texts import common
from app.texts import wallet as texts
from tests.test_payments_helpers import (  # noqa: F401  (fixtures)
    FakeCubePay,
    balance,
    fake_cubepay,
    invoices,
    make_invoice,
    reload,
)
from tests.tg import TEXT_METHODS, msg_text


async def _cube_invoice(tg, app, amount: int = 200_000) -> None:
    await app.settings.set(K.TOPUP_PRESETS, [amount])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CUBEPAY)
    await tg.click(f"{amount:,} تومان")


async def test_invoice_shows_card_and_exact_amount_and_is_credited_automatically(tg, app, bot, session, fake_cubepay, mock_session):
    await _cube_invoice(tg, app)
    created = fake_cubepay.created[0]
    (invoice,) = await invoices(session)
    assert created["amount"] == 2_000_000 and created["type"] == "card"  # Rial
    assert created["order_id"] == invoice.code and created["redirect_after_payment"] is False
    assert created["callback_url"] == f"https://t.me/SpeedVipBot?start=pay_{invoice.code}"
    assert created["customer_user_id"] == str(tg.user_id) and created["customer_username"] == "ali"
    screen = tg.screen()
    assert "6219-8619-0041-2221" in screen.text and "علی رضایی" in screen.text
    assert "200,072" in screen.text and "200,000 تومان" in screen.text  # exact amount with CubePay's offset
    assert screen.find(texts.BTN_COPY_CARD).copy_text.text == "6219861900412221"
    assert screen.find(texts.BTN_COPY_EXACT_AMOUNT).copy_text.text == "200072"
    assert screen.find(texts.BTN_PAY_PAGE).url.startswith("https://cubevps.ir/smspay/pay.php")
    assert invoice.gateway_ref == fake_cubepay.authority and invoice.method == PaymentMethod.CUBEPAY.value
    assert invoice.expires_at <= datetime.now(timezone.utc) + timedelta(minutes=31)  # never outlives CubePay's 30 min

    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 0  # not paid yet (402)
    fake_cubepay.state = "paid"
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID
    assert await balance(session, tg.user_id) == 200_000
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 0  # credited once
    assert await balance(session, tg.user_id) == 200_000
    assert any("شارژ" in msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS) and r.chat_id == tg.user_id)


async def test_check_button_and_already_verified_counts_as_paid(tg, app, session, fake_cubepay):
    await _cube_invoice(tg, app)
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert texts.PAYMENT_WAITING in tg.alerts()
    fake_cubepay.state = "verified"  # verified earlier (e.g. our first check crashed): 409 still means paid
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert await balance(session, tg.user_id) == 200_000


async def test_expired_invoice_approved_late_is_still_credited(tg, app, bot, session, fake_cubepay):
    await _cube_invoice(tg, app)
    (invoice,) = await invoices(session)
    fake_cubepay.state = "expired"
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.EXPIRED
    fake_cubepay.state = "paid"  # the merchant approved a late receipt in CubePay
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert await balance(session, tg.user_id) == 200_000


async def test_foreign_order_is_never_credited(tg, app, bot, session, fake_cubepay):
    await _cube_invoice(tg, app)
    fake_cubepay.state = "paid"
    fake_cubepay.order_override = "TXN-SOMEONEELSE"
    await jobs.check_gateway_payments({"app": app, "bot": bot})
    assert await balance(session, tg.user_id) == 0


async def test_create_errors(tg, app, session, fake_cubepay, mock_session):
    fake_cubepay.create_error = (403, "Your merchant account has not been approved yet")
    await _cube_invoice(tg, app)
    assert "هنوز تایید نشده" in tg.screen().text
    assert await invoices(session) == []  # the invoice is removed again
    alerts = [msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS) and r.chat_id == 1000]
    assert alerts and "CubePay" in alerts[-1]
    fake_cubepay.create_error = (503, "capacity full")
    await _cube_invoice(tg, app)
    assert "ظرفیت" in tg.screen().text


async def test_admin_settings(admin, app, tg, session, fake_cubepay):
    await app.settings.set(K.CUBEPAY_ENABLED, False)
    await app.settings.set(K.CUBEPAY_TOKEN, None)
    await admin.send("/start")
    await admin.click_data(PayAdminCB(action="cp"))
    assert "@cubepy_bot" in admin.screen().text
    await admin.click(texts.BTN_CP_ENABLE)
    assert texts.CUBEPAY_NEED_TOKEN in admin.alerts()
    await admin.click(texts.BTN_CP_TOKEN)
    await admin.send("short")
    assert texts.BAD_CUBEPAY_TOKEN in admin.screen().text
    await admin.send(FakeCubePay.TOKEN)
    assert await app.settings.get(K.CUBEPAY_TOKEN) == FakeCubePay.TOKEN
    await admin.click(texts.BTN_CP_ENABLE)
    assert await app.settings.get(K.CUBEPAY_ENABLED) is True
    await admin.click(texts.BTN_CP_SHOW_CARD_ON)  # -> off: the card is shown on CubePay's page only
    await _cube_invoice(tg, app)
    assert "6219" not in tg.screen().text and "200,072" in tg.screen().text
    assert texts.BTN_COPY_CARD not in tg.screen().labels()


async def test_large_amount_needs_a_verified_card(tg, app, session, fake_cubepay):
    await _cube_invoice(tg, app, amount=2_000_000)
    assert "احراز هویت کارت لازم است" in tg.screen().text
    assert fake_cubepay.created == []


async def test_setup_guide_in_the_gateway_section(admin, app):
    await admin.send("/start")
    await admin.click_data(PayAdminCB(action="cp"))
    await admin.click(texts.BTN_CP_GUIDE)
    assert "🔗 پنل من" in admin.screen().text and "مدیریت کارت‌ها" in admin.screen().text
    assert admin.screen().find(texts.BTN_CP_OPEN_BOT).url == "https://t.me/cubepy_bot"
    await admin.click(texts.BTN_CP_GUIDE_NEXT)
    assert "راه‌اندازی آسان بانک" in admin.screen().text
    assert admin.screen().find(texts.BTN_CP_DOWNLOAD_APK).url.endswith("CubePay.apk")
    await admin.click(texts.BTN_CP_GUIDE_TROUBLE)
    assert "کیف پول کارمزد" in admin.screen().text
    await admin.click(texts.BTN_CP_BACK)
    assert "CubePay" in admin.screen().text and texts.BTN_CP_TOKEN in admin.screen().labels()
