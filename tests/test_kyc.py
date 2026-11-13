"""Card verification (KYC) for large card-to-card top-ups."""

from __future__ import annotations

from aiogram.types import Contact, ReplyKeyboardMarkup
from sqlalchemy import select

from app.db.models import CardVerification
from app.keyboards.common import AdminCB
from app.services import kyc
from app.services.settings import K
from app.texts import common
from app.texts import kyc as t
from app.texts import wallet as wt
from app.utils.text import card_format
from tests.test_payments_helpers import (  # noqa: F401  (fake_nowpayments is a fixture)
    fake_nowpayments,
    luhn_valid,
    make_card,
)

CARD = luhn_valid("603799123456789")
ADMIN_ID = 1000


async def open_card_topup(tg, amount_label: str) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(wt.BTN_TOPUP)
    await tg.click(wt.BTN_METHOD_CARD)
    await tg.click(amount_label)


async def verify(tg) -> None:
    """User side of the form, up to the request being sent."""
    await tg.click(t.BTN_KYC_START)
    await tg.send_message_object(contact=Contact(phone_number="+989121234567", first_name="Ali", user_id=tg.user_id))
    await tg.send(CARD)
    await tg.send_photo("card-photo")
    await tg.click(t.BTN_KYC_SUBMIT)


def test_card_and_phone_normalization():
    assert kyc.normalize_card(f"{CARD[:4]} {CARD[4:8]}-{CARD[8:]}") == CARD
    assert kyc.normalize_card("6037991234567891" if CARD != "6037991234567891" else "6037991234567892") is None
    assert kyc.normalize_card("1234") is None
    assert kyc.normalize_phone("+98 912 123 4567") == "09121234567"
    assert kyc.normalize_phone("9121234567") == "09121234567"
    assert kyc.normalize_phone("+447700900123") == "+447700900123"


async def test_large_card_topup_needs_a_verified_card(tg, admin, app, session, mock_session):
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [500_000, 2_000_000])

    # small amounts: no verification
    await open_card_topup(tg, "500,000 تومان")
    assert "فاکتور شارژ" in tg.screen().text

    # above 1,000,000: verification first
    await open_card_topup(tg, "2,000,000 تومان")
    assert "احراز هویت کارت لازم است" in tg.screen().text and "1,000,000 تومان" in tg.screen().text
    await tg.click(t.BTN_KYC_START)
    assert isinstance(tg.screen().markup, ReplyKeyboardMarkup)
    assert tg.screen().markup.keyboard[0][0].request_contact is True
    await tg.send_message_object(contact=Contact(phone_number="+989120000000", first_name="X", user_id=999))
    assert "خودتان" in tg.screen().text  # someone else's number is refused
    await tg.send_message_object(contact=Contact(phone_number="+989121234567", first_name="Ali", user_id=tg.user_id))
    await tg.send("1234")
    assert t.CARD_INVALID in tg.screen().text
    await tg.send(CARD)
    assert "تاریخ انقضا" in tg.screen().text and "CVV2" in tg.screen().text
    await tg.send("no photo")
    assert t.PHOTO_NEEDED in tg.screen().text
    await tg.send_photo("card-photo")
    assert "09121234567" in tg.screen().text and card_format(CARD) in tg.screen().text
    await tg.click(t.BTN_KYC_SUBMIT)
    assert "ارسال شد" in tg.screen().text

    request = admin.screen()
    assert request.kind == "photo" and card_format(CARD) in request.text and "09121234567" in request.text
    item = (await session.execute(select(CardVerification))).scalar_one()
    assert item.card_last4 == CARD[-4:] and CARD not in item.card_number_enc  # stored encrypted

    await open_card_topup(tg, "2,000,000 تومان")
    assert "در حال بررسی" in tg.screen().text

    await admin.click(t.BTN_ADM_KYC_APPROVE)
    assert "تایید شد" in admin.screen().text
    assert any("احراز هویت کارت شما تایید شد" in (m.text or "") for m in mock_session.chat_messages(tg.user_id))

    # now the large top-up works, only from the verified card
    await open_card_topup(tg, "2,000,000 تومان")
    invoice = tg.screen().text
    assert "فاکتور شارژ" in invoice and f"****-****-****-{CARD[-4:]}" in invoice and "فقط از کارت" in invoice
    await tg.send_photo("receipt-photo")
    receipt = admin.screen()
    assert card_format(CARD) in receipt.text and "کارت مبدا واریز باید همین باشد" in receipt.text


