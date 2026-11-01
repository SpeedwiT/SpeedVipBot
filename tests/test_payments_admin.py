"""Admin payments section: cards, limits, presets, gateways, receipts, invoice search and the data browser."""

from __future__ import annotations

from datetime import datetime, timezone

from aiogram.methods import DeleteMessage, SendPhoto
from sqlalchemy import select

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Invoice, PaymentCard, Setting, User
from app.keyboards.common import AdminCB, AdminListCB
from app.keyboards.wallet import BrowseCtx, PayAdminCB, ReceiptCB
from app.services import wallet
from app.services.settings import K
from app.texts import common
from app.texts import wallet as texts
from tests.factories import make_service, make_user
from tests.test_payments_helpers import balance, luhn_valid, make_card, make_invoice, reload

ADMIN = 1000


async def _payments(admin) -> None:
    await admin.send("/start")
    await admin.click_data(AdminCB(section="payments"))


async def _cards(session) -> list[PaymentCard]:
    query = select(PaymentCard).order_by(PaymentCard.id).execution_options(populate_existing=True)
    return list((await session.execute(query)).scalars().all())


# ---------------------------------------------------------------- access


async def test_non_admin_cannot_reach_admin_sections(tg, session):
    await tg.send("/start")
    for cb in (
        AdminCB(section="payments"),
        PayAdminCB(action="card_add"),
        AdminListCB(what="invoices"),
        AdminListCB(what="tx"),
        AdminCB(section="discounts"),
        AdminCB(section="referral"),
    ):
        await tg.click_data(cb)
        assert "مالی و پرداخت" not in tg.screen().text
        assert common.BTN_WALLET in tg.screen().labels()  # fallback: main menu


async def test_payments_home(admin, app, session):
    await make_card(session)
    await make_invoice(session, 6001, status=InvoiceStatus.REVIEW, receipt_file_id="r")
    await _payments(admin)
    text = admin.screen(ADMIN).text
    assert "مالی و پرداخت" in text and "(1 کارت فعال)" in text and "رسیدهای در انتظار بررسی: <b>1</b>" in text
    labels = admin.screen(ADMIN).labels()
    for label in (texts.BTN_ADM_CARDS, texts.BTN_ADM_ALL_INVOICES, texts.BTN_ADM_LEDGER, texts.BTN_ADM_SEARCH):
        assert label in labels
    assert admin.screen(ADMIN).find(common.BTN_BACK).callback_data == AdminCB(section="home").pack()


# ---------------------------------------------------------------- cards


async def test_add_card_form(admin, session):
    await make_card(session, luhn_valid("603799111111111"))
    await _payments(admin)
    await admin.click(texts.BTN_ADM_CARDS)
    await admin.click(texts.BTN_ADD_CARD)
    assert "مرحله 1 از 3" in admin.screen(ADMIN).text
    await admin.send("1234")
    assert texts.CARD_BAD_NUMBER in admin.screen(ADMIN).text
    await admin.send(luhn_valid("603799111111111"))
    assert texts.CARD_DUPLICATE in admin.screen(ADMIN).text
    bad_luhn = "6104337800000001" if luhn_valid("610433780000000")[-1] != "1" else "6104337800000002"
    await admin.send(bad_luhn)
    assert "شماره کارت مشکوک" in admin.screen(ADMIN).text
    await admin.click(texts.BTN_LUHN_CONTINUE)
    assert "مرحله 2 از 3" in admin.screen(ADMIN).text
    await admin.send("a")
    assert texts.CARD_BAD_HOLDER in admin.screen(ADMIN).text
    await admin.send_photo("x")
    assert common.SEND_TEXT in admin.screen(ADMIN).text
    await admin.send("علی <رضایی>")
    assert "بانک ملت" in admin.screen(ADMIN).text  # detected from the 610433 prefix
    await admin.click("بانک ملت ✅")
    confirm = admin.screen(ADMIN)
    assert "علی &lt;رضایی&gt;" in confirm.text and "6104-3378" in confirm.text
    assert confirm.find(texts.BTN_SAVE_CARD).style == "success"
    await admin.click(texts.BTN_SAVE_CARD)
    cards = await _cards(session)
    assert len(cards) == 2 and cards[1].card_number == bad_luhn and cards[1].bank_name == "بانک ملت"
    assert texts.CARD_SAVED in admin.screen(ADMIN).text


