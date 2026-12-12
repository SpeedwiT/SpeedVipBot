"""Zarinpal and NowPayments top-ups against local fake gateways, plus the worker jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage

from app.db.enums import InvoiceStatus, PaymentMethod
from app.db.models import Invoice
from app.jobs import payments as jobs
from app.keyboards.wallet import InvoiceCB
from app.services.payments import nowpayments, topup, zarinpal
from app.services.settings import K
from app.texts import common
from app.texts import wallet as texts
from tests.factories import make_user
from tests.test_payments_helpers import (  # noqa: F401  (fixtures)
    balance,
    fake_nowpayments,
    fake_zarinpal,
    invoices,
    make_card,
    make_invoice,
    reload,
)
from tests.tg import TEXT_METHODS, msg_text


async def _start_zarinpal(tg, amount_label: str = "100,000 تومان") -> None:
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_ZARINPAL)
    await tg.click(amount_label)


# ---------------------------------------------------------------- Zarinpal


async def test_zarinpal_paid_via_deep_link(tg, session, fake_zarinpal):
    await _start_zarinpal(tg)
    (invoice,) = await invoices(session)
    assert invoice.method == PaymentMethod.ZARINPAL and invoice.gateway_ref == fake_zarinpal.authority
    request = fake_zarinpal.requests[0]
    assert request["amount"] == 1_000_000  # Rial
    assert request["callback_url"] == f"https://t.me/SpeedVipBot?start=pay_{invoice.code}"
    assert request["metadata"] == {"order_id": invoice.code}
    pay = tg.screen().find(texts.BTN_PAY_ONLINE)
    assert pay.url.endswith(f"/pg/StartPay/{fake_zarinpal.authority}") and pay.style == "success"

    fake_zarinpal.verify_code = 100
    await tg.send(f"/start pay_{invoice.code}")
    assert "پرداخت موفق" in tg.screen().text and "201" in tg.screen().text
    assert await balance(session, tg.user_id) == 100_000
    assert fake_zarinpal.verifies[-1] == {
        "merchant_id": "11111111-2222-3333-4444-555555555555",
        "amount": 1_000_000,
        "authority": fake_zarinpal.authority,
    }
    fake_zarinpal.verify_code = 101  # already verified: no second credit
    await tg.send(f"/start pay_{invoice.code}")
    assert "پرداخت موفق" in tg.screen().text
    assert await balance(session, tg.user_id) == 100_000
    assert (await reload(session, Invoice, invoice.id)).gateway_data["ref_id"] == "201"
    admin_notes = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=1000)]
    assert sum("شارژ آنلاین موفق" in t for t in admin_notes) == 1


async def test_zarinpal_deep_link_not_paid_and_foreign(tg, session, fake_zarinpal):
    await _start_zarinpal(tg)
    (invoice,) = await invoices(session)
    await tg.send(f"/start pay_{invoice.code}")  # -51: user cancelled at the bank
    assert "پرداخت تکمیل نشد" in tg.screen().text
    assert texts.BTN_PAY_ONLINE in tg.screen().labels()
    other = tg.as_user(5002, first_name="Other")
    fake_zarinpal.verify_code = 100
    await other.send(f"/start pay_{invoice.code}")
    assert texts.INVOICE_NOT_FOUND in other.screen().text
    assert await balance(session, tg.user_id) == 0
    await tg.send("/start pay_garbage")
    assert texts.INVOICE_NOT_FOUND in tg.screen().text


async def test_zarinpal_check_button(tg, session, fake_zarinpal):
    await _start_zarinpal(tg)
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert texts.PAYMENT_WAITING in tg.alerts()
    assert await balance(session, tg.user_id) == 0
    fake_zarinpal.verify_code = 100
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert "پرداخت موفق" in tg.screen().text
    assert await balance(session, tg.user_id) == 100_000


async def test_zarinpal_paid_via_job(tg, app, bot, session, fake_zarinpal):
    await _start_zarinpal(tg)
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 0
    fake_zarinpal.verify_code = 100
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 0
    assert await balance(session, tg.user_id) == 100_000
    notes = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id)]
    assert sum("پرداخت شما تایید شد" in t for t in notes) == 1


async def test_zarinpal_request_error_codes(tg, session, fake_zarinpal):
    fake_zarinpal.request_error = -10
    await _start_zarinpal(tg)
    assert "ساخت فاکتور پرداخت ناموفق" in tg.screen().text
    assert texts.ZARINPAL_ERRORS[-10] in tg.screen().text
    assert await invoices(session) == []  # nothing left behind


async def test_zarinpal_network_error(tg, session, fake_zarinpal, monkeypatch):
    monkeypatch.setattr(zarinpal, "BASE_URL_OVERRIDE", "http://127.0.0.1:9")
    await _start_zarinpal(tg)
    assert texts.GATEWAY_ERROR in tg.screen().text
    assert await invoices(session) == []


async def test_zarinpal_verify_errors_mapped(app, session, fake_zarinpal):
    invoice = await make_invoice(
        session, 6100, method=PaymentMethod.ZARINPAL, gateway_ref="A1", gateway_data={"amount_rial": 1_000_000}
    )
    for code in (-50, -54, -11):
        fake_zarinpal.verify_code = code
        check = await topup.query_gateway(app, invoice)
        assert check.outcome == "error" and texts.ZARINPAL_ERRORS[code] in check.error and check.permanent
    fake_zarinpal.verify_code = -12
    assert not (await topup.query_gateway(app, invoice)).permanent


async def test_close_gateway_invoice_verifies_first(tg, session, fake_zarinpal):
    await _start_zarinpal(tg)
    fake_zarinpal.verify_code = 100  # the user paid, then pressed "close"
    await tg.click(texts.BTN_CLOSE_INVOICE)
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.PAID
    assert await balance(session, tg.user_id) == 100_000


async def test_close_unpaid_gateway_invoice(tg, session, fake_zarinpal):
    await _start_zarinpal(tg)
    await tg.click(texts.BTN_CLOSE_INVOICE)
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.CANCELLED


async def test_late_payment_on_expired_invoice_via_deep_link(tg, app, bot, session, fake_zarinpal):
    await _start_zarinpal(tg)
    (invoice,) = await invoices(session)
    invoice.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await session.commit()
    assert await jobs.expire_invoices({"app": app, "bot": bot}) == 1  # final check: not paid -> expired
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.EXPIRED
    fake_zarinpal.verify_code = 100
    await tg.send(f"/start pay_{invoice.code}")
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.PAID
    assert await balance(session, tg.user_id) == 100_000


async def test_expire_job_credits_paid_gateway_invoice(app, bot, session, fake_zarinpal):
    invoice = await make_invoice(
        session,
        6200,
        method=PaymentMethod.ZARINPAL,
        gateway_ref="A2",
        gateway_data={"amount_rial": 1_000_000},
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=2),
    )
    fake_zarinpal.verify_code = 100
    await jobs.expire_invoices({"app": app, "bot": bot})
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID
    assert await balance(session, 6200) == 100_000


async def test_expire_job_card_invoices(app, bot, session):
    stale = await make_invoice(session, 6300, expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    fresh = await make_invoice(session, 6300)
    review = await make_invoice(
        session, 6300, status=InvoiceStatus.REVIEW, expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    assert await jobs.expire_invoices({"app": app, "bot": bot}) == 1
    assert (await reload(session, Invoice, stale.id)).status == InvoiceStatus.EXPIRED
    assert (await reload(session, Invoice, fresh.id)).status == InvoiceStatus.PENDING
    assert (await reload(session, Invoice, review.id)).status == InvoiceStatus.REVIEW  # admins still decide


def test_cron_jobs_registered():
    names = {c.name for c in jobs.CRON_JOBS}
    assert {"cron:check_gateway_payments", "cron:expire_invoices"} <= names
    assert jobs.check_gateway_payments in jobs.FUNCTIONS and jobs.expire_invoices in jobs.FUNCTIONS


# ---------------------------------------------------------------- NowPayments


async def _crypto_invoice(tg, app, amount: int = 150_000) -> None:
    await app.settings.set(K.TOPUP_PRESETS, [amount])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CRYPTO)
    await tg.click(f"{amount:,} تومان")
    assert "1.50$" in tg.screen().text  # 150,000 / 100,000 rounded up to cents
    await tg.click("تتر (TRC20)")


async def test_nowpayments_paid_via_job(tg, app, bot, session, fake_nowpayments):
    await _crypto_invoice(tg, app)
    created = fake_nowpayments.created[0]
    (invoice,) = await invoices(session)
    assert created["price_amount"] == 1.5 and created["price_currency"] == "usd"
    assert created["pay_currency"] == "usdttrc20" and created["order_id"] == invoice.code
    assert fake_nowpayments.headers[0] == "NP-KEY-0123456789ABCDEF"
    screen = tg.screen()
    assert "TXYZaddress1234567890" in screen.text and "1.512345" in screen.text and "TRC20" in screen.text
    assert screen.find(texts.BTN_COPY_ADDRESS).copy_text.text == "TXYZaddress1234567890"
    assert invoice.gateway_ref == "5745459419"

    fake_nowpayments.status = "confirming"
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert texts.PAYMENT_PROGRESS in tg.alerts()
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 0
    fake_nowpayments.status = "finished"
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert await balance(session, tg.user_id) == 150_000
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID


async def test_nowpayments_partially_paid(tg, app, bot, session, fake_nowpayments):
    await _crypto_invoice(tg, app)
    fake_nowpayments.status = "partially_paid"
    fake_nowpayments.actually_paid = 0.9
    await jobs.check_gateway_payments({"app": app, "bot": bot})
    await jobs.check_gateway_payments({"app": app, "bot": bot})  # notified only once
    assert await balance(session, tg.user_id) == 0
    user_notes = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id) if "پرداخت ناقص" in msg_text(r)]
    admin_notes = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=1000) if "پرداخت ناقص" in msg_text(r)]
    assert len(user_notes) == 1 and len(admin_notes) == 1 and "0.9" in user_notes[0]
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.PENDING


async def test_nowpayments_failed_status_expires(tg, app, bot, session, fake_nowpayments):
    await _crypto_invoice(tg, app)
    fake_nowpayments.status = "failed"
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert "ناموفق بود یا منقضی شد" in tg.screen().text
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.EXPIRED


async def test_nowpayments_expired_window_does_not_close_the_invoice(tg, app, bot, session, fake_nowpayments):
    """NowPayments marks its own payment window "expired", yet coins sent late still arrive: the invoice stays
    open (no "expired" message) and is credited when the payment finishes."""
    await _crypto_invoice(tg, app)
    fake_nowpayments.status = "expired"
    await tg.click(texts.BTN_CHECK_PAYMENT)
    assert "ناموفق بود یا منقضی شد" not in tg.screen().text
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.PENDING
    fake_nowpayments.status = "finished"
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID


async def test_nowpayments_amount_too_small(tg, app, session, fake_nowpayments):
    fake_nowpayments.create_error = (400, "AMOUNT_MINIMAL_ERROR")
    await _crypto_invoice(tg, app)
    assert "کمتر از حداقل مبلغ" in tg.screen().text
    assert await invoices(session) == []


async def test_nowpayments_minimum_checked_before_invoice(tg, app, session, fake_nowpayments):
    fake_nowpayments.min_usd = 19.6  # every coin needs about $20 because of network fees
    await app.settings.set(K.TOPUP_PRESETS, [150_000])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CRYPTO)
    await tg.click("150,000 تومان")
    text = tg.screen().text
    assert "برای هیچ‌کدام از ارزها کافی نیست" in text and "2,000,000 تومان" in text  # 19.6$ x 100,000 (+2%)
    assert fake_nowpayments.created == [] and await invoices(session) == []
    # the paying coin is asked as currency_from (asking usd -> coin gave a far too high minimum)
    assert fake_nowpayments.min_queries[0]["currency_from"] in ("usdttrc20", "trx", "ton")
    # minimum unavailable: the payment is still tried
    fake_nowpayments.min_usd = None
    await app.redis.flushdb()
    await _crypto_invoice(tg, app)
    assert len(fake_nowpayments.created) == 1


async def test_coins_above_the_amount_are_listed_with_their_minimum(tg, app, session, fake_nowpayments):
    fake_nowpayments.min_by_coin = {"ton": 30}  # only TON is too expensive for 150,000 Toman
    await app.settings.set(K.TOPUP_PRESETS, [150_000])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CRYPTO)
    await tg.click("150,000 تومان")
    screen = tg.screen()
    assert "برای این مبلغ قابل استفاده نیست" in screen.text and "3,060,000 تومان" in screen.text
    from app.keyboards.wallet import coin_name

    labels = screen.labels()
    assert f"{coin_name('usdttrc20')} 🪙" in labels and f"{coin_name('ton')} 🪙" not in labels


async def test_crypto_has_its_own_limits(tg, app, admin, session, fake_nowpayments):
    from app.keyboards.wallet import PayAdminCB

    assert await topup.limits(app, PaymentMethod.NOWPAYMENTS.value) == (100_000, 100_000_000)
    await admin.send("/start")
    await admin.click_data(PayAdminCB(action="np_limits"))
    assert "ارز دیجیتال" in admin.screen().text
    await admin.send("120000")
    await admin.send("5000000")
    await admin.click(texts.BTN_SAVE)
    assert await topup.limits(app, PaymentMethod.NOWPAYMENTS.value) == (120_000, 5_000_000)
    assert await topup.limits(app) == (50_000, 10_000_000)  # card / Zarinpal limits unchanged
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CRYPTO)
    assert "120,000 تومان" in tg.screen().text and "5,000,000 تومان" in tg.screen().text


async def test_nowpayments_unknown_error_shows_code_and_alerts_admins(tg, app, session, fake_nowpayments, mock_session):
    from aiogram.methods import SendMessage

    fake_nowpayments.create_error = (400, "PAYOUT_WALLET_NOT_SET")
    await _crypto_invoice(tg, app)
    assert "PAYOUT_WALLET_NOT_SET" in tg.screen().text and await invoices(session) == []
    alerts = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == 1000]
    assert alerts and "خطای درگاه NowPayments" in msg_text(alerts[-1])


def test_usd_conversion_rounds_up():
    assert str(nowpayments.usd_from_toman(150_000, 100_000)) == "1.50"
    assert str(nowpayments.usd_from_toman(100_001, 100_000)) == "1.01"
    assert nowpayments.plain_number(1e-05) == "0.00001"


async def test_only_owner_can_check_gateway_invoice(tg, session, fake_zarinpal):
    await make_user(session, tg.user_id)
    invoice = await make_invoice(session, 9999, method=PaymentMethod.ZARINPAL, gateway_ref="A9")
    fake_zarinpal.verify_code = 100
    await tg.send("/start")
    await tg.click_data(InvoiceCB(id=invoice.id, action="check"))
    assert texts.INVOICE_NOT_FOUND in tg.alerts()
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PENDING
    assert fake_zarinpal.verifies == []


async def test_card_method_hidden_when_gateways_only(tg, app, session, fake_zarinpal):
    await make_card(session)  # CARD_ENABLED was switched off by the fixture
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    labels = tg.screen().labels()
    assert texts.BTN_METHOD_ZARINPAL in labels and texts.BTN_METHOD_CARD not in labels


async def test_late_gateway_payment_on_expired_invoice_is_credited_by_the_job(app, bot, session, fake_zarinpal):
    """The invoice expired (unpaid at that moment) but the payment went through: the job still credits it."""
    invoice = await make_invoice(
        session,
        6400,
        method=PaymentMethod.ZARINPAL,
        gateway_ref="A9",
        gateway_data={"amount_rial": 1_000_000},
        status=InvoiceStatus.EXPIRED,
        expires_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )
    fake_zarinpal.verify_code = 100
    assert await jobs.check_gateway_payments({"app": app, "bot": bot}) == 1
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID
    assert await balance(session, 6400) == 100_000


async def test_coin_screen_shows_rate_and_per_coin_amounts(tg, app, session, fake_nowpayments):
    await app.settings.set(K.TOPUP_PRESETS, [150_000])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CRYPTO)
    await tg.click("150,000 تومان")
    text = tg.screen().text
    assert "1.50$" in text and "نرخ دلار" in text


async def test_zarinpal_start_without_bot_uses_cached_username(app, session, fake_zarinpal):
    # The website has no aiogram Bot, so it starts the very same gateway payment with bot=None;
    # the callback deep-link uses the @username the bot cached at startup (K.BOT_USERNAME).
    await app.settings.set(K.BOT_USERNAME, "SpeedShopBot")
    user = await make_user(session, user_id=7700)
    invoice, pay_url = await topup.start_zarinpal(app, None, session, user_id=user.id, amount=100_000)
    assert invoice.method == PaymentMethod.ZARINPAL
    assert fake_zarinpal.requests[-1]["callback_url"] == f"https://t.me/SpeedShopBot?start=pay_{invoice.code}"
    assert pay_url.endswith(f"/pg/StartPay/{fake_zarinpal.authority}")


async def test_gateway_start_without_bot_or_username_fails(app, session, fake_zarinpal):
    # With no cached username and no Bot, the web cannot build the callback: it must refuse cleanly.
    await app.settings.set(K.BOT_USERNAME, "")
    user = await make_user(session, user_id=7701)
    from app.services.payments.zarinpal import ZarinpalError
    import pytest
    with pytest.raises(ZarinpalError):
        await topup.start_zarinpal(app, None, session, user_id=user.id, amount=100_000)
