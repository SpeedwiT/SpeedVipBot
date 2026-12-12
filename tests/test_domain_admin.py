"""Domain feature: admin section (TLD CRUD FSM, lists, manual status/NS, support group, sales toggle)."""

from __future__ import annotations

from aiogram.methods import SendMessage
from sqlalchemy import select

from app.db.enums import DomainStatus, ServiceStatus
from app.db.models import DomainTld
from app.keyboards.common import AdminCB
from app.keyboards.domain import ORIGIN_ALL, AdDomCB, AdTldCB
from app.services.settings import K
from app.texts import common
from app.texts import domain as texts
from tests.factories import make_user
from tests.tg import TEXT_METHODS, msg_text
from tests.test_domain_support import (  # noqa: F401
    balance,
    domain_services,
    fake_whois,
    load,
    make_domain,
    make_tld,
    place_order,
)

GROUP = -100777


async def tlds(session) -> list[DomainTld]:
    session.expire_all()
    return list((await session.execute(select(DomainTld).order_by(DomainTld.id))).scalars())


async def test_regular_user_cannot_open_admin_section(tg, session):
    await make_tld(session)
    await tg.send("/start")
    await tg.click_data(AdminCB(section="domains"))
    await tg.click_data(AdTldCB(action="delok", id=1))
    assert len(await tlds(session)) == 1
    assert all("مدیریت دامنه‌ها" not in t for t in tg.texts())


async def test_tld_crud_fsm(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="domains"))
    home = admin.screen()
    assert "مدیریت دامنه‌ها" in home.text and common.BTN_BACK in home.labels()
    await admin.click(texts.BTN_ADM_TLDS)
    assert "هنوز هیچ پسوندی" in admin.screen().text
    await admin.click(texts.BTN_ADM_TLD_ADD)
    assert "مرحله 1 از 3" in admin.screen().text and admin.screen().labels() == [common.BTN_CANCEL]
    await admin.send("c")
    assert "معتبر نیست" in admin.screen().text and "مرحله 1 از 3" in admin.screen().text
    await admin.send(".COM")
    assert "مرحله 2 از 3" in admin.screen().text and ".com" in admin.screen().text
    await admin.send("abc")
    assert texts.PRICE_INVALID in admin.screen().text and "مرحله 2 از 3" in admin.screen().text
    await admin.send("0")
    assert texts.PRICE_INVALID in admin.screen().text
    await admin.send("۴۵۰,۰۰۰")
    assert "مرحله 3 از 3" in admin.screen().text
    await admin.send("500000")
    confirm = admin.screen()
    assert "450,000 تومان" in confirm.text and "500,000 تومان" in confirm.text
    assert confirm.find(texts.BTN_ADM_SAVE).style == "success" and confirm.find(common.BTN_CANCEL).style == "danger"
    await admin.click(texts.BTN_ADM_SAVE)
    assert "با موفقیت اضافه شد" in admin.screen().text
    [row] = await tlds(session)
    assert (row.tld, row.register_price, row.renew_price, row.is_active) == ("com", 450_000, 500_000, True)

    # duplicate is refused at step 1
    await admin.click(common.BTN_BACK)
    await admin.click(texts.BTN_ADM_TLD_ADD)
    await admin.send("com")
    assert "قبلاً تعریف شده" in admin.screen().text
    await admin.click(common.BTN_CANCEL)  # cancel leaves the form
    await admin.send("ir")  # no longer handled by the form
    assert len(await tlds(session)) == 1
    assert common.BTN_ADMIN in admin.screen().labels()  # the stray text just showed the main menu

    # edit / toggle / delete
    await admin.click_data(AdTldCB(action="list"))
    await admin.click(".com")
    await admin.click(texts.BTN_ADM_TLD_REGISTER)
    await admin.send("-5")
    assert texts.PRICE_INVALID in admin.screen().text
    await admin.send("470000")
    assert texts.TLD_UPDATED in admin.screen().text and "470,000" in admin.screen().text
    await admin.click(texts.BTN_ADM_TLD_RENEW)
    await admin.send("480,000")
    await admin.click(texts.BTN_ADM_TLD_NAME)
    await admin.send("co.ir")
    [row] = await tlds(session)
    assert (row.tld, row.register_price, row.renew_price) == ("co.ir", 470_000, 480_000)
    await admin.click(texts.BTN_ADM_TLD_DISABLE)
    assert texts.TLD_DISABLED in admin.screen().text and texts.BTN_ADM_TLD_ENABLE in admin.screen().labels()
    [row] = await tlds(session)
    assert row.is_active is False
    row_id = row.id
    await admin.click(texts.BTN_ADM_TLD_DELETE)
    assert "مطمئن" in admin.screen().text
    await admin.click(texts.BTN_ADM_DELETE_CONFIRM)
    assert "حذف شد" in admin.screen().text
    assert await tlds(session) == []
    await admin.click_data(AdTldCB(action="view", id=row_id))
    assert common.NOT_FOUND in admin.alerts()


async def test_tld_rename_conflict_and_delete_warning(admin, session):
    com = await make_tld(session, "com")
    await make_tld(session, "net")
    await make_user(session, 5001)
    await make_domain(session, 5001, "active.com")
    await admin.click_data(AdTldCB(action="edit", id=com.id, arg=1))
    await admin.send("net")
    assert "قبلاً تعریف شده" in admin.screen().text
    await admin.click_data(AdTldCB(action="del", id=com.id))
    assert "1 دامنه‌ی فعال" in admin.screen().text