async def test_rejected_request_tells_the_user_why(tg, admin, app, session, mock_session):
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)
    await admin.click(t.BTN_ADM_KYC_REJECT)
    assert "دلیل رد" in admin.screen().text
    await admin.send("عکس کارت واضح نیست")
    assert "رد شد" in admin.screen().text
    note = [m.text for m in mock_session.chat_messages(tg.user_id) if "تایید نشد" in (m.text or "")]
    assert note and "عکس کارت واضح نیست" in note[-1]
    await tg.send("/start")
    await tg.click(common.BTN_ACCOUNT)
    assert "🪪 احراز هویت: ❌ تایید نشده — عکس کارت واضح نیست" in tg.screen().text
    await open_card_topup(tg, "2,000,000 تومان")  # verification is offered again on the next large top-up
    assert t.BTN_KYC_START in tg.screen().labels()
    await admin.click_data(f"aky:ok:{(await kyc.latest(session, tg.user_id)).id}")
    assert t.ADMIN_ALREADY in admin.alerts()


async def test_admin_settings_switch_and_threshold(tg, admin, app, session):
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await admin.send("/start")
    await admin.click_data(AdminCB(section="kyc"))
    assert "1,000,000 تومان" in admin.screen().text
    await admin.click(t.BTN_ADM_KYC_THRESHOLD)
    await admin.send("3000000")
    assert await app.settings.get(K.KYC_THRESHOLD) == 3_000_000
    await open_card_topup(tg, "2,000,000 تومان")
    assert "فاکتور شارژ" in tg.screen().text  # below the new threshold
    await app.settings.set(K.KYC_THRESHOLD, 1_000_000)
    await admin.click_data(AdminCB(section="kyc"))
    await admin.click(t.BTN_ADM_KYC_OFF)
    assert await app.settings.get(K.KYC_ENABLED) is False
    await open_card_topup(tg, "2,000,000 تومان")
    assert "فاکتور شارژ" in tg.screen().text  # verification switched off


async def test_no_wallet_button_and_account_shows_the_status(tg, admin, app, session):
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    assert t.BTN_KYC not in tg.screen().labels()  # no menu button: it is offered when needed
    await tg.send("/start")
    await tg.click(common.BTN_ACCOUNT)
    assert "🪪 احراز هویت: ⚪️ انجام نشده" in tg.screen().text
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)
    await tg.send("/start")
    await tg.click(common.BTN_ACCOUNT)
    assert "⏳ در حال بررسی" in tg.screen().text
    await admin.click(t.BTN_ADM_KYC_APPROVE)
    await tg.send("/start")
    await tg.click(common.BTN_ACCOUNT)
    assert f"✅ تایید شده (کارت ****-****-****-{CARD[-4:]})" in tg.screen().text


async def test_large_amount_offers_crypto_or_cancel(tg, app, session, fake_nowpayments):
    from app.keyboards.common import TopupCB

    await make_card(session)
    await app.settings.set(K.CARD_ENABLED, True)  # the NowPayments fixture turns card payments off
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    labels = tg.screen().labels()
    assert t.BTN_KYC_START in labels and t.BTN_KYC_CRYPTO in labels and t.BTN_KYC_CANCEL in labels
    assert "بدون نیاز به احراز هویت" in tg.screen().text
    await tg.click(t.BTN_KYC_CRYPTO)  # straight to the coins for the same amount
    assert "2,000,000 تومان" in tg.screen().text and "ارز" in tg.screen().text
    await open_card_topup(tg, "2,000,000 تومان")
    await tg.click(t.BTN_KYC_CANCEL)
    assert wt.BTN_TOPUP in tg.screen().labels()  # back in the wallet

    # "top up the missing amount" after a big purchase: the methods screen warns right away
    await tg.click_data(TopupCB(amount=2_000_000))
    assert "فقط با کارت احراز‌شده" in tg.screen().text and "ارز دیجیتال" in tg.screen().text


