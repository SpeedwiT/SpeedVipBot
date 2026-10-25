"""Admin discount codes and referral settings."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind
from app.db.models import DiscountCode
from app.keyboards.common import AdminCB
from app.keyboards.wallet import DiscountAdminCB
from app.services import purchase
from app.services.settings import K
from app.texts import common
from app.texts import wallet as texts
from tests.factories import make_user
from tests.test_payments_helpers import make_invoice

ADMIN = 1000


async def _codes(session) -> list[DiscountCode]:
    query = select(DiscountCode).order_by(DiscountCode.id).execution_options(populate_existing=True)
    return list((await session.execute(query)).scalars().all())


async def _discounts(admin) -> None:
    await admin.send("/start")
    await admin.click_data(AdminCB(section="discounts"))


async def test_create_percent_code_used_by_quote_price(admin, session):
    await _discounts(admin)
    assert "هنوز هیچ کد تخفیفی" in admin.screen(ADMIN).text
    await admin.click(texts.BTN_DSC_CREATE)
    await admin.send("ab")
    assert texts.DSC_BAD_CODE in admin.screen(ADMIN).text
    await admin.send_photo("x")
    assert common.SEND_TEXT in admin.screen(ADMIN).text
    await admin.send("spring-1405")
    assert "SPRING-1405" in admin.screen(ADMIN).text
    await admin.send("text instead of a button")
    assert texts.USE_BUTTONS in admin.screen(ADMIN).text
    await admin.click(texts.BTN_DSC_PERCENT)
    await admin.send("150")
    assert texts.DSC_BAD_PERCENT in admin.screen(ADMIN).text
    await admin.send("۲۰")
    await admin.click(texts.BTN_UNLIMITED)  # max uses
    await admin.click(texts.BTN_DSC_ONCE)  # per user
    await admin.click(texts.BTN_DSC_VPN)
    await admin.send("0")
    assert texts.DSC_BAD_DAYS in admin.screen(ADMIN).text
    await admin.send("30")
    confirm = admin.screen(ADMIN)
    assert "SPRING-1405" in confirm.text and "20٪" in confirm.text and "30 روز" in confirm.text and "فقط VPN" in confirm.text
    assert await _codes(session) == []  # nothing saved before confirmation
    await admin.click(texts.BTN_DSC_SAVE)
    (code,) = await _codes(session)
    assert (code.code, code.percent, code.amount, code.kind, code.max_uses, code.per_user_limit) == (
        "SPRING-1405", 20, 0, "vpn", None, 1
    )
    assert code.expires_at is not None
    assert "ساخته شد" in admin.screen(ADMIN).text

    await make_user(session, 5100, balance=0)
    quote = await purchase.quote_price(session, user_id=5100, kind=ProductKind.VPN, base_price=100_000, code="spring-1405")
    assert quote.final_price == 80_000
    with pytest.raises(purchase.DiscountError) as err:
        await purchase.quote_price(session, user_id=5100, kind=ProductKind.VPS, base_price=100_000, code="SPRING-1405")
    assert err.value.reason == "not_applicable"


async def test_create_fixed_code_random_and_limits(admin, session):
    await _discounts(admin)
    await admin.click(texts.BTN_DSC_CREATE)
    await admin.click(texts.BTN_DSC_RANDOM)
    await admin.click(texts.BTN_DSC_FIXED)
    await admin.send("500")
    assert "حداقل" in admin.screen(ADMIN).text
    await admin.send("25,000")
    await admin.send("10")  # max uses
    await admin.send("2")  # per user
    await admin.click(texts.BTN_DSC_ALL)
    await admin.click(texts.BTN_UNLIMITED)  # no expiry
    await admin.click(texts.BTN_DSC_SAVE)
    (code,) = await _codes(session)
    assert len(code.code) == 8 and code.code.isupper()
    assert (code.percent, code.amount, code.kind, code.max_uses, code.per_user_limit, code.expires_at) == (
        0, 25_000, None, 10, 2, None
    )
    await make_user(session, 5101)
    quote = await purchase.quote_price(session, user_id=5101, kind=ProductKind.DOMAIN, base_price=100_000, code=code.code.lower())
    assert quote.discount_amount == 25_000


async def test_duplicate_code_rejected(admin, session):
    session.add(DiscountCode(code="OFF10", percent=10))
    await session.commit()
    await _discounts(admin)
    await admin.click(texts.BTN_DSC_CREATE)
    await admin.send("off10")
    assert "قبلاً ساخته شده" in admin.screen(ADMIN).text
    assert len(await _codes(session)) == 1


async def test_duplicate_at_save_time_keeps_answers(admin, session):
    await _discounts(admin)
    await admin.click(texts.BTN_DSC_CREATE)
    await admin.send("RACE")
    await admin.click(texts.BTN_DSC_PERCENT)
    await admin.send("10")
    await admin.click(texts.BTN_UNLIMITED)
    await admin.click(texts.BTN_UNLIMITED)
    await admin.click(texts.BTN_DSC_ALL)
    await admin.click(texts.BTN_UNLIMITED)
    session.add(DiscountCode(code="RACE", percent=50))  # another admin was faster
    await session.commit()
    await admin.click(texts.BTN_DSC_SAVE)
    assert "قبلاً ساخته شده" in admin.screen(ADMIN).text
    await admin.send("RACE2")
    assert "تایید کد تخفیف" in admin.screen(ADMIN).text  # straight back to the summary
    await admin.click(texts.BTN_DSC_SAVE)
    codes = {c.code: c for c in await _codes(session)}
    assert codes["RACE2"].percent == 10 and codes["RACE2"].per_user_limit == 0


async def test_create_cancel(admin, session):
    await _discounts(admin)
    await admin.click(texts.BTN_DSC_CREATE)
    await admin.send("CANCELME")
    await admin.click(common.BTN_CANCEL)
    assert "کدهای تخفیف" in admin.screen(ADMIN).text
    assert await _codes(session) == []


async def test_discount_list_toggle_delete(admin, session):
    session.add(DiscountCode(code="OFF20", percent=20, max_uses=5, used_count=2))
    await session.commit()
    await _discounts(admin)
    screen = admin.screen(ADMIN)
    assert "تعداد کدها: <b>1</b>" in screen.text
    await admin.click("OFF20")
    assert "2 از 5 بار" in admin.screen(ADMIN).text
    await admin.click(texts.BTN_DSC_DISABLE)
    (code,) = await _codes(session)
    assert code.is_active is False
    await make_user(session, 5102)
    with pytest.raises(purchase.DiscountError):
        await purchase.quote_price(session, user_id=5102, kind=ProductKind.VPN, base_price=1000, code="OFF20")
    await admin.click(texts.BTN_DSC_ENABLE)
    await admin.click(texts.BTN_DSC_DELETE)
    await admin.click(texts.BTN_YES_DELETE)
    assert await _codes(session) == []
    await admin.click_data(DiscountAdminCB(action="view", id=code.id))
    assert common.NOT_FOUND in admin.alerts()


async def test_non_admin_cannot_create_codes(tg, session):
    await tg.send("/start")
    await tg.click_data(DiscountAdminCB(action="new"))
    await tg.send("HACKED")
    assert await _codes(session) == []


# ---------------------------------------------------------------- referral admin


async def test_referral_admin(admin, app, session):
    await make_user(session, 7001, full_name="Inviter", referral_earned=9_000)
    await make_user(session, 7002, referred_by=7001)
    await make_user(session, 7003, referred_by=7001)
    await make_invoice(session, 7001, amount=9_000, kind=InvoiceKind.REFERRAL, method=PaymentMethod.SYSTEM, status=InvoiceStatus.PAID)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="referral"))
    text = admin.screen(ADMIN).text
    assert "کاربران دعوت‌شده: <b>2</b>" in text and "9,000 تومان" in text and "Inviter" in text
    await admin.click(texts.BTN_REF_DISABLE)
    assert await app.settings.get(K.REFERRAL_ENABLED) is False
    await admin.click(texts.BTN_REF_ENABLE)
    assert await app.settings.get(K.REFERRAL_ENABLED) is True
    await admin.click(texts.BTN_REF_PERCENT)
    await admin.send("150")
    assert texts.BAD_REF_PERCENT in admin.screen(ADMIN).text
    await admin.send_photo("x")
    assert common.SEND_TEXT in admin.screen(ADMIN).text
    await admin.send("۱۵٪")
    assert await app.settings.get(K.REFERRAL_PERCENT) == 15
    assert texts.REF_PERCENT_SAVED in admin.screen(ADMIN).text
    await admin.click(texts.BTN_REF_PERCENT)
    await admin.click(common.BTN_CANCEL)
    assert "زیرمجموعه‌گیری" in admin.screen(ADMIN).text