async def test_add_card_with_persian_digits_and_skip_bank(admin, session):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_CARDS)
    await admin.click(texts.BTN_ADD_CARD)
    number = luhn_valid("589463123456789")
    persian = number.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    await admin.send(f"{persian[:4]}-{persian[4:8]} {persian[8:12]}-{persian[12:]}")
    await admin.send("مریم احمدی")
    await admin.click(common.BTN_SKIP)
    await admin.click(texts.BTN_SAVE_CARD)
    (card,) = await _cards(session)
    assert card.card_number == number and card.bank_name is None


async def test_add_card_cancel(admin, session):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_CARDS)
    await admin.click(texts.BTN_ADD_CARD)
    await admin.click(common.BTN_CANCEL)
    assert "کارت‌های بانکی" in admin.screen(ADMIN).text
    await admin.send(luhn_valid("603799222222222"))  # no form anymore: the fallback answers
    assert await _cards(session) == []


async def test_card_toggle_edit_delete(admin, session):
    card = await make_card(session)
    await _payments(admin)
    await admin.click(texts.BTN_ADM_CARDS)
    await admin.click("مهدی نباتی")
    await admin.click(texts.BTN_CARD_DISABLE)
    assert not (await reload(session, PaymentCard, card.id)).is_active
    await admin.click(texts.BTN_CARD_ENABLE)
    assert (await reload(session, PaymentCard, card.id)).is_active
    await admin.click(texts.BTN_CARD_EDIT_HOLDER)
    await admin.send("x")
    assert texts.CARD_BAD_HOLDER in admin.screen(ADMIN).text
    await admin.send("حسین کریمی")
    assert (await reload(session, PaymentCard, card.id)).holder_name == "حسین کریمی"
    await admin.click(texts.BTN_CARD_DELETE)
    assert "مطمئن هستید" in admin.screen(ADMIN).text
    await admin.click(texts.BTN_YES_DELETE)
    assert await _cards(session) == []
    await admin.click_data(PayAdminCB(action="card_del_ok", id=card.id))  # double click: harmless
    assert "کارت‌های بانکی" in admin.screen(ADMIN).text


# ---------------------------------------------------------------- limits / presets / ttl


async def test_min_max_form(admin, app, session):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_LIMITS)
    await admin.send("abc")
    assert common.INVALID_NUMBER in admin.screen(ADMIN).text
    await admin.send("500")
    assert "حداقل" in admin.screen(ADMIN).text
    await admin.send("۱۰۰٬۰۰۰")
    assert "مرحله 2 از 2" in admin.screen(ADMIN).text
    await admin.send("50000")
    assert "بیشتر از حداقل" in admin.screen(ADMIN).text
    await admin.send("5,000,000")
    assert "100,000 تومان" in admin.screen(ADMIN).text and "5,000,000 تومان" in admin.screen(ADMIN).text
    assert await app.settings.get(K.TOPUP_MIN) == 50_000  # nothing saved before confirmation
    await admin.click(texts.BTN_SAVE)
    assert await app.settings.get(K.TOPUP_MIN) == 100_000
    assert await app.settings.get(K.TOPUP_MAX) == 5_000_000


async def test_presets(admin, app):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_PRESETS)
    await admin.click("حذف 500,000 تومان")
    assert 500_000 not in await app.settings.get(K.TOPUP_PRESETS)
    await admin.click(texts.BTN_ADD_PRESET)
    await admin.send("100000")
    assert texts.PRESET_DUPLICATE in admin.screen(ADMIN).text
    await admin.send("20000")
    assert "باید بین" in admin.screen(ADMIN).text
    await admin.send("300000")
    assert await app.settings.get(K.TOPUP_PRESETS) == [50_000, 100_000, 200_000, 300_000]


