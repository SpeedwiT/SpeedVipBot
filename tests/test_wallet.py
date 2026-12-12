"""Wallet feature: user flows (wallet screen, top-up, card-to-card receipts, invoices, referral)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram.methods import EditMessageCaption, SendMessage, SendPhoto
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Admin, Invoice, User, WalletTransaction
from app.keyboards.common import MenuCB, TopupCB
from app.keyboards.wallet import InvoiceCB, ReceiptCB
from app.services.payments import topup
from app.services.settings import K
from app.texts import common
from app.texts import wallet as texts
from tests.factories import make_user
from tests.test_payments_helpers import balance, invoices, make_card, make_invoice, reload
from tests.tg import TEXT_METHODS, msg_text


async def _open_card_invoice(tg, amount_label: str = "100,000 تومان") -> None:
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CARD)
    await tg.click(amount_label)


# ---------------------------------------------------------------- wallet home


async def test_wallet_screen(tg, session):
    await make_user(session, tg.user_id, balance=25_000)
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    screen = tg.screen()
    assert "موجودی کیف پول" in screen.text and "25,000 تومان" in screen.text
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[texts.BTN_TOPUP] == "success"
    assert styles[texts.BTN_INVOICES] == "primary"
    assert styles[common.BTN_BACK] == "danger"
    await tg.click(common.BTN_BACK)
    assert common.BTN_WALLET in tg.screen().labels()


async def test_no_payment_method_available(tg, app):
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)  # card enabled by default but no card exists
    assert "روش پرداختی در دسترس نیست" in tg.screen().text


# ---------------------------------------------------------------- card to card


async def test_presets_respect_limits(tg, app, session):
    await make_card(session)
    await app.settings.set(K.TOPUP_PRESETS, [10_000, 50_000, 200_000, 99_000_000])
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CARD)
    labels = tg.screen().labels()
    assert "50,000 تومان" in labels and "200,000 تومان" in labels
    assert "10,000 تومان" not in labels and "99,000,000 تومان" not in labels
    assert texts.BTN_CUSTOM_AMOUNT in labels


async def test_card_flow_admin_approves_once(tg, admin, app, session, mock_session):
    card = await make_card(session)
    session.add(User(id=1001, full_name="Second admin"))
    session.add(Admin(user_id=1001))
    await session.commit()
    app.invalidate_admins()

    await _open_card_invoice(tg)
    screen = tg.screen()
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.PENDING and invoice.card_id == card.id and invoice.amount == 100_000
    assert invoice.code in screen.text and "6037-9975" in screen.text and "مهدی نباتی" in screen.text
    copy = screen.find(texts.BTN_COPY_CARD)
    assert copy.copy_text.text == card.card_number

    await tg.send_photo("receipt-1")
    assert "رسید شما ثبت شد" in tg.screen().text
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REVIEW and invoice.receipt_file_id == "receipt-1"
    notes = [r for r in tg.sent(SendPhoto) if invoice.code in (r.caption or "")]
    assert {int(r.chat_id) for r in notes} == {1000, 1001}
    assert len(invoice.gateway_data["notify"]) == 2

    await admin.click(texts.BTN_APPROVE, chat_id=1000)
    assert await balance(session, tg.user_id) == 100_000
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.PAID and invoice.reviewed_by == 1000
    user_msgs = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id)]
    assert any("شارژ کیف پول تایید شد" in t and "100,000 تومان" in t for t in user_msgs)
    # both admin notifications now show the result and lost their buttons
    edits = [r for r in tg.sent(EditMessageCaption) if "تایید شد" in (r.caption or "")]
    assert {int(r.chat_id) for r in edits} == {1000, 1001}
    assert all(r.reply_markup is None for r in edits)

    # the second admin clicks the (stale) approve button, and the first one double-clicks
    second = admin.as_user(1001, first_name="Second")
    await second.click_data(ReceiptCB(id=invoice.id, action="approve", src="n"), chat_id=1001)
    await admin.click_data(ReceiptCB(id=invoice.id, action="approve", src="n"), chat_id=1000)
    assert sum("قبلاً بررسی شده" in a for a in tg.alerts()) == 2
    assert await balance(session, tg.user_id) == 100_000
    ledger = (await session.execute(select(func.count()).select_from(WalletTransaction))).scalar_one()
    assert ledger == 1


async def test_concurrent_reviews_credit_once(app, session):
    invoice = await make_invoice(session, 6001, status=InvoiceStatus.REVIEW, receipt_file_id="x")

    async def approve(admin_id: int) -> bool:
        async with app.session_factory() as s:
            _, handled = await topup.review_receipt(s, invoice.id, admin_id=admin_id, approve=True)
            await s.commit()
            return handled

    results = await asyncio.gather(approve(1000), approve(1001), approve(1002))
    assert sorted(results) == [False, False, True]
    assert await balance(session, 6001) == 100_000


async def test_card_flow_rejected_with_reason(tg, admin, session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.send_photo("receipt-2")
    (invoice,) = await invoices(session)
    await admin.click(texts.BTN_REJECT, chat_id=1000)
    assert "دلیل رد رسید" in admin.screen(1000).text
    assert texts.BTN_NO_REASON in admin.screen(1000).labels()
    await admin.send_photo("not-text", chat_id=1000)  # wrong input type: re-asked, still waiting
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REVIEW
    await admin.send("مبلغ واریزی با فاکتور مطابقت ندارد", chat_id=1000)
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REJECTED and invoice.admin_note == "مبلغ واریزی با فاکتور مطابقت ندارد"
    assert await balance(session, tg.user_id) == 0
    msgs = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id)]
    assert any("رسید شما تایید نشد" in t and "مطابقت ندارد" in t for t in msgs)
    assert "رد شد" in admin.screen(1000).text


async def test_reject_without_reason_and_cancel(tg, admin, session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.send_photo("receipt-3")
    (invoice,) = await invoices(session)
    await admin.click(texts.BTN_REJECT, chat_id=1000)
    await admin.click(common.BTN_CANCEL, chat_id=1000)  # back to approve/reject
    assert texts.BTN_APPROVE in admin.screen(1000).labels()
    await admin.click(texts.BTN_REJECT, chat_id=1000)
    await admin.click(texts.BTN_NO_REASON, chat_id=1000)
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REJECTED and invoice.admin_note is None
    msgs = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id)]
    assert any(texts.NO_REASON in t for t in msgs)


async def test_receipt_as_pdf_and_wrong_input(tg, session, mock_session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.send("سلام")  # text instead of a receipt: re-asked with the invoice
    assert "تصویر رسید" in tg.screen().text and texts.BTN_CLOSE_INVOICE in tg.screen().labels()
    await tg.send_document("zip-file", "x.zip", mime_type="application/zip")
    assert "تصویر رسید" in tg.screen().text
    await tg.send_document("pdf-file", "r.pdf", mime_type="application/pdf")
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.REVIEW and invoice.gateway_data["receipt_type"] == "document"
    from aiogram.methods import SendDocument

    assert any(r.document == "pdf-file" for r in tg.sent(SendDocument, chat_id=1000))


async def test_keep_pending_then_continue_from_invoices(tg, session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.click(texts.BTN_KEEP_PENDING)
    assert texts.INVOICE_KEPT in tg.alerts()
    assert "فاکتورهای باز" in tg.screen().text
    await tg.click(texts.BTN_INVOICES)
    screen = tg.screen()
    assert "در انتظار: 1" in screen.text
    pending_button = [b for b in screen.buttons() if "در انتظار -" in b.text]
    assert pending_button and pending_button[0].style == "primary" and len(pending_button[0].text) <= 32
    await tg.click("در انتظار -")
    assert texts.BTN_SEND_RECEIPT in tg.screen().labels()
    await tg.click(texts.BTN_SEND_RECEIPT)
    assert "فاکتور شارژ" in tg.screen().text
    await tg.send_photo("later-receipt")
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.REVIEW


async def test_close_invoice(tg, session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.click(texts.BTN_CLOSE_INVOICE)
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.CANCELLED
    assert any("بسته شد" in a for a in tg.alerts())
    await tg.click_data(InvoiceCB(id=invoice.id, action="close"))  # double click
    (invoice,) = await invoices(session)
    assert invoice.status == InvoiceStatus.CANCELLED


async def test_custom_amount_validation(tg, app, session):
    await make_card(session)
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_TOPUP)
    await tg.click(texts.BTN_METHOD_CARD)
    await tg.click(texts.BTN_CUSTOM_AMOUNT)
    assert common.BTN_CANCEL in tg.screen().labels()
    await tg.send("abc")
    assert common.INVALID_NUMBER in tg.screen().text
    await tg.send_photo("p")
    assert common.SEND_TEXT in tg.screen().text
    await tg.send("1000")
    assert "50,000 تومان" in tg.screen().text and "10,000,000 تومان" in tg.screen().text
    assert await invoices(session) == []
    await tg.send("۱۲۰٬۰۰۰")
    (invoice,) = await invoices(session)
    assert invoice.amount == 120_000


async def test_commands_still_work_inside_forms(tg, session):
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.send("/start")
    assert common.BTN_WALLET in tg.screen().labels()


async def test_topup_shortcut_prefills_amount(tg, app, session):
    await make_card(session)
    await tg.send("/start")
    await tg.click_data(TopupCB(amount=12_345))  # below the minimum -> minimum
    assert "50,000 تومان" in tg.screen().text
    await tg.click_data(TopupCB(amount=73_210))  # rounded up to 1,000
    assert "74,000 تومان" in tg.screen().text
    await tg.click(texts.BTN_METHOD_CARD)  # straight to the invoice
    (invoice,) = await invoices(session)
    assert invoice.amount == 74_000 and invoice.code in tg.screen().text
    await tg.click_data(TopupCB(amount=50_000_000))  # above the maximum -> choose an amount
    assert "سقف" in tg.screen().text


async def test_receipt_long_after_expiry_refused(tg, session):
    await make_card(session)
    await _open_card_invoice(tg)
    (invoice,) = await invoices(session)
    invoice.expires_at = datetime.now(timezone.utc) - topup.LATE_PAYMENT_WINDOW - timedelta(minutes=1)
    await session.commit()
    await tg.send_photo("too-late")
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.EXPIRED
    assert "مهلت پرداخت این فاکتور" in tg.screen().text


async def test_receipt_shortly_after_expiry_is_accepted(tg, session):
    """The user paid in time but sent the receipt late: the payment must not be lost."""
    await make_card(session)
    await _open_card_invoice(tg)
    (invoice,) = await invoices(session)
    invoice.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await session.commit()
    await tg.send_photo("paid-in-time")
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REVIEW
    assert invoice.admin_note and "پس از پایان مهلت" in invoice.admin_note


async def test_expired_card_invoice_offers_late_receipt(tg, session):
    await make_user(session, tg.user_id)
    await make_card(session)
    await _open_card_invoice(tg)
    (invoice,) = await invoices(session)
    invoice.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    invoice.status = InvoiceStatus.EXPIRED.value
    await session.commit()
    await tg.click_data(InvoiceCB(id=invoice.id, action="view"))
    assert texts.BTN_SEND_RECEIPT in tg.screen().labels()


async def test_open_invoice_limit(tg, session):
    await make_user(session, tg.user_id)
    await make_card(session)
    for _ in range(topup.MAX_OPEN_INVOICES):
        await make_invoice(session, tg.user_id)
    await _open_card_invoice(tg)
    assert "فاکتورهای باز زیادی" in tg.screen().text
    assert len(await invoices(session)) == topup.MAX_OPEN_INVOICES


async def test_card_rotation(app, session):
    first, second = await make_card(session), await make_card(session, "6104337800000005", holder_name="B")
    picked = {(await topup.pick_card(app, session)).id for _ in range(4)}
    assert picked == {first.id, second.id}


# ---------------------------------------------------------------- invoices list / ownership


async def test_invoice_list_and_details(tg, app, session):
    await make_user(session, tg.user_id)
    paid = await make_invoice(session, tg.user_id, status=InvoiceStatus.PAID, paid_at=datetime.now(timezone.utc))
    rejected = await make_invoice(session, tg.user_id, status=InvoiceStatus.REJECTED, admin_note="رسید <ناخوانا>")
    await make_invoice(session, tg.user_id, kind=InvoiceKind.PURCHASE, method=PaymentMethod.WALLET, status=InvoiceStatus.PAID)
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(texts.BTN_INVOICES)
    screen = tg.screen()
    assert "تعداد کل فاکتورهای شما: <b>2</b>" in screen.text  # purchases are not top-ups
    styles = {b.text.split(" -")[0]: b.style for b in screen.buttons() if " - " in b.text}
    assert styles == {"تایید شده": "success", "رد شده": "danger"}
    await tg.click_data(InvoiceCB(id=rejected.id))
    text = tg.screen().text
    assert rejected.code in text and "رسید &lt;ناخوانا&gt;" in text
    assert tg.screen().labels()[-1] == texts.BTN_BACK_TO_INVOICES
    await tg.click_data(InvoiceCB(id=paid.id))
    assert "تاریخ پرداخت" in tg.screen().text


async def test_foreign_invoice_refused(tg, session):
    await make_user(session, tg.user_id)
    other = await make_invoice(session, 7777)
    await tg.send("/start")
    for action in ("view", "close", "receipt", "check", "keep"):
        await tg.click_data(InvoiceCB(id=other.id, action=action))
    assert tg.alerts().count(texts.INVOICE_NOT_FOUND) == 5
    other = await reload(session, Invoice, other.id)
    assert other.status == InvoiceStatus.PENDING
    await tg.send_photo("sneaky")  # no receipt state was entered
    assert (await reload(session, Invoice, other.id)).receipt_file_id is None


async def test_non_admin_cannot_review(tg, session):
    invoice = await make_invoice(session, 7778, status=InvoiceStatus.REVIEW, receipt_file_id="r")
    await tg.send("/start")
    await tg.click_data(ReceiptCB(id=invoice.id, action="approve", src="n"))
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.REVIEW
    assert await balance(session, 7778) == 0


# ---------------------------------------------------------------- referral


async def test_referral_screen(tg, app, session):
    await make_user(session, tg.user_id, referral_earned=12_000)
    await make_user(session, 8001, referred_by=tg.user_id)
    await make_user(session, 8002, referred_by=tg.user_id)
    await tg.send("/start")
    await tg.click(common.BTN_REFERRAL)
    screen = tg.screen()
    assert "https://t.me/SpeedVipBot?start=ref_5001" in screen.text
    assert "<b>2</b>" in screen.text and "12,000 تومان" in screen.text and "10٪" in screen.text
    copy = screen.find(texts.BTN_COPY_REF_LINK)
    assert copy.copy_text.text == "https://t.me/SpeedVipBot?start=ref_5001"
    share = screen.find(texts.BTN_SHARE_REF_LINK)
    assert share.url.startswith("https://t.me/share/url?url=https%3A%2F%2Ft.me%2FSpeedVipBot")
    assert screen.find(common.BTN_BACK).style == "danger"


async def test_referral_disabled(tg, app):
    await app.settings.set(K.REFERRAL_ENABLED, False)
    await tg.send("/start")
    await tg.click_data(MenuCB(action="referral"))
    assert texts.REFERRAL_DISABLED in tg.alerts()


def test_button_labels_fit():
    from app.ui.buttons import MAX_LABEL

    for name in dir(texts):
        if name.startswith("BTN_"):
            assert len(getattr(texts, name)) <= MAX_LABEL, name


async def test_receipt_review_in_support_group(tg, admin, app, session):
    """Receipts go to the support group; admins approve/reject there (no private-chat user row)."""
    group = -1009001
    await app.settings.set(K.SUPPORT_CHAT_ID, group)
    await make_card(session)
    await _open_card_invoice(tg)
    await tg.send_photo("group-receipt")
    (first,) = await invoices(session)
    assert any(invoice_code_in(r, first.code) for r in tg.sent(SendPhoto, chat_id=group))
    await admin.click(texts.BTN_APPROVE, chat_id=group)
    assert (await reload(session, Invoice, first.id)).status == InvoiceStatus.PAID
    assert "تایید شد" in tg.screen(group).text and tg.screen(group).labels() == []

    await _open_card_invoice(tg)
    await tg.send_photo("group-receipt-2")
    second = (await invoices(session))[-1]
    await admin.click(texts.BTN_REJECT, chat_id=group)
    await admin.send("رسید تکراری است", chat_id=group)
    second = await reload(session, Invoice, second.id)
    assert second.status == InvoiceStatus.REJECTED and second.admin_note == "رسید تکراری است"
    assert "رد شد" in tg.screen(group).text


def invoice_code_in(request, code: str) -> bool:
    return code in (request.caption or "")