async def test_admin_sees_every_card_of_a_user(tg, admin, app, session):
    from app.db.enums import InvoiceStatus, PaymentMethod
    from app.keyboards.common import AdminListCB
    from tests.test_payments_helpers import make_invoice

    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)
    await admin.click(t.BTN_ADM_KYC_REJECT)
    await admin.send("کارت خوانا نیست")
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)  # second card submission, approved
    await admin.click(t.BTN_ADM_KYC_APPROVE)
    await make_invoice(session, tg.user_id, method=PaymentMethod.ZARINPAL, status=InvoiceStatus.PAID,
                       gateway_data={"card_pan": "502229******5995"})

    await admin.send("/start")
    await admin.click_data(AdminListCB(what="user", id=tg.user_id))
    profile = admin.screen()
    assert f"🪪 کارت بانکی: ✅ <code>{card_format(CARD)}</code>" in profile.text
    await admin.click("کارت‌های بانکی 💳 (2)")
    cards = admin.screen().text
    assert cards.count(card_format(CARD)) == 2 and "✅" in cards and "❌" in cards and "کارت خوانا نیست" in cards
    assert "09121234567" in cards and "502229******5995" in cards  # Zarinpal card as reported by the bank
    await admin.click(t.BTN_ADM_KYC_PHOTO.format(id=1))
    assert admin.screen().kind == "photo" and card_format(CARD) in admin.screen().text


async def test_failing_check_still_blocks_and_errors_are_reported(tg, app, session, monkeypatch, mock_session):
    """If the verification lookup breaks (e.g. the table is missing after a failed update), a large card
    top-up still shows the verification screen; any other failure is answered instead of ignored."""
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])

    async def broken(*args, **kwargs):
        raise RuntimeError("relation card_verifications does not exist")

    monkeypatch.setattr(kyc, "approved", broken)
    monkeypatch.setattr(kyc, "pending", broken)
    await open_card_topup(tg, "2,000,000 تومان")
    assert "احراز هویت کارت لازم است" in tg.screen().text


async def test_unhandled_errors_are_answered(tg, app, monkeypatch, mock_session):
    from aiogram.methods import AnswerCallbackQuery

    from app.handlers.user import wallet

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(wallet, "show_wallet", boom)
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    answers = [r for r in mock_session.requests if isinstance(r, AnswerCallbackQuery) and r.show_alert]
    assert answers and answers[-1].text == common.ERROR


async def test_phone_step_has_colored_buttons_and_cancel_removes_keyboard(tg, app, session, mock_session):
    from aiogram.methods import SendMessage
    from aiogram.types import ReplyKeyboardMarkup, ReplyKeyboardRemove

    from app.states.wallet import KycForm

    async def state() -> str | None:
        from aiogram.fsm.storage.base import StorageKey

        key = StorageKey(bot_id=tg.bot.id, chat_id=tg.user_id, user_id=tg.user_id)
        return await tg.dp.storage.get_state(key)

    def removals() -> int:
        return sum(1 for r in mock_session.requests if isinstance(r, SendMessage) and isinstance(r.reply_markup, ReplyKeyboardRemove))

    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await tg.click(t.BTN_KYC_START)
    ask = [r for r in mock_session.requests if isinstance(r, SendMessage) and isinstance(r.reply_markup, ReplyKeyboardMarkup)][-1]
    (send_phone,), (cancel,) = ask.reply_markup.keyboard
    assert send_phone.request_contact and send_phone.style == "success"
    assert cancel.text == t.BTN_KYC_CANCEL and cancel.style == "danger"
    assert "/start" not in ask.text

    await tg.send(t.BTN_KYC_CANCEL)
    assert removals() == 1 and await state() is None
    assert "احراز هویت" in tg.screen().text

    # leaving with /start also takes the phone keyboard away
    await open_card_topup(tg, "2,000,000 تومان")
    await tg.click(t.BTN_KYC_START)
    assert await state() == KycForm.phone.state
    await tg.send("/start")
    assert removals() == 2 and common.BTN_WALLET in tg.screen().labels()