async def test_card_method_toggle_and_ttl(admin, app):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_CARD_METHOD)
    await admin.click(texts.BTN_CARD_METHOD_DISABLE)
    assert await app.settings.get(K.CARD_ENABLED) is False
    await admin.click(texts.BTN_SET_TTL)
    await admin.send("2")
    assert "بین 5 تا 1440" in admin.screen(ADMIN).text
    await admin.send("90")
    assert await app.settings.get(K.INVOICE_TTL_MINUTES) == 90


# ---------------------------------------------------------------- gateways


async def test_zarinpal_settings(admin, app, session):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_ZARINPAL)
    await admin.click(texts.BTN_ZP_ENABLE)
    assert texts.ZARINPAL_NEED_MERCHANT in admin.alerts()
    await admin.click(texts.BTN_ZP_MERCHANT)
    await admin.send("bad-merchant")
    assert "مرچنت کد معتبر نیست" in admin.screen(ADMIN).text
    requests = await admin.send("AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
    assert any(isinstance(r, DeleteMessage) and int(r.chat_id) == ADMIN for r in requests)  # secret removed
    assert await app.settings.get(K.ZARINPAL_MERCHANT) == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    row = await session.get(Setting, K.ZARINPAL_MERCHANT)
    assert "aaaaaaaa" not in str(row.value)  # stored encrypted
    assert "aaaaaaaa" not in admin.screen(ADMIN).text  # masked on screen
    await admin.click(texts.BTN_ZP_ENABLE)
    await admin.click(texts.BTN_ZP_SANDBOX_ON)
    assert await app.settings.get(K.ZARINPAL_ENABLED) is True
    assert await app.settings.get(K.ZARINPAL_SANDBOX) is True


async def test_nowpayments_settings(admin, app, session):
    await _payments(admin)
    await admin.click(texts.BTN_ADM_NOWPAYMENTS)
    await admin.click(texts.BTN_NP_ENABLE)
    assert texts.NOWPAYMENTS_NEED_KEY in admin.alerts()
    await admin.click(texts.BTN_NP_KEY)
    await admin.send("short")
    assert "API Key معتبر نیست" in admin.screen(ADMIN).text
    await admin.send("ABCD123-EFGH456-IJKL789-MNOP012")
    assert await app.settings.get(K.NOWPAYMENTS_API_KEY) == "ABCD123-EFGH456-IJKL789-MNOP012"
    assert "ABCD123" not in str((await session.get(Setting, K.NOWPAYMENTS_API_KEY)).value)
    await admin.click(texts.BTN_NP_RATE)
    await admin.send("10")
    assert "نرخ دلار باید بین" in admin.screen(ADMIN).text
    await admin.send("95,500")
    assert await app.settings.get(K.USD_RATE) == 95_500
    await admin.click(texts.BTN_NP_COINS)
    await admin.click("حذف ترون (TRX)")
    assert await app.settings.get(K.NOWPAYMENTS_CURRENCIES) == ["usdttrc20", "ton"]
    await admin.click(texts.BTN_ADD_COIN)
    await admin.send("us dt!")
    assert texts.BAD_COIN in admin.screen(ADMIN).text
    await admin.send("TON")
    assert texts.COIN_DUPLICATE in admin.screen(ADMIN).text
    await admin.send("USDTBSC")
    assert await app.settings.get(K.NOWPAYMENTS_CURRENCIES) == ["usdttrc20", "ton", "usdtbsc"]
    await admin.click(texts.BTN_ADM_BACK_NOWPAYMENTS)
    await admin.click(texts.BTN_NP_ENABLE)
    assert await app.settings.get(K.NOWPAYMENTS_ENABLED) is True


# ---------------------------------------------------------------- receipts & search


async def test_receipts_list_and_approve_from_panel(admin, session, tg):
    await make_user(session, 6001, full_name="Reza")
    invoice = await make_invoice(session, 6001, status=InvoiceStatus.REVIEW, receipt_file_id="photo-1")
    await _payments(admin)
    await admin.click(texts.BTN_ADM_RECEIPTS)
    assert "تعداد: <b>1</b>" in admin.screen(ADMIN).text
    requests = await admin.click("Reza")
    assert any(isinstance(r, SendPhoto) and r.photo == "photo-1" for r in requests)
    assert invoice.code in admin.screen(ADMIN).text
    await admin.click(texts.BTN_APPROVE)
    assert await balance(session, 6001) == 100_000
    screen = admin.screen(ADMIN)
    assert texts.APPROVED_ALERT in screen.text and texts.BTN_APPROVE not in screen.labels()
    await admin.click(texts.BTN_ADM_BACK_RECEIPTS)
    assert "رسیدی برای بررسی وجود ندارد" in admin.screen(ADMIN).text


async def test_invoice_search(admin, session):
    await make_user(session, 6002, full_name="Sara", username="sara")
    invoice = await make_invoice(
        session,
        6002,
        kind=InvoiceKind.PURCHASE,
        method=PaymentMethod.WALLET,
        status=InvoiceStatus.PAID,
        original_amount=120_000,
        description="20 گیگ",
    )
    await _payments(admin)
    await admin.click(texts.BTN_ADM_SEARCH)
    await admin.send("hello")
    assert "کد رهگیری معتبر نیست" in admin.screen(ADMIN).text
    await admin.send("TXN-0000000000")
    assert "پیدا نشد" in admin.screen(ADMIN).text
    await admin.send(invoice.code.removeprefix("TXN-").upper())
    text = admin.screen(ADMIN).text
    assert invoice.code in text and "@sara" in text and "خرید" in text and "120,000 تومان" in text
    assert texts.BTN_ADM_SEARCH_AGAIN in admin.screen(ADMIN).labels()


async def test_search_result_review_buttons(admin, session):
    invoice = await make_invoice(session, 6003, status=InvoiceStatus.REVIEW, receipt_file_id="p")
    await _payments(admin)
    await admin.click(texts.BTN_ADM_SEARCH)
    await admin.send(invoice.code.lower())
    await admin.click(texts.BTN_REJECT)
    await admin.send("تصویر ناخواناست")
    invoice = await reload(session, Invoice, invoice.id)
    assert invoice.status == InvoiceStatus.REJECTED and invoice.admin_note == "تصویر ناخواناست"


# ---------------------------------------------------------------- data browser (AdminListCB)


async def _seed_invoices(session) -> dict[str, Invoice]:
    await make_user(session, 7001, full_name="Ali")
    await make_user(session, 7002, full_name="Mina")
    seeded: dict[str, Invoice] = {}
    for i in range(12):
        seeded[f"topup{i}"] = await make_invoice(
            session, 7001, amount=10_000 + i, status=InvoiceStatus.PAID, paid_at=datetime.now(timezone.utc)
        )
    seeded["review"] = await make_invoice(session, 7002, amount=55_000, status=InvoiceStatus.REVIEW, receipt_file_id="ph")
    service = await make_service(session, 7002, title="vpn-1")
    seeded["purchase"] = await make_invoice(
        session, 7002, amount=80_000, kind=InvoiceKind.PURCHASE, method=PaymentMethod.WALLET,
        status=InvoiceStatus.PAID, service_id=service.id,
    )
    return seeded


async def test_invoice_browser_filters_and_pagination(admin, session):
    seeded = await _seed_invoices(session)
    await _payments(admin)
    await admin.click(texts.BTN_ADM_ALL_INVOICES)
    screen = admin.screen(ADMIN)
    assert "تعداد: <b>14</b>" in screen.text and "صفحه 1 از 2" in screen.text
    assert seeded["purchase"].code in screen.text  # newest first
    assert screen.find(texts.BTN_FS_ALL).text.endswith("✅")
    await admin.click(common.BTN_NEXT)
    assert "صفحه 2 از 2" in admin.screen(ADMIN).text and seeded["topup0"].code in admin.screen(ADMIN).text
    await admin.click(texts.BTN_FS_REVIEW)
    screen = admin.screen(ADMIN)
    assert "تعداد: <b>1</b>" in screen.text and "55,000 تومان" in screen.text and "صفحه 1 از 1" in screen.text
    assert screen.find(texts.BTN_FS_REVIEW).style == "success"
    await admin.click(texts.BTN_FS_ALL)
    await admin.click(texts.BTN_FK_PURCHASE)
    screen = admin.screen(ADMIN)
    assert "تعداد: <b>1</b>" in screen.text and "مجموع مبالغ: <b>80,000 تومان</b>" in screen.text
    await admin.click_data(AdminListCB(what="invoices", f="paid.topup", page=7))  # page clamped
    assert "صفحه 2 از 2" in admin.screen(ADMIN).text


async def test_invoice_browser_user_filter_and_card_links(admin, session):
    seeded = await _seed_invoices(session)
    await _payments(admin)
    await admin.click_data(AdminListCB(what="invoices", id=7002))
    screen = admin.screen(ADMIN)
    assert "Mina" in screen.text and "تعداد: <b>2</b>" in screen.text
    assert screen.find(texts.BTN_ADM_USER_CARD).callback_data == AdminListCB(what="user", id=7002).pack()
    await admin.click(seeded["purchase"].code)
    card = admin.screen(ADMIN)
    assert seeded["purchase"].code in card.text
    assert card.find(texts.BTN_ADM_USER_CARD).callback_data == AdminListCB(what="user", id=7002).pack()
    assert card.find(texts.BTN_ADM_ORDER_CARD).callback_data == AdminListCB(
        what="order", id=seeded["purchase"].service_id
    ).pack()
    await admin.click(texts.BTN_ADM_BACK_LIST)
    assert "Mina" in admin.screen(ADMIN).text and "تعداد: <b>2</b>" in admin.screen(ADMIN).text
    # a receipt under review: photo button + approve from the browser card
    await admin.click(seeded["review"].code)
    card = admin.screen(ADMIN)
    assert texts.BTN_ADM_ORDER_CARD not in card.labels() and texts.BTN_ADM_RECEIPT_PHOTO in card.labels()
    requests = await admin.click(texts.BTN_ADM_RECEIPT_PHOTO)
    assert any(isinstance(r, SendPhoto) and r.photo == "ph" for r in requests)
    await admin.click(texts.BTN_APPROVE)
    assert (await reload(session, Invoice, seeded["review"].id)).status == InvoiceStatus.PAID
    await admin.click(texts.BTN_ADM_BACK_LIST)
    assert "Mina" in admin.screen(ADMIN).text


async def test_ledger_browser(admin, session):
    await make_user(session, 7101, full_name="Ali")
    await make_user(session, 7102, full_name="Mina")
    topup_invoice = await make_invoice(session, 7101, amount=90_000, status=InvoiceStatus.REVIEW, receipt_file_id="r")
    await wallet.mark_invoice_paid(session, topup_invoice, reviewed_by=ADMIN)
    await wallet.change_balance(session, 7101, -30_000, reason="purchase", description="خرید")
    await wallet.change_balance(session, 7102, 5_000, reason="admin")
    await session.commit()
    await _payments(admin)
    await admin.click(texts.BTN_ADM_LEDGER)
    text = admin.screen(ADMIN).text
    assert "مجموع واریز: <b>95,000 تومان</b> (2 مورد)" in text and "مجموع برداشت: <b>30,000 تومان</b> (1 مورد)" in text
    assert "+90,000 تومان" in text and "-30,000 تومان" in text and topup_invoice.code in text
    await admin.click(texts.BTN_FT_OUT)
    text = admin.screen(ADMIN).text
    assert "-30,000" in text and "+90,000" not in text
    await admin.click_data(AdminListCB(what="tx", id=7102))
    text = admin.screen(ADMIN).text
    assert "Mina" in text and "+5,000 تومان" in text and "+90,000" not in text
    # open the related invoice from the ledger and come back to the ledger
    await admin.click_data(AdminListCB(what="tx"))
    await admin.click(f"+90,000 · {topup_invoice.code}")
    assert topup_invoice.code in admin.screen(ADMIN).text
    await admin.click(texts.BTN_ADM_BACK_LIST)
    assert "تراکنش‌های کیف پول" in admin.screen(ADMIN).text


def test_browse_context_roundtrip_fits_callback_limit():
    ctx = BrowseCtx.invoices("cancelled.purchase", 12345678901, 999)
    assert BrowseCtx.from_src(ctx.src()) == ctx
    assert BrowseCtx.parse(ctx.token(), ctx.page) == ctx
    assert len(ReceiptCB(id=99_999_999, action="noreason", src=ctx.src()).pack().encode()) <= 64
    assert len(AdminListCB(what="invoice", id=99_999_999, f=ctx.token(), page=999).pack().encode()) <= 64
    assert BrowseCtx.invoices("hack.x", -5, -1) == BrowseCtx()


async def test_invoice_card_unknown_id(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminListCB(what="invoice", id=424242))
    assert texts.INVOICE_NOT_FOUND in admin.alerts()


async def test_admin_user_rows_untouched(admin, session):
    """Viewing data never changes balances."""
    await _seed_invoices(session)
    await _payments(admin)
    await admin.click(texts.BTN_ADM_ALL_INVOICES)
    assert (await session.get(User, 7001, populate_existing=True)).balance == 0


async def test_nowpayments_key_is_checked_before_saving(admin, app, session, monkeypatch):
    from aiohttp.test_utils import TestServer

    from app.services.payments import nowpayments
    from tests.test_payments_helpers import FakeNowPayments

    fake = FakeNowPayments()
    server = TestServer(fake.app())
    await server.start_server()
    monkeypatch.setattr(nowpayments, "BASE_URL_OVERRIDE", str(server.make_url("")).rstrip("/"))
    try:
        await _payments(admin)
        await admin.click(texts.BTN_ADM_NOWPAYMENTS)
        await admin.click(texts.BTN_NP_KEY)
        await admin.send("WRONG12-WRONG34-WRONG56-WRONG78")  # e.g. the IPN secret pasted by mistake
        assert "این کلید را نپذیرفت" in admin.screen(ADMIN).text and "INVALID_API_KEY" in admin.screen(ADMIN).text
        assert await app.settings.get(K.NOWPAYMENTS_API_KEY) is None
        await admin.send("NP-KEY-0123456789ABCDEF")
        assert texts.API_KEY_VERIFIED in admin.screen(ADMIN).text
        assert await app.settings.get(K.NOWPAYMENTS_API_KEY) == "NP-KEY-0123456789ABCDEF"
    finally:
        await server.close()


async def test_manual_confirm_stuck_online_invoice(admin, session):
    """An online (CubePay) invoice stays pending when the bank SMS never arrives; the admin confirms it by
    hand from «پرداخت‌های آنلاین معلق» and the amount lands in the user's wallet."""
    await make_user(session, 6100, full_name="Kaveh")
    invoice = await make_invoice(session, 6100, amount=250_000, method=PaymentMethod.CUBEPAY,
                                 status=InvoiceStatus.PENDING)
    await _payments(admin)
    await admin.click(texts.BTN_ADM_GATEWAY_PENDING)
    assert "پرداخت‌های آنلاین معلق" in admin.screen(ADMIN).text and "Kaveh" in " ".join(admin.screen(ADMIN).labels())
    await admin.click("Kaveh")
    assert invoice.code in admin.screen(ADMIN).text and texts.BTN_APPROVE in admin.screen(ADMIN).labels()
    await admin.click(texts.BTN_APPROVE)
    assert await balance(session, 6100) == 250_000
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.PAID
    await admin.click(texts.BTN_ADM_BACK_PAYMENTS)
    assert texts.GATEWAY_PENDING_EMPTY in admin.screen(ADMIN).text


async def test_manual_reject_stuck_online_invoice(admin, session):
    await make_user(session, 6101, full_name="Nima")
    invoice = await make_invoice(session, 6101, amount=250_000, method=PaymentMethod.CUBEPAY,
                                 status=InvoiceStatus.PENDING)
    await _payments(admin)
    await admin.click(texts.BTN_ADM_GATEWAY_PENDING)
    await admin.click("Nima")
    await admin.click(texts.BTN_REJECT)
    await admin.send("واریزی تایید نشد")
    assert await balance(session, 6101) == 0
    assert (await reload(session, Invoice, invoice.id)).status == InvoiceStatus.REJECTED