async def test_admin_lists_detail_status_and_manual_ns(admin, tg, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=1_000_000)
    await place_order(tg, "free.com")
    [service] = await domain_services(session)
    sid = service.id
    review = await make_domain(
        session, tg.user_id, "review.com", status=DomainStatus.NS_REVIEW, requested=["ns1.r.com", "ns2.r.com"]
    )
    rid = review.id

    await admin.click_data(AdminCB(section="domains"))
    labels = admin.screen().labels()
    assert any("سفارش‌های در انتظار" in label and "(1)" in label for label in labels)
    assert any("بررسی نیم‌سرورها" in label and "(1)" in label for label in labels)
    await admin.click("سفارش‌های در انتظار")
    assert "1 سفارش" in admin.screen().text
    await admin.click("free.com")
    detail = admin.screen()
    assert "free.com" in detail.text and "Ali" in detail.text and texts.BTN_ADM_APPROVE_ORDER in detail.labels()
    await admin.click(common.BTN_BACK)
    assert "سفارش‌های در انتظار ثبت" in admin.screen().text
    await admin.click(common.BTN_BACK)
    await admin.click("بررسی نیم‌سرورها")
    await admin.click("review.com")
    assert "ns1.r.com" in admin.screen().text and texts.BTN_ADM_APPROVE_NS in admin.screen().labels()
    await admin.click(texts.BTN_ADM_REJECT_NS)
    await admin.send("نیم‌سرور پاسخ نمی‌دهد")
    _, order = await load(session, rid)
    assert order.status == DomainStatus.AWAITING_NS.value and order.requested_nameservers == []
    assert order.admin_note == "نیم‌سرور پاسخ نمی‌دهد"
    user_note = tg.screen()
    assert "رد شد" in user_note.text and texts.BTN_RESUBMIT_NS in user_note.labels()

    # all domains + search
    await admin.click_data(AdDomCB(action="all"))
    assert "تعداد کل: 2" in admin.screen().text
    await admin.click(texts.BTN_ADM_SEARCH)
    await admin.send("nothing-here")
    assert "یافت نشد" in admin.screen().text
    await admin.send("FREE")
    assert any("free.com" in label for label in admin.screen().labels())
    await admin.send(str(tg.user_id))
    assert len([label for label in admin.screen().labels() if ".com" in label]) == 2

    # manual status change (no money moves) and manual NS edit
    await admin.click_data(AdDomCB(action="view", id=sid, arg=ORIGIN_ALL))
    await admin.click(texts.BTN_ADM_EDIT_NS)
    assert texts.ADMIN_NS_NOT_ALLOWED in admin.alerts()  # not approved yet
    await admin.click(texts.BTN_ADM_SET_STATUS)
    labels = admin.screen().labels()
    assert texts.BTN_ADM_STATUS_AWAITING_ADMIN not in labels and texts.BTN_ADM_STATUS_NS_REVIEW not in labels
    await admin.click(texts.BTN_ADM_STATUS_ACTIVE)
    service, order = await load(session, sid)
    assert order.status == DomainStatus.ACTIVE.value and service.status == ServiceStatus.ACTIVE.value
    assert service.expires_at is not None
    assert any("وضعیت دامنه تغییر کرد" in t for t in tg.texts())
    await admin.click(texts.BTN_ADM_EDIT_NS)
    await admin.send("ns1.example.org")
    await admin.send("ns1.example.org")
    assert "قبلاً وارد کرده‌اید" in admin.screen().text
    await admin.send("ns2.example.org")
    await admin.click(texts.BTN_NS_DONE)
    await admin.click(texts.BTN_ADM_SAVE)
    assert texts.ADMIN_NS_SAVED in admin.screen().text
    _, order = await load(session, sid)
    assert order.nameservers == ["ns1.example.org", "ns2.example.org"]
    assert any("نیم‌سرورهای دامنه به‌روزرسانی شد" in t for t in tg.texts())
    await admin.click(texts.BTN_ADM_SET_STATUS)
    await admin.click(texts.BTN_ADM_STATUS_REJECTED)
    service, order = await load(session, sid)
    assert service.status == ServiceStatus.CANCELLED.value and order.status == DomainStatus.REJECTED.value
    assert await balance(session, tg.user_id) == 600_000  # a manual cancel never refunds

    # admin WHOIS
    await admin.click(texts.BTN_WHOIS)
    assert "استعلام WHOIS" in admin.screen().text and "آزاد" in admin.screen().text


async def test_actions_from_support_group(tg, admin, app, session, fake_whois):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=400_000)
    await place_order(tg, "free.com")
    [service] = await domain_services(session)
    sid = service.id
    assert any("free.com" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=GROUP))
    await admin.click(texts.BTN_ADM_REJECT, chat_id=GROUP)
    await admin.send("در دسترس نیست", chat_id=GROUP)
    assert "رد شد" in admin.screen(GROUP).text
    service, order = await load(session, sid)
    assert order.status == DomainStatus.REJECTED.value
    assert await balance(session, tg.user_id) == 400_000


async def test_sales_toggle(admin, tg, app, session):
    await make_tld(session)
    await admin.click_data(AdminCB(section="domains"))
    await admin.click(texts.BTN_ADM_SALES_OFF)
    assert await app.settings.get(K.DOMAIN_ENABLED) is False
    assert texts.BTN_ADM_SALES_ON in admin.screen().labels()
    await tg.send("/start")
    assert common.BTN_BUY_DOMAIN not in tg.screen().labels()
    await admin.click(texts.BTN_ADM_SALES_ON)
    assert await app.settings.get(K.DOMAIN_ENABLED) is True
