"""VPS user flows: catalogue, purchase, delivery, server panel, renewal, requests and ownership."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aiogram.methods import SendMessage, SendPhoto
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, ProductKind, RequestStatus, ServiceStatus
from app.db.models import DiscountCode, Invoice, Product, Service, User, VpsRequest
from app.keyboards import vps as kb
from app.keyboards.common import MenuCB, ServiceCB
from app.texts import common
from app.texts import vps as T
from tests.factories import make_category, make_user
from tests.test_vps_common import make_plan, make_server, reload_service
from tests.tg import TEXT_METHODS, msg_text

ADMIN = 1000
OTHER = 6001


async def _open_shop(tg):
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPS)


async def _buy(tg, version: str = "24.04"):
    await _open_shop(tg)
    await tg.click("آلمان")
    await tg.click("2CPU")
    await tg.click(T.BTN_BUY_SERVER)
    await tg.click(version)
    await tg.click(T.BTN_OS_CONFIRM)  # OS details step: confirm the chosen OS
    await tg.click(T.BTN_PAY_ORDER)


# ================================================================================  catalogue


async def test_shop_empty_state(tg):
    await _open_shop(tg)
    screen = tg.screen()
    assert "در حال حاضر سروری برای فروش موجود نیست" in screen.text
    assert T.BTN_MY_SERVERS in screen.labels()
    assert screen.buttons()[-1].style == "danger"


async def test_catalogue_location_plans_and_details(tg, session):
    location, _ = await make_plan(session)
    await make_plan(session, location=location, title="Pro", price=650_000, specs={"cpu": 1, "ram": 1, "disk": 20, "disk_type": "SSD"})
    await make_plan(session, location=location, title="Gone", price=900_000, stock=0)
    empty = await make_category(session, ProductKind.VPS, title="هلند", icon="🇳🇱")  # no plans: hidden
    await make_category(session, ProductKind.VPS, title="غیرفعال", icon="🇫🇷", is_active=False)
    assert empty.id

    await _open_shop(tg)
    home = tg.screen()
    assert "پلن · از" not in home.text  # locations are buttons only; the text stays short
    assert "هلند" not in home.labels() and "غیرفعال" not in " ".join(home.labels())
    assert any("آلمان - فرانکفورت 🇩🇪" == label for label in home.labels())

    await tg.click("آلمان")
    plans = tg.screen()
    assert "3 پلن · از 650,000 تومان" in plans.text and "Starter" not in plans.text  # details only on the buttons
    assert any("ناموجود" in label for label in plans.labels())
    assert all(len(label) <= 32 for label in plans.labels())
    sold_out = plans.find("ناموجود")
    await tg.click_data(sold_out.callback_data, message=plans)
    assert T.PLAN_SOLD_OUT_ALERT in tg.alerts()

    await tg.click("1,300,000")
    card = tg.screen().text
    for expected in ("🇩🇪 آلمان - فرانکفورت", "Hetzner · پرایوت", "2 هسته", "4 گیگابایت", "80 گیگابایت NVMe",
                     "1 Gbps", "IPv6", "KVM", "Ubuntu 22.04 LTS / Ubuntu 24.04 LTS / Ubuntu 26.04 LTS / Windows Server 2022",
                     "30 روز (ماهانه)", "1,300,000 تومان",
                     "تحویل پس از آماده‌سازی توسط تیم فنی"):
        assert expected in card, expected
    labels = tg.screen().labels()
    assert labels == [T.BTN_BUY_SERVER, common.BTN_DISCOUNT, common.BTN_BACK]
    styles = [b.style for b in tg.screen().buttons()]
    assert styles == ["success", "primary", "danger"]


async def test_host_shop_separate_from_vps(tg, session):
    # A VPS plan and a web-hosting plan in the same location.
    location, _ = await make_plan(session, title="VPS-Starter", price=1_300_000)
    await make_plan(
        session,
        location=location,
        title="Host-Eco",
        price=2_000_000,
        specs={
            "ptype": "host", "host_panel": "cPanel", "host_disk": 10, "host_disk_type": "NVMe",
            "host_bandwidth": "نامحدود", "host_domains": "۱۰", "host_databases": "۵", "host_ssl": True,
        },
    )

    # The main menu shows a dedicated "Buy Host" button when host plans exist.
    await tg.send("/start")
    assert common.BTN_BUY_HOST in tg.screen().labels()

    # The VPS shop lists the location (it still has the VPS plan) but NOT the host plan.
    await _open_shop(tg)
    await tg.click("آلمان")
    vps_labels = " ".join(tg.screen().labels())
    assert "cPanel" not in vps_labels  # host plan is hidden from the VPS shop

    # The Buy-Host section lists the host plan with its hosting specs, not the VPS plan.
    await tg.send("/start")
    await tg.click(common.BTN_BUY_HOST)
    host = tg.screen()
    assert "خرید هاست" in host.text and "1 پلن هاست" in host.text
    host_labels = " ".join(host.labels())
    assert "cPanel" in host_labels

    # open the host plan card
    plan_btn = next(b for b in host.buttons() if "cPanel" in b.text)
    await tg.click_data(plan_btn.callback_data, message=host)
    card = tg.screen().text
    for expected in ("🧰 کنترل‌پنل: cPanel", "10 گیگابایت NVMe", "پهنای باند", "دیتابیس: ۵", "گواهی SSL رایگان: بله", "2,000,000 تومان"):
        assert expected in card, expected
    assert T.BTN_BUY_HOST_PLAN in tg.screen().labels()


# ================================================================================  purchase + delivery


async def test_full_purchase_delivery_and_panel(tg, admin, session, mock_session):
    _, plan = await make_plan(session, stock=3)
    await make_user(session, tg.user_id, balance=2_000_000)

    await _buy(tg, "24.04")
    done = tg.screen().text
    assert "سفارش #1 با موفقیت ثبت شد" in done and "TXN-" in done

    service = await reload_service(session, 1)
    assert service.status == ServiceStatus.PENDING.value and service.kind == "vps"
    assert service.vps.os_version == "24.04" and service.vps.specs["cpu"] == 2 and service.vps.specs["location"]
    assert service.price == 1_300_000
    user = await session.get(User, tg.user_id)
    await session.refresh(user)
    assert user.balance == 700_000
    await session.refresh(plan)
    assert plan.stock == 2
    invoice = (await session.execute(select(Invoice))).scalar_one()
    assert invoice.service_id == service.id and invoice.kind == InvoiceKind.PURCHASE.value

    # the panel shows "preparing", no login info yet
    await tg.click(T.BTN_OPEN_PANEL)
    assert "در حال آماده‌سازی" in tg.screen().text and "پسورد" not in tg.screen().text

    # admin got the order with a deliver button
    note = admin.screen_with(T.BTN_DELIVER)
    assert "سفارش جدید سرور مجازی" in note.text and "Ubuntu 24.04 LTS" in note.text
    await admin.click(T.BTN_DELIVER)
    await admin.send("not-an-ip")
    assert T.E_IP in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("178.83.226.52")
    await admin.click(T.BTN_PORT_22)
    await admin.click(T.BTN_USER_ROOT)
    await admin.send("bad pass")  # spaces are refused
    assert "پسورد باید" in admin.screen().text
    requests = await admin.send("Strong_Pass9")
    from aiogram.methods import DeleteMessage

    assert sum(isinstance(r, DeleteMessage) for r in requests) >= 2  # old screen + the secret message
    await admin.click(common.BTN_SKIP)
    summary = admin.screen().text
    assert "بررسی نهایی" in summary and "178.83.226.52" in summary and "<tg-spoiler>Strong_Pass9</tg-spoiler>" in summary
    await admin.click(T.BTN_FORM_CONFIRM)
    assert "تحویل شد" in admin.screen().text

    delivered = [r for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id) if "سرور شما آماده است" in msg_text(r)]
    assert delivered and "<code>178.83.226.52</code>" in msg_text(delivered[0]) and "<code>Strong_Pass9</code>" in msg_text(delivered[0])

    service = await reload_service(session, 1)
    assert service.status == ServiceStatus.ACTIVE.value and service.vps.ip_address == "178.83.226.52"
    assert (service.expires_at - datetime.now(UTC)) > timedelta(days=29)

    await tg.click_data(ServiceCB(kind="vps", id=1))
    panel = tg.screen()
    for expected in ("🖥 <b>سرور #1</b>", "پرایوت · 2 vCPU · 4GB RAM · 80GB NVMe", "✅ فعال", "روز مانده",
                     "<code>178.83.226.52</code>", "<code>root</code>", "<code>Strong_Pass9</code>",
                     "<code>ssh root@178.83.226.52 -p 22</code>", "Ubuntu 24.04 LTS", "تمدید: 1,300,000 تومان / ماهانه"):
        assert expected in panel.text, expected
    labels = panel.labels()
    for expected in (common.BTN_RENEW_SERVICE, T.BTN_MANAGE, T.BTN_HEALTH, T.BTN_REFRESH, common.BTN_BACK):
        assert expected in labels
    copy = panel.find(T.BTN_COPY_PASSWORD)
    assert copy.copy_text.text == "Strong_Pass9"

    # already delivered: a second delivery attempt is refused
    await admin.click_data(kb.AxsCB(action="deliver", id=1))
    assert T.ALREADY_DELIVERED in admin.alerts()


async def test_purchase_with_discount_code(tg, session):
    await make_plan(session)
    await make_user(session, tg.user_id, balance=1_300_000)
    session.add(DiscountCode(code="VPS10", percent=10, kind="vps"))
    session.add(DiscountCode(code="VPN10", percent=10, kind="vpn"))
    await session.commit()
    await _open_shop(tg)
    await tg.click("آلمان")
    await tg.click("2CPU")
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("vpn10")
    assert common.DISCOUNT_ERRORS["not_applicable"] in tg.screen().text
    assert tg.screen().buttons()[-1].style == "danger"
    await tg.send("vps10")
    card = tg.screen().text
    assert "VPS10" in card and "1,170,000 تومان" in card
    await tg.click(T.BTN_BUY_SERVER)
    await tg.click("22.04")
    await tg.click(T.BTN_OS_CONFIRM)
    assert "1,170,000 تومان" in tg.screen().text
    await tg.click(T.BTN_PAY_ORDER)
    user = await session.get(User, tg.user_id)
    await session.refresh(user)
    assert user.balance == 130_000
    service = await reload_service(session, 1)
    assert service.price == 1_170_000 and service.vps.os_version == "22.04"


async def test_insufficient_balance_leaves_nothing(tg, session):
    _, plan = await make_plan(session, stock=1)
    await make_user(session, tg.user_id, balance=100_000)
    await _buy(tg)
    assert "موجودی کیف پول کافی نیست" in tg.screen().text and "1,200,000 تومان" in tg.screen().text
    assert common.BTN_TOPUP_MISSING in tg.screen().labels()
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0
    await session.refresh(plan)
    assert plan.stock == 1


async def test_double_pay_click_charges_once(tg, session):
    await make_plan(session)
    await make_user(session, tg.user_id, balance=5_000_000)
    await _open_shop(tg)
    await tg.click("آلمان")
    await tg.click("2CPU")
    await tg.click(T.BTN_BUY_SERVER)
    await tg.click("24.04")
    await tg.click(T.BTN_OS_CONFIRM)
    pay = tg.screen().find(T.BTN_PAY_ORDER).callback_data
    await tg.click_data(pay)
    await tg.click_data(pay)
    assert T.ORDER_STALE in tg.alerts()
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 1


async def test_last_stock_goes_to_one_buyer(tg, session):
    await make_plan(session, stock=1)
    await make_user(session, tg.user_id, balance=5_000_000)
    await make_user(session, OTHER, balance=5_000_000)
    other = tg.as_user(OTHER)
    for client in (tg, other):
        await _open_shop(client)
        await client.click("آلمان")
        await client.click("2CPU")
        await client.click(T.BTN_BUY_SERVER)
        await client.click("24.04")
        await client.click(T.BTN_OS_CONFIRM)
    await tg.click(T.BTN_PAY_ORDER)
    await other.click(T.BTN_PAY_ORDER)
    assert T.PLAN_SOLD_OUT_ALERT in other.alerts()
    buyer = await session.get(User, OTHER)
    await session.refresh(buyer)
    assert buyer.balance == 5_000_000
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 1


async def test_referrer_gets_commission(tg, session, mock_session):
    await make_plan(session)
    await make_user(session, 4242)
    await make_user(session, tg.user_id, balance=2_000_000, referred_by=4242)
    await _buy(tg)
    texts = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=4242)]
    assert any("پورسانت" in t and "130,000 تومان" in t for t in texts)


async def test_my_servers_list(tg, app, session):
    await make_server(session, app)
    await _open_shop(tg)
    await tg.click(T.BTN_MY_SERVERS)
    assert any("178.83.226.52" in label for label in tg.screen().labels())
    await tg.click("178.83.226.52")
    assert "سرور #1" in tg.screen().text


# ================================================================================  ownership


async def test_other_user_cannot_touch_server(tg, app, session):
    service = await make_server(session, app, password="TopSecret1")
    session.add(VpsRequest(service_id=service.id, user_id=tg.user_id, action="restart", status="pending"))
    await session.commit()
    await make_user(session, OTHER, balance=10_000_000)
    other = tg.as_user(OTHER)
    await other.send("/start")
    forged = [
        ServiceCB(kind="vps", id=service.id),
        ServiceCB(kind="vps", id=service.id, action="renew"),
        kb.XsCB(action="manage", id=service.id),
        kb.XsCB(action="health", id=service.id),
        kb.XsCB(action="refresh", id=service.id),
        kb.XsCB(action="rdisc", id=service.id),
        kb.XsCB(action="rpay", id=service.id, t="x"),
        kb.XrCB(action="new", sid=service.id, arg="rebuild"),
        kb.XrCB(action="go", sid=service.id, arg="restart"),
        kb.XrCB(action="list", sid=service.id),
        kb.XrCB(action="view", sid=service.id, rid=1),
        kb.XrCB(action="cancel", sid=service.id, rid=1),
    ]
    for cb in forged:
        await other.click_data(cb)
    assert all("TopSecret1" not in (t or "") for t in other.texts())
    assert other.alerts().count(T.SERVER_NOT_FOUND) >= 8
    request = (await session.execute(select(VpsRequest))).scalar_one()
    await session.refresh(request)
    assert request.status == RequestStatus.PENDING.value
    assert (await session.execute(select(func.count()).select_from(VpsRequest))).scalar_one() == 1


# ================================================================================  renewal


async def test_renew_active_server(tg, app, session, mock_session):
    _, plan = await make_plan(session)
    service = await make_server(session, app, plan=plan, expires_in=5, balance=3_000_000)
    service.reminders_sent = [3]
    await session.commit()
    old_expiry = service.expires_at
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id, action="renew"))
    screen = tg.screen()
    assert "تمدید سرور #1" in screen.text and "1,300,000 تومان" in screen.text
    pay = screen.find(T.BTN_PAY_RENEW).callback_data
    await tg.click(T.BTN_PAY_RENEW)
    assert "با موفقیت تمدید شد" in tg.screen().text
    await tg.click_data(pay)  # double click
    assert T.ORDER_STALE in tg.alerts()
    service = await reload_service(session, service.id)
    assert service.expires_at - old_expiry >= timedelta(days=29, hours=23)
    assert service.reminders_sent == []
    user = await session.get(User, tg.user_id)
    await session.refresh(user)
    assert user.balance == 1_700_000
    renewal = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.RENEWAL.value))).scalar_one()
    assert renewal.service_id == service.id
    assert any("تمدید سرور مجازی" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN))


async def test_renew_expired_server_notifies_admins_to_reenable(tg, app, session):
    service = await make_server(session, app, status=ServiceStatus.EXPIRED, expires_in=-2, balance=2_000_000)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id))
    assert "منقضی" in tg.screen().text and T.BTN_MANAGE not in tg.screen().labels()
    await tg.click(common.BTN_RENEW_SERVICE)
    await tg.click(T.BTN_PAY_RENEW)
    assert "دوباره فعال" in tg.screen().text
    service = await reload_service(session, service.id)
    assert service.status == ServiceStatus.ACTIVE.value
    assert service.expires_at > datetime.now(UTC) + timedelta(days=29)
    admin_texts = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN)]
    assert any("دوباره روشن/فعال" in t for t in admin_texts)


async def test_renew_insufficient_balance_and_pending_refused(tg, app, session):
    service = await make_server(session, app, balance=1000)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id, action="renew"))
    await tg.click(T.BTN_PAY_RENEW)
    assert "موجودی کیف پول کافی نیست" in tg.screen().text
    assert (await session.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0
    pending = await make_server(session, app, status=ServiceStatus.PENDING, ip=None)
    await tg.click_data(ServiceCB(kind="vps", id=pending.id, action="renew"))
    assert T.RENEW_NOT_ALLOWED["pending"] in tg.alerts()


async def test_renew_with_discount(tg, app, session):
    service = await make_server(session, app, balance=2_000_000)
    session.add(DiscountCode(code="REN50", percent=50))
    await session.commit()
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id, action="renew"))
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("REN50")
    assert "650,000 تومان" in tg.screen().text
    await tg.click(T.BTN_PAY_RENEW)
    user = await session.get(User, tg.user_id)
    await session.refresh(user)
    assert user.balance == 1_350_000


# ================================================================================  requests


async def test_simple_request_one_open_and_cancel(tg, app, session):
    service = await make_server(session, app)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id))
    await tg.click(T.BTN_MANAGE)
    manage = tg.screen()
    assert "مدیریت سرور #1" in manage.text
    styles = {b.text: b.style for b in manage.buttons()}
    assert styles[T.BTN_REQ_REBUILD] == "success" and styles[T.BTN_REQ_SHUTDOWN] == "danger"
    await tg.click(T.BTN_REQ_RESTART)
    assert "ریبوت سرور #1" in tg.screen().text
    await tg.click(T.BTN_SUBMIT_REQUEST)
    assert "درخواست #1 ثبت شد" in tg.screen().text
    admin_note = [r for r in tg.sent(TEXT_METHODS, chat_id=ADMIN) if "درخواست جدید سرور مجازی" in msg_text(r)]
    assert admin_note and "178.83.226.52" in msg_text(admin_note[0])

    # a second request is refused while the first is open
    await tg.click_data(kb.XrCB(action="new", sid=service.id, arg="shutdown"))
    assert "یک درخواست باز دارید" in tg.screen().text
    await tg.click_data(kb.XrCB(action="go", sid=service.id, arg="shutdown"))  # forged direct submit
    assert (await session.execute(select(func.count()).select_from(VpsRequest))).scalar_one() == 1

    # the panel shows the open request
    await tg.click_data(ServiceCB(kind="vps", id=service.id))
    assert "درخواست باز: ریبوت" in tg.screen().text

    await tg.click_data(kb.XrCB(action="cancel", sid=service.id, rid=1))
    assert "درخواست #1 لغو شد" in tg.screen().text
    request = await session.get(VpsRequest, 1)
    await session.refresh(request)
    assert request.status == RequestStatus.CANCELLED.value
    assert any("لغو کرد" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN))
    await tg.click_data(kb.XrCB(action="cancel", sid=service.id, rid=1))
    assert T.REQUEST_CANNOT_CANCEL in tg.alerts()


async def test_problem_request_with_screenshot_and_validation(tg, app, session):
    service = await make_server(session, app)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="manage", id=service.id))
    await tg.click(T.BTN_REQ_PROBLEM)
    await tg.send("کوتاه")
    assert "خیلی کوتاه" in tg.screen().text and common.BTN_CANCEL in tg.screen().labels()
    await tg.send("سرور از دیروز عصر پینگ نمی‌دهد و SSH وصل نمی‌شود")
    assert "تصویر (اختیاری)" in tg.screen().text
    await tg.send("این متن است نه عکس")
    assert T.PHOTO_EXPECTED in tg.screen().text
    await tg.send_photo("shot-1")
    summary = tg.screen().text
    assert "پیوست شد" in summary and "SSH وصل نمی‌شود" in summary
    await tg.click(T.BTN_SUBMIT_REQUEST)
    request = (await session.execute(select(VpsRequest))).scalar_one()
    assert request.action == "problem" and request.file_id == "shot-1" and "پینگ" in request.details
    photos = tg.sent(SendPhoto, chat_id=ADMIN)
    assert photos and len(photos[0].caption) <= 1024 and "گزارش مشکل" in photos[0].caption
    # the form is closed: a second "send" click is refused
    await tg.click_data(kb.XrCB(action="send", sid=service.id))
    assert T.FORM_EXPIRED in tg.alerts()


async def test_settings_request_skip_photo(tg, app, session):
    service = await make_server(session, app)
    await tg.send("/start")
    await tg.click_data(kb.XrCB(action="new", sid=service.id, arg="settings"))
    await tg.send("لطفاً hostname سرور را به web01 تغییر دهید")
    await tg.click(common.BTN_SKIP)
    await tg.click(T.BTN_SUBMIT_REQUEST)
    request = (await session.execute(select(VpsRequest))).scalar_one()
    assert request.action == "settings" and request.file_id is None
    await tg.click(T.BTN_MY_REQUESTS)
    assert "#1 · تغییر تنظیمات" in tg.screen().text
    await tg.click("#1")
    assert "hostname" in tg.screen().text and T.BTN_CANCEL_REQUEST in tg.screen().labels()


async def test_manage_refused_for_pending_and_suspended(tg, app, session):
    pending = await make_server(session, app, status=ServiceStatus.PENDING, ip=None)
    suspended = await make_server(session, app, status=ServiceStatus.SUSPENDED)
    await tg.send("/start")
    for service in (pending, suspended):
        await tg.click_data(kb.XsCB(action="manage", id=service.id))
        await tg.click_data(kb.XrCB(action="go", sid=service.id, arg="restart"))
    assert tg.alerts().count(T.SERVER_NOT_ACTIVE) == 4
    await tg.click_data(ServiceCB(kind="vps", id=suspended.id))
    assert "مسدود" in tg.screen().text and "S3cretPass" not in tg.screen().text


async def test_rebuild_request_flow_and_admin_done_with_new_password(tg, admin, app, session):
    service = await make_server(session, app)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="manage", id=service.id))
    await tg.click(T.BTN_REQ_REBUILD)
    assert "(فعلی)" in " ".join(tg.screen().labels())
    await tg.click("26.04")
    # OS details step: confirm the chosen OS
    await tg.click(T.BTN_OS_CONFIRM)
    assert "تمام اطلاعات سرور پاک می‌شود" in tg.screen().text
    await tg.click(T.BTN_CONFIRM_REBUILD)
    request = (await session.execute(select(VpsRequest))).scalar_one()
    assert request.action == "rebuild" and request.os_version == "26.04"

    await admin.click(T.BTN_REQ_PROGRESS)
    assert any("در حال انجام است" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id))
    await admin.click(T.BTN_REQ_DONE)
    assert "پسورد جدید" in admin.screen().text
    await admin.click(T.BTN_GEN_PASSWORD)
    await admin.click(common.BTN_SKIP)
    await admin.click(T.BTN_FORM_CONFIRM)
    assert "انجام شد" in admin.screen().text

    service = await reload_service(session, service.id)
    assert service.vps.os_version == "26.04"
    new_password = app.cipher.decrypt(service.vps.password_enc)
    assert new_password != "S3cretPass" and len(new_password) == 16
    done = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id) if "ری‌بیلد سرور #1 انجام شد" in msg_text(r)]
    assert done and f"<code>{new_password}</code>" in done[0]
    session.expire_all()
    request = await session.get(VpsRequest, 1)
    assert request.status == RequestStatus.DONE.value and request.handled_by == ADMIN

    # a stale "in progress"/"done" click (e.g. a second admin) is refused
    await admin.click_data(kb.AxrCB(action="prog", id=1))
    await admin.click_data(kb.AxrCB(action="done", id=1))
    assert admin.alerts().count(T.REQUEST_STATE_CHANGED) == 2


async def test_admin_reject_and_reply(tg, admin, app, session):
    service = await make_server(session, app)
    session.add(VpsRequest(service_id=service.id, user_id=tg.user_id, action="shutdown", status="pending"))
    await session.commit()
    await admin.click_data(kb.AxrCB(action="view", id=1))
    await admin.click(T.BTN_REQ_REPLY)
    await admin.send("سلام، لطفاً بفرمایید چرا خاموش شود؟")
    await admin.click(T.BTN_FORM_CONFIRM)
    assert T.REQUEST_REPLIED in admin.screen().text
    replies = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id) if "پاسخ تیم فنی" in msg_text(r)]
    assert replies and "چرا خاموش شود" in replies[0]

    await admin.click(T.BTN_REQ_REJECT)
    await admin.send("سرور در حال انتقال است")
    await admin.click(T.BTN_FORM_CONFIRM)
    session.expire_all()
    request = await session.get(VpsRequest, 1)
    assert request.status == RequestStatus.REJECTED.value
    assert "چرا خاموش شود" in request.admin_note and "سرور در حال انتقال است" in request.admin_note
    rejected = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id) if "رد شد" in msg_text(r)]
    assert rejected and "سرور در حال انتقال است" in rejected[0]

    # the user sees the history with the admin reply
    await tg.send("/start")
    await tg.click_data(kb.XrCB(action="view", sid=1, rid=1))
    assert "پاسخ تیم فنی" in tg.screen().text and "سرور در حال انتقال است" in tg.screen().text
    assert T.BTN_CANCEL_REQUEST not in tg.screen().labels()


async def test_reject_without_reason_and_done_simple(tg, admin, app, session):
    service = await make_server(session, app)
    session.add(VpsRequest(service_id=service.id, user_id=tg.user_id, action="start", status="pending"))
    await session.commit()
    await admin.click_data(kb.AxrCB(action="done", id=1))
    await admin.click(common.BTN_SKIP)
    await admin.click(T.BTN_FORM_CONFIRM)
    session.expire_all()
    assert (await session.get(VpsRequest, 1)).status == RequestStatus.DONE.value
    assert any("درخواست #1 انجام شد" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id))
    # stale reject after done
    await admin.click_data(kb.AxrCB(action="rej", id=1))
    assert T.REQUEST_STATE_CHANGED in admin.alerts()


async def test_main_menu_entry(tg, session):
    await make_plan(session)
    await tg.send("/start")
    await tg.click_data(MenuCB(action="vps"))
    assert "خرید سرور مجازی" in tg.screen().text
    product = (await session.execute(select(Product))).scalar_one()
    assert product.kind == "vps"



async def test_location_buttons_sit_side_by_side(tg, session):
    from app.ui.buttons import grid_width

    for title, icon in (("آلمان", "🇩🇪"), ("سنگاپور", "🇸🇬"), ("سوئد", "🇸🇪"), ("لهستان", "🇵🇱"), ("فنلاند", "🇫🇮")):
        await make_plan(session, location=await make_category(session, ProductKind.VPS, title=title, icon=icon))
    await _open_shop(tg)
    rows = tg.screen().markup.inline_keyboard
    assert [len(r) for r in rows[:2]] == [3, 2]  # 5 locations -> 3 + 2, then "my servers" and back
    assert grid_width(["a" * 15, "b"]) == 2 and grid_width(["x" * 25]) == 1


async def test_browse_plans_by_datacenter_type_cheapest_first(tg, session):
    from app.texts import vps as T

    location, _ = await make_plan(session, title="P-Small", price=800_000,
                                  specs={"cpu": 1, "ram": 2, "disk": 20, "datacenter_type": "پرایوت"})
    await make_plan(session, location=location, title="P-Big", price=2_000_000,
                    specs={"cpu": 4, "ram": 8, "disk": 80, "datacenter_type": "پرایوت"})
    await make_plan(session, location=location, title="S-Mid", price=500_000,
                    specs={"cpu": 2, "ram": 2, "disk": 40, "datacenter_type": "اشتراکی"})

    await _open_shop(tg)
    await tg.click("آلمان")
    screen = tg.screen()
    assert T.BTN_DC_ALL in screen.labels()  # a filter row appears with 2+ datacenter types
    assert any("پرایوت" in label for label in screen.labels())
    # cheapest first: 500,000 button before 2,000,000 button
    plan_labels = [label for label in screen.labels() if "⚡" in label]
    prices = [int("".join(ch for ch in label.split("—")[-1] if ch.isdigit())) for label in plan_labels]
    assert prices == sorted(prices)

    # filter to the shared datacenter: only its plan remains
    chip = screen.find("اشتراکی")
    await tg.click_data(chip.callback_data, message=screen)
    filtered = [label for label in tg.screen().labels() if "⚡" in label]
    assert len(filtered) == 1 and "500,000" in filtered[0]