async def test_admin_asks_for_a_re_verification(tg, admin, app, session, mock_session):
    """The admin revokes the verified card from the user's card screen; the user is told why and
    can verify again, and large card-to-card top-ups stop working until they do."""
    from app.keyboards.common import AdminListCB

    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)
    await admin.click(t.BTN_ADM_KYC_APPROVE)
    assert await kyc.approved(session, tg.user_id) is not None

    await admin.send("/start")
    await admin.click_data(AdminListCB(what="user", id=tg.user_id))
    await admin.click("کارت‌های بانکی 💳 (1)")
    await admin.click(t.BTN_ADM_KYC_RECHECK)
    assert "احراز مجدد" in admin.screen().text and card_format(CARD) in admin.screen().text

    await admin.send("شماره کارت با نام حساب نمی‌خواند")
    assert t.ADM_RECHECK_SENT.format(user_id=tg.user_id) in admin.screen().text

    item = await kyc.latest(session, tg.user_id)
    await session.refresh(item)
    assert item.status == kyc.REVOKED and item.reject_reason == "شماره کارت با نام حساب نمی‌خواند"
    assert await kyc.approved(session, tg.user_id) is None

    # The user got the request, with the reason, and a way straight into the form.
    notice = tg.screen()
    assert "احراز مجدد" in notice.text and "شماره کارت با نام حساب نمی‌خواند" in notice.text
    await tg.click(t.BTN_KYC_RECHECK)
    assert "پشتیبانی از شما خواسته" in tg.screen().text
    assert t.BTN_KYC_START in [b.text for row in tg.screen().markup.inline_keyboard for b in row]

    # Large card-to-card top-ups are refused again until the new card is approved.
    await open_card_topup(tg, "2,000,000 تومان")
    assert "احراز هویت کارت لازم است" in tg.screen().text


async def test_re_verification_without_a_verified_card_is_refused(tg, admin, app, session, mock_session):
    from app.keyboards.common import AdminListCB

    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)  # left pending: an admin has not looked at it yet

    await admin.send("/start")
    await admin.click_data(AdminListCB(what="user", id=tg.user_id))
    await admin.click("کارت‌های بانکی 💳 (1)")
    labels = [b.text for row in admin.screen().markup.inline_keyboard for b in row]
    assert t.BTN_ADM_KYC_RECHECK not in labels  # nothing verified to revoke
    await admin.click_data(f"aky:recheck:{tg.user_id}")
    assert t.ADM_RECHECK_PENDING in admin.alerts()


async def test_re_verification_can_be_sent_without_a_reason(tg, admin, app, session, mock_session):
    from app.keyboards.common import AdminListCB

    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [2_000_000])
    await open_card_topup(tg, "2,000,000 تومان")
    await verify(tg)
    await admin.click(t.BTN_ADM_KYC_APPROVE)
    await admin.send("/start")
    await admin.click_data(AdminListCB(what="user", id=tg.user_id))
    await admin.click("کارت‌های بانکی 💳 (1)")
    await admin.click(t.BTN_ADM_KYC_RECHECK)
    await admin.click(t.BTN_ADM_KYC_RECHECK_OK)

    item = await kyc.latest(session, tg.user_id)
    await session.refresh(item)
    assert item.status == kyc.REVOKED and item.reject_reason is None
    assert "احراز مجدد" in tg.screen().text
