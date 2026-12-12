"""Domain feature: user flows (search, purchase, admin approval/rejection, nameservers, renewal, guards)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage
from sqlalchemy import select

from app.db.enums import DomainStatus, InvoiceKind, InvoiceStatus, ServiceStatus
from app.db.models import DiscountCode, Invoice
from app.keyboards.common import MenuCB, ServiceCB
from app.keyboards.domain import ORIGIN_MENU, AdDomCB, DomCB, DomSvcCB
from app.services import domains
from app.services.settings import K
from app.texts import common
from app.texts import domain as texts
from tests.factories import make_user
from tests.test_domain_support import (  # noqa: F401
    balance,
    domain_services,
    fake_whois,
    invoice_count,
    load,
    make_domain,
    make_tld,
    open_search,
    place_order,
)

from tests.tg import TEXT_METHODS, msg_text

ADMIN = 1000


def admin_texts(tg, chat_id: int = ADMIN) -> list[str]:
    return [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=chat_id)]


# ------------------------------------------------------------------------------------------ browsing


async def test_home_prices_and_empty_lists(tg, session):
    await make_tld(session, "com", 400_000, 450_000)
    await make_tld(session, "ir", 90_000, 95_000)
    await make_tld(session, "net", 500_000, 500_000, active=False)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_DOMAIN)
    screen = tg.screen()
    assert "خرید دامنه" in screen.text and ".com" in screen.text and ".net" not in screen.text
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[texts.BTN_SEARCH] == "success" and styles[texts.BTN_PRICES] == "primary"
    assert styles[common.BTN_BACK] == "danger"
    await tg.click(texts.BTN_PRICES)
    text = tg.screen().text
    assert "<pre>" in text and ".net" not in text
    assert "TLD   REGISTER    RENEW\n.ir     90,000   95,000\n.com   400,000  450,000" in text  # aligned columns
    assert "REGISTER" in text  # renew differs from register: a renew column with a header
    assert text.index(".ir") < text.index(".com")  # cheaper first
    await tg.click(common.BTN_BACK)
    await tg.click(texts.BTN_MY_DOMAINS)
    assert "هنوز هیچ دامنه‌ای" in tg.screen().text
    assert len(tg.texts()) == 1  # one screen, edited in place


async def test_sales_disabled_and_no_tlds(tg, app, session):
    await tg.send("/start")
    await tg.click(common.BTN_BUY_DOMAIN)
    assert "هیچ پسوندی" in tg.screen().text and texts.BTN_SEARCH not in tg.screen().labels()
    await make_tld(session)
    await app.settings.set(K.DOMAIN_ENABLED, False)
    await tg.click_data(MenuCB(action="domain"))
    assert "غیرفعال" in tg.screen().text and texts.BTN_MY_DOMAINS in tg.screen().labels()
    await tg.click_data(DomCB(action="search"))
    assert texts.SALES_DISABLED_ALERT in tg.alerts()
    await tg.click_data(DomCB(action="buy"))
    assert tg.alerts().count(texts.SALES_DISABLED_ALERT) == 2
    assert await domain_services(session) == []


# ------------------------------------------------------------------------------------------ search


async def test_search_validation_and_reasks(tg, session, fake_whois):
    await make_tld(session, "com")
    await make_tld(session, "ir", 90_000, 95_000)
    await open_search(tg)
    assert "example.com" in tg.screen().text and common.BTN_CANCEL in tg.screen().labels()
    for bad, expected in (
        ("free", "پسوند دامنه را هم"),
        ("-bad.com", "معتبر نیست"),
        ("mail.free.com", "زیردامنه"),
        ("free.xyz", "<b>.xyz</b>"),
    ):
        await tg.send(bad)
        screen = tg.screen()
        assert expected in screen.text, bad
        assert "جستجوی دامنه" in screen.text and common.BTN_CANCEL in screen.labels()
    assert fake_whois.queries == []  # invalid input never reaches WHOIS
    await tg.send("https://www.Free.com/some/page")
    screen = tg.screen()
    assert "آزاد است" in screen.text and "free.com" in screen.text
    labels = screen.labels()
    assert any("1 ساله" in label and "400,000" in label for label in labels)
    assert any("3 ساله" in label and "1,200,000" in label for label in labels)
    assert len(tg.texts()) == 1  # "checking" screen replaced by the result


async def test_registered_then_new_search_in_place(tg, session, fake_whois):
    await make_tld(session, "com")
    await open_search(tg)
    await tg.send("taken.com")
    screen = tg.screen()
    assert "قبلاً ثبت شده" in screen.text and "2030-01-15" in screen.text
    assert not any("ساله" in label for label in screen.labels())
    assert texts.BTN_SEARCH_AGAIN in screen.labels()
    await tg.send("free.com")  # typing another name works right away
    assert "آزاد است" in tg.screen().text


async def test_unknown_whois_allows_ordering(tg, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=1_000_000)
    await open_search(tg)
    await tg.send("weird.com")
    assert "مشخص نشد" in tg.screen().text and "پشتیبانی" in tg.screen().text
    await tg.click("1 ساله")
    assert "تایید نشده" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    assert "در انتظار تایید ادمین" in tg.screen().text
    assert any("weird.com" in t and "نامشخص" in t for t in admin_texts(tg))


async def test_idn_domain_via_iana(tg, session, fake_whois):
    await make_tld(session, "ir", 90_000, 95_000)
    await open_search(tg)
    await tg.send("دامنه.ir")
    text = tg.screen().text
    assert "آزاد است" in text and "xn--mgbp1eef.ir" in text and "دامنه.ir" in text
    assert "xn--mgbp1eef.ir" in fake_whois.queries and "ir" in fake_whois.queries


async def test_whois_timeout_is_unknown(tg, session, fake_whois):
    await make_tld(session, "com")
    await open_search(tg)
    await tg.send("slow.com")
    assert "مشخص نشد" in tg.screen().text


# ------------------------------------------------------------------------------------------ purchase


async def test_purchase_approve_nameservers_full_flow(tg, admin, session, fake_whois, app):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=1_000_000)
    await place_order(tg, "free.com", years=2)
    screen = tg.screen()
    assert "در انتظار تایید ادمین" in screen.text and "TXN-" in screen.text and "800,000" in screen.text
    assert await balance(session, tg.user_id) == 200_000
    [service] = await domain_services(session)
    service, order = await load(session, service.id)
    assert service.status == ServiceStatus.PENDING.value and service.title == "free.com"
    assert order.status == DomainStatus.AWAITING_ADMIN.value and order.years == 2
    invoice = (await session.execute(select(Invoice).where(Invoice.service_id == service.id))).scalar_one()
    assert invoice.kind == InvoiceKind.PURCHASE.value and invoice.amount == 800_000
    assert invoice.gateway_data["whois"] == "available"

    note = admin.screen()
    assert "سفارش جدید ثبت دامنه" in note.text and "free.com" in note.text and "آزاد" in note.text
    assert texts.BTN_ADM_APPROVE_ORDER in note.labels() and texts.BTN_ADM_REJECT in note.labels()
    await admin.click(texts.BTN_ADM_APPROVE_ORDER)
    assert "تایید شد" in admin.screen().text
    service, order = await load(session, service.id)
    assert order.status == DomainStatus.AWAITING_NS.value and service.status == ServiceStatus.ACTIVE.value
    days = (service.expires_at - datetime.now(timezone.utc)).days
    assert 728 <= days <= 730

    assert "دامنه‌ی شما ثبت شد" in tg.screen().text
    await tg.click(texts.BTN_SET_NS)
    assert "مرحله 1 از 4" in tg.screen().text
    assert tg.screen().labels() == [common.BTN_CANCEL]
    await tg.send("not a host")
    assert "معتبر نیست" in tg.screen().text and "مرحله 1 از 4" in tg.screen().text
    await tg.send("1.2.3.4")
    assert "آدرس IP" in tg.screen().text
    await tg.send("NS1.Cloudflare.com.")
    assert "مرحله 2 از 4" in tg.screen().text and "ns1.cloudflare.com" in tg.screen().text
    await tg.send("ns1.cloudflare.com")
    assert "قبلاً وارد کرده‌اید" in tg.screen().text
    await tg.send("ns2.cloudflare.com")
    assert "مرحله 3 از 4" in tg.screen().text and texts.BTN_NS_DONE in tg.screen().labels()
    await tg.click(texts.BTN_NS_DONE)
    assert "تایید نیم‌سرورها" in tg.screen().text
    await tg.click(texts.BTN_NS_SUBMIT)
    assert texts.NS_SUBMITTED in tg.screen().text
    service, order = await load(session, service.id)
    assert order.status == DomainStatus.NS_REVIEW.value
    assert order.requested_nameservers == ["ns1.cloudflare.com", "ns2.cloudflare.com"]

    note = admin.screen()
    assert "درخواست تغییر نیم‌سرور" in note.text and "ns2.cloudflare.com" in note.text
    await admin.click(texts.BTN_ADM_APPROVE_NS)
    service, order = await load(session, service.id)
    assert order.status == DomainStatus.ACTIVE.value and order.requested_nameservers == []
    assert order.nameservers == ["ns1.cloudflare.com", "ns2.cloudflare.com"]
    assert "نیم‌سرورهای دامنه تنظیم شد" in tg.screen().text
    await tg.click(texts.BTN_VIEW_DOMAIN)
    view = tg.screen()
    assert "✅ فعال" in view.text and "ns1.cloudflare.com" in view.text
    assert texts.BTN_SET_NS in view.labels() and texts.BTN_RENEW in view.labels()


async def test_four_nameservers_go_straight_to_confirm(tg, session):
    await make_user(session, tg.user_id)
    service = await make_domain(session, tg.user_id, status=DomainStatus.AWAITING_NS)
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="ns"))
    for i in range(1, 5):
        await tg.send(f"ns{i}.host.net")
    assert "تایید نیم‌سرورها" in tg.screen().text and "ns4.host.net" in tg.screen().text
    await tg.click(common.BTN_CANCEL)
    assert "مدیریت دامنه" in tg.screen().text
    _, order = await load(session, service.id)
    assert order.status == DomainStatus.AWAITING_NS.value and order.requested_nameservers == []


async def test_same_nameservers_refused_and_cancel_request(tg, session):
    await make_user(session, tg.user_id)
    service = await make_domain(session, tg.user_id, nameservers=["ns1.a.com", "ns2.a.com"])
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="ns"))
    await tg.send("ns1.a.com")
    await tg.send("ns2.a.com")
    await tg.click(texts.BTN_NS_DONE)
    await tg.click(texts.BTN_NS_SUBMIT)
    assert texts.NS_SAME in tg.alerts()
    _, order = await load(session, service.id)
    assert order.status == DomainStatus.ACTIVE.value

    service2 = await make_domain(
        session, tg.user_id, "other.com", status=DomainStatus.NS_REVIEW, nameservers=["ns1.a.com", "ns2.a.com"],
        requested=["ns1.b.com", "ns2.b.com"],
    )
    await tg.click_data(ServiceCB(kind="domain", id=service2.id))
    assert "ns1.b.com" in tg.screen().text and texts.BTN_SET_NS not in tg.screen().labels()
    await tg.click(texts.BTN_NS_CANCEL_REQUEST)
    assert texts.NS_REQUEST_CANCELLED in tg.screen().text
    _, order = await load(session, service2.id)
    assert order.status == DomainStatus.ACTIVE.value and order.requested_nameservers == []
    await tg.click_data(ServiceCB(kind="domain", id=service2.id, action="nscancel"))
    assert texts.NS_NOTHING_TO_CANCEL in tg.alerts()


async def test_reject_with_reason_refunds_once(tg, admin, session, fake_whois):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=500_000)
    await place_order(tg, "free.com")
    assert await balance(session, tg.user_id) == 100_000
    [service] = await domain_services(session)
    sid = service.id
    await admin.click(texts.BTN_ADM_REJECT)
    prompt = admin.screen()
    assert "دلیل رد" in prompt.text and common.BTN_SKIP in prompt.labels() and common.BTN_CANCEL in prompt.labels()
    await admin.send("x" * 501)
    assert "حداکثر 500" in admin.screen().text
    await admin.send("این دامنه در رجیستری <قابل ثبت> نیست")
    assert "رد شد" in admin.screen().text and "400,000" in admin.screen().text
    assert await balance(session, tg.user_id) == 500_000
    service, order = await load(session, sid)
    assert service.status == ServiceStatus.CANCELLED.value and order.status == DomainStatus.REJECTED.value
    assert order.admin_note == "این دامنه در رجیستری <قابل ثبت> نیست"
    user_note = tg.screen().text
    assert "رد شد" in user_note and "&lt;قابل ثبت&gt;" in user_note and "400,000" in user_note
    assert await invoice_count(session, InvoiceKind.REFUND) == 1

    # stale buttons / forged callbacks / double clicks never refund twice
    await admin.click_data(AdDomCB(action="no", id=sid, arg=ORIGIN_MENU))
    await admin.click_data(AdDomCB(action="ok", id=sid, arg=ORIGIN_MENU))
    await admin.click_data(AdDomCB(action="rskip", id=sid, arg=ORIGIN_MENU))
    assert texts.ADMIN_HANDLED in admin.alerts()
    assert await balance(session, tg.user_id) == 500_000
    assert await invoice_count(session, InvoiceKind.REFUND) == 1
    # a rejected domain can be ordered again
    await place_order(tg, "free.com")
    assert len(await domain_services(session)) == 2


async def test_reject_skip_reason(tg, admin, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=400_000)
    await place_order(tg, "free.com")
    await admin.click(texts.BTN_ADM_REJECT)
    await admin.click(common.BTN_SKIP)
    assert await balance(session, tg.user_id) == 400_000
    assert "دلیل" not in tg.screen().text and "رد شد" in tg.screen().text


async def test_two_admins_and_reject_race(tg, admin, session, app, fake_whois):
    from app.db.models import Admin

    session.add(Admin(user_id=1001, added_by=ADMIN))
    await session.commit()
    app.invalidate_admins()
    admin2 = tg.as_user(1001, first_name="Second")
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=400_000)
    await place_order(tg, "free.com")
    [service] = await domain_services(session)
    sid = service.id
    assert texts.BTN_ADM_APPROVE_ORDER in admin2.screen().labels()

    await admin.click(texts.BTN_ADM_REJECT)  # admin 1 starts typing a reason...
    await admin2.click(texts.BTN_ADM_APPROVE_ORDER)  # ...admin 2 approves meanwhile
    await admin.send("ظرفیت تکمیل است")
    assert texts.ADMIN_HANDLED in admin.screen().text
    service, order = await load(session, sid)
    assert service.status == ServiceStatus.ACTIVE.value and order.status == DomainStatus.AWAITING_NS.value
    assert await balance(session, tg.user_id) == 0
    await admin2.click_data(AdDomCB(action="ok", id=sid, arg=ORIGIN_MENU))
    assert texts.ADMIN_HANDLED in admin2.alerts()
    approvals = [t for t in tg.texts() if "دامنه‌ی شما ثبت شد" in t]
    assert len(approvals) == 1


async def test_duplicate_orders_guard(tg, session, fake_whois, app):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=2_000_000)
    other = tg.as_user(5002, first_name="Reza")
    await make_user(session, 5002, balance=2_000_000)
    await place_order(tg, "free.com")
    await open_search(other)
    await other.send("FREE.com")
    assert "قابل سفارش نیست" in other.screen().text
    await open_search(tg)
    await tg.send("free.com")
    assert "قبلاً سفارش داده‌اید" in tg.screen().text and texts.BTN_VIEW_DOMAIN in tg.screen().labels()
    # the service layer refuses too (e.g. a stale offer screen)
    import pytest

    with pytest.raises(domains.DomainStateError) as err:
        await domains.create_order(session, app, user_id=5002, domain="free.com", years=1)
    assert err.value.reason == "duplicate"
    await session.rollback()
    assert await balance(session, 5002) == 2_000_000


async def test_double_click_buy_charges_once(tg, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=2_000_000)
    await open_search(tg)
    await tg.send("free.com")
    await tg.click("1 ساله")
    screen = tg.screen()
    button = screen.find(texts.BTN_PAY)
    await asyncio.gather(
        tg.click_data(button.callback_data, message=screen), tg.click_data(button.callback_data, message=screen)
    )
    assert len(await domain_services(session)) == 1
    assert await balance(session, tg.user_id) == 1_600_000
    assert await invoice_count(session, InvoiceKind.PURCHASE) == 1


async def test_insufficient_balance_leaves_nothing(tg, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, tg.user_id, balance=100_000)
    await place_order(tg, "free.com")
    screen = tg.screen()
    assert "موجودی کیف پول کافی نیست" in screen.text and "300,000" in screen.text
    assert common.BTN_TOPUP_MISSING in screen.labels()
    assert await domain_services(session) == []
    assert await invoice_count(session, InvoiceKind.PURCHASE) == 0
    assert await balance(session, tg.user_id) == 100_000
    await tg.click(common.BTN_BACK)  # back to the order details
    assert "جزئیات سفارش دامنه" in tg.screen().text


async def test_discount_code(tg, session, fake_whois):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=1_000_000)
    session.add(DiscountCode(code="DOM10", percent=10, kind="domain"))
    session.add(DiscountCode(code="VPN50", percent=50, kind="vpn"))
    await session.commit()
    await open_search(tg)
    await tg.send("free.com")
    await tg.click("1 ساله")
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("WRONG")
    assert common.DISCOUNT_ERRORS["not_found"] in tg.screen().text and common.BTN_CANCEL in tg.screen().labels()
    await tg.send("vpn50")
    assert common.DISCOUNT_ERRORS["not_applicable"] in tg.screen().text
    await tg.send("dom10")
    text = tg.screen().text
    assert "DOM10" in text and "360,000" in text and "40,000" in text
    await tg.click(texts.BTN_PAY)
    assert await balance(session, tg.user_id) == 640_000
    invoice = (await session.execute(select(Invoice).where(Invoice.kind == "purchase"))).scalar_one()
    assert invoice.amount == 360_000 and invoice.original_amount == 400_000


async def test_referral_commission_message(tg, session, fake_whois):
    await make_tld(session, "com")
    await make_user(session, 4242, full_name="Inviter")
    await make_user(session, tg.user_id, balance=1_000_000, referred_by=4242)
    await place_order(tg, "free.com")
    assert any("پورسانت" in t for t in tg.texts(4242))


async def test_expired_offer_session(tg, session):
    await make_tld(session)
    await tg.send("/start")
    await tg.click_data(DomCB(action="buy"))
    assert texts.SESSION_EXPIRED in tg.alerts()
    await tg.click_data(DomCB(action="years", arg=7))
    assert tg.alerts().count(texts.SESSION_EXPIRED) == 2


# ------------------------------------------------------------------------------------------ ownership


async def test_foreign_domain_is_refused(tg, session):
    await make_user(session, tg.user_id, balance=5_000_000)
    owner = 5002
    await make_user(session, owner, balance=5_000_000)
    await make_tld(session, "com")
    service = await make_domain(session, owner, "theirs.com", status=DomainStatus.NS_REVIEW, requested=["a.b.com", "c.d.com"])
    expires, sid = service.expires_at, service.id
    await tg.send("/start")
    for action in ("view", "ns", "renew", "whois", "nscancel"):
        await tg.click_data(ServiceCB(kind="domain", id=service.id, action=action))
    token = domains.expiry_token(service)
    for cb in (
        DomSvcCB(id=service.id, action="rpay", arg=1, tok=token),
        DomSvcCB(id=service.id, action="ry", arg=1),
        DomSvcCB(id=service.id, action="rdisc", arg=1),
        DomSvcCB(id=service.id, action="nssend"),
    ):
        await tg.click_data(cb)
    assert tg.alerts().count(common.NOT_ALLOWED) == 9
    assert all("theirs.com" not in t for t in tg.texts())
    service, order = await load(session, sid)
    assert service.expires_at == expires and order.status == DomainStatus.NS_REVIEW.value
    assert await balance(session, tg.user_id) == 5_000_000
    assert await balance(session, owner) == 5_000_000
    await tg.click_data(ServiceCB(kind="domain", id=999999))
    assert common.NOT_FOUND in tg.alerts()


async def test_my_domains_list_and_whois_view(tg, session, fake_whois):
    await make_user(session, tg.user_id)
    service = await make_domain(session, tg.user_id, "taken.com", nameservers=["ns1.taken.com", "ns2.taken.com"])
    await make_domain(session, tg.user_id, "gone.com", status=DomainStatus.REJECTED, service_status=ServiceStatus.CANCELLED)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_DOMAIN)
    await tg.click(texts.BTN_MY_DOMAINS)
    labels = tg.screen().labels()
    assert any("taken.com" in label for label in labels) and not any("gone.com" in label for label in labels)
    await tg.click("taken.com")
    assert "مدیریت دامنه" in tg.screen().text and "روز مانده" in tg.screen().text
    await tg.click(texts.BTN_WHOIS)
    text = tg.screen().text
    assert "استعلام WHOIS" in text and "ثبت شده" in text and "2030-01-15" in text and "<pre>" in text
    await tg.click(common.BTN_BACK)
    assert "مدیریت دامنه" in tg.screen().text
    await tg.click(common.BTN_BACK)
    assert "دامنه‌های من" in tg.screen().text
    assert service.id


# ------------------------------------------------------------------------------------------ renewal


async def test_renew_with_double_click_protection(tg, admin, session):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=1_000_000)
    old = datetime.now(timezone.utc) + timedelta(days=2)
    service = await make_domain(session, tg.user_id, "mine.com", expires_at=old, reminders=[3, 1])
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="renew"))
    screen = tg.screen()
    assert "تمدید دامنه" in screen.text and "450,000" in screen.text
    await tg.click("2 ساله")
    details = tg.screen()
    assert "900,000" in details.text and common.BTN_DISCOUNT in details.labels()
    pay = details.find(texts.BTN_PAY_RENEW)
    sid = service.id
    await tg.click(texts.BTN_PAY_RENEW)
    assert "با موفقیت تمدید شد" in tg.screen().text
    assert await balance(session, tg.user_id) == 100_000
    service, _ = await load(session, sid)
    assert abs((service.expires_at - (old + timedelta(days=730))).total_seconds()) < 2
    assert service.reminders_sent == []
    renewal = (await session.execute(select(Invoice).where(Invoice.kind == "renewal"))).scalar_one()
    assert renewal.service_id == service.id and renewal.amount == 900_000 and renewal.status == InvoiceStatus.PAID.value
    assert any("لطفاً در رجیسترار تمدید کنید" in t for t in admin_texts(tg))
    # the same (stale) pay button again: refused, nothing charged
    await tg.click_data(pay.callback_data, message=details)
    assert texts.RENEW_CHANGED in tg.alerts()
    assert await balance(session, tg.user_id) == 100_000
    assert await invoice_count(session, InvoiceKind.RENEWAL) == 1


async def test_renew_expired_grace_and_too_late(tg, session):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=1_000_000)
    now = datetime.now(timezone.utc)
    recent = await make_domain(session, tg.user_id, "recent.com", service_status=ServiceStatus.EXPIRED, expires_at=now - timedelta(days=5))
    old = await make_domain(session, tg.user_id, "old.com", service_status=ServiceStatus.EXPIRED, expires_at=now - timedelta(days=40))
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="domain", id=old.id, action="renew"))
    assert texts.RENEW_TOO_LATE.format(days=domains.RENEW_GRACE_DAYS) in tg.alerts()
    await tg.click_data(ServiceCB(kind="domain", id=recent.id, action="renew"))
    await tg.click("1 ساله")
    await tg.click(texts.BTN_PAY_RENEW)
    service, _ = await load(session, recent.id)
    assert service.status == ServiceStatus.ACTIVE.value and service.expires_at > now + timedelta(days=350)
    assert await balance(session, tg.user_id) == 550_000


async def test_renew_insufficient_and_discount(tg, session):
    await make_tld(session, "com", 400_000, 450_000)
    await make_user(session, tg.user_id, balance=420_000)
    session.add(DiscountCode(code="RENEW10", percent=10, kind="domain"))
    await session.commit()
    service = await make_domain(session, tg.user_id, "mine.com")
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="renew"))
    await tg.click("1 ساله")
    await tg.click(texts.BTN_PAY_RENEW)
    assert "موجودی کیف پول کافی نیست" in tg.screen().text
    assert await invoice_count(session, InvoiceKind.RENEWAL) == 0
    await tg.click(common.BTN_BACK)
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("nope")
    assert common.DISCOUNT_ERRORS["not_found"] in tg.screen().text
    await tg.send("renew10")
    assert "405,000" in tg.screen().text
    await tg.click(texts.BTN_PAY_RENEW)
    assert "با موفقیت تمدید شد" in tg.screen().text
    assert await balance(session, tg.user_id) == 15_000


async def test_cannot_renew_pending_order(tg, session):
    await make_tld(session)
    await make_user(session, tg.user_id)
    service = await make_domain(session, tg.user_id, status=DomainStatus.AWAITING_ADMIN, service_status=ServiceStatus.PENDING)
    await tg.click_data(ServiceCB(kind="domain", id=service.id))
    assert texts.BTN_RENEW not in tg.screen().labels() and texts.BTN_SET_NS not in tg.screen().labels()
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="renew"))
    await tg.click_data(ServiceCB(kind="domain", id=service.id, action="ns"))
    assert texts.RENEW_NOT_ALLOWED in tg.alerts() and texts.NS_NOT_ALLOWED in tg.alerts()


def test_price_table_without_renew_column_when_prices_match():
    from types import SimpleNamespace

    from app.handlers.user.domain import price_table

    tlds = [SimpleNamespace(tld="tr", register_price=850_000, renew_price=850_000),
            SimpleNamespace(tld="website", register_price=1_350_000, renew_price=1_350_000)]
    assert price_table(tlds, split=False) == ".tr         850,000\n.website  1,350,000"
