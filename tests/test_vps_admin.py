"""VPS admin: locations & plans CRUD (FSM), pending orders, two admins delivering, server card ops,
search, refund, request queue filters."""

from __future__ import annotations

from datetime import UTC, datetime

from aiogram.methods import SendMessage
from sqlalchemy import func, select

from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Admin, Category, Invoice, Product, Service, User, VpsRequest
from app.keyboards import vps as kb
from app.keyboards.common import AdminCB
from app.texts import common
from app.texts import vps as T
from tests.factories import make_category, make_user
from tests.test_vps_common import make_plan, make_server, reload_service
from tests.tg import TEXT_METHODS, msg_text


async def _home(admin):
    await admin.click_data(AdminCB(section="vps"))


async def test_non_admin_cannot_use_admin_callbacks(tg, app, session):
    service = await make_server(session, app)
    await tg.send("/start")
    await tg.click_data(kb.AxsCB(action="delok", id=service.id))
    await tg.click_data(kb.AxsCB(action="status", id=service.id, arg="suspended"))
    service = await reload_service(session, service.id)
    assert service.status == ServiceStatus.ACTIVE.value
    assert "سرور #" not in tg.screen().text  # fell through to the main menu


async def test_admin_home_counts(admin, app, session):
    await make_plan(session)
    await make_server(session, app, status=ServiceStatus.PENDING, ip=None)
    await _home(admin)
    screen = admin.screen()
    assert "مدیریت سرور مجازی" in screen.text and "سفارش‌های در انتظار تحویل: <b>1</b>" in screen.text
    assert any("(1)" in label for label in screen.labels())
    assert screen.buttons()[-1].style == "danger"


async def test_location_crud_fsm(admin, session):
    await _home(admin)
    await admin.click(T.BTN_ADM_LOCATIONS)
    assert "هنوز لوکیشنی نساخته‌اید" in admin.screen().text
    await admin.click(T.BTN_ADD_LOCATION)
    assert "مرحله 1 از 3" in admin.screen().text and admin.screen().buttons()[-1].style == "danger"
    await admin.send("آ")
    assert "طول متن" in admin.screen().text
    await admin.send("هلند - آمستردام")
    await admin.send("abc")
    assert T.E_EMOJI in admin.screen().text
    await admin.send("🇳🇱")
    assert common.BTN_SKIP in admin.screen().labels()
    await admin.click(common.BTN_SKIP)
    assert "بررسی نهایی" in admin.screen().text and "🇳🇱" in admin.screen().text
    await admin.click(T.BTN_FORM_CONFIRM)
    assert T.LOCATION_CREATED in admin.screen().text
    category = (await session.execute(select(Category))).scalar_one()
    assert category.kind == "vps" and category.title == "هلند - آمستردام" and category.icon == "🇳🇱"

    # edit the name (single-field edit applies immediately)
    await admin.click(T.BTN_EDIT_NAME)
    assert "مقدار فعلی" in admin.screen().text
    await admin.send("هلند")
    assert T.SAVED in admin.screen().text
    # toggle
    await admin.click(T.BTN_DEACTIVATE)
    await session.refresh(category)
    assert category.title == "هلند" and category.is_active is False
    # delete is refused while plans exist
    await make_plan(session, location=category)
    await admin.click(T.BTN_DELETE)
    assert any("پلن دارد" in a for a in admin.alerts())


async def test_location_sort_and_delete(admin, session):
    first = await make_category(session, ProductKind.VPS, title="اول", sort_order=1)
    second = await make_category(session, ProductKind.VPS, title="دوم", sort_order=2)
    first_id, second_id = first.id, second.id
    await admin.click_data(kb.AxlCB(action="view", id=second_id))
    await admin.click(T.BTN_MOVE_UP)
    session.expire_all()
    first, second = await session.get(Category, first_id), await session.get(Category, second_id)
    assert second.sort_order < first.sort_order
    await admin.click(T.BTN_DELETE)
    await admin.click(T.BTN_DELETE_CONFIRM)
    assert T.LOCATION_DELETED in admin.screen().text
    session.expire_all()
    assert await session.get(Category, second_id) is None


async def test_plan_add_fsm_with_quick_buttons(admin, session):
    location = await make_category(session, ProductKind.VPS, title="آلمان", icon="🇩🇪")
    await admin.click_data(kb.AxlCB(action="view", id=location.id))
    await admin.click(T.BTN_ADD_PLAN_HERE)
    await admin.send("Pro")
    await admin.send("چهار")
    assert "عدد صحیح" in admin.screen().text
    await admin.send("۴")
    await admin.send("8")
    await admin.send("160")
    await admin.click(T.BTN_DISK_NVME)
    await admin.click(T.BTN_BW_UNLIMITED)
    await admin.click(T.BTN_PORT_10G)
    await admin.send("Hetzner")
    await admin.click(T.BTN_DCT_PRIVATE)
    await admin.click(T.BTN_VIRT_KVM)
    await admin.click(T.BTN_IPV4_ONE)
    await admin.click(common.BTN_YES)
    await admin.click(T.BTN_DAYS_30)
    await admin.send("2,500,000")
    await admin.click(T.BTN_STOCK_UNLIMITED)
    await admin.click(common.BTN_SKIP)
    summary = admin.screen().text
    assert "2,500,000 تومان" in summary and "نامحدود" in summary and "10 Gbps" in summary
    await admin.click(T.BTN_FORM_CONFIRM)
    assert T.PLAN_CREATED in admin.screen().text
    product = (await session.execute(select(Product))).scalar_one()
    assert product.kind == "vps" and product.category_id == location.id and product.price == 2_500_000
    assert product.days == 30 and product.stock is None
    assert product.specs == {
        "cpu": 4, "ram": 8, "disk": 160, "disk_type": "NVMe", "bandwidth": "نامحدود", "port_speed": "10 Gbps",
        "datacenter": "Hetzner", "datacenter_type": "پرایوت", "virtualization": "KVM", "ipv4": 1, "ipv6": True,
    }


async def test_plan_add_from_list_asks_location_and_validates(admin, session):
    await _home(admin)
    await admin.click(T.BTN_ADM_PLANS)
    await admin.click(T.BTN_ADD_PLAN)
    assert any(T.NEED_LOCATION_FIRST in a for a in admin.alerts())
    await make_category(session, ProductKind.VPS, title="فنلاند", icon="🇫🇮")
    await admin.click(T.BTN_ADD_PLAN)
    assert "مرحله 1 از 17" in admin.screen().text
    await admin.send("هرچی")
    assert T.E_CHOICE in admin.screen().text
    await admin.click("فنلاند")
    assert "مرحله 2 از 17" in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    assert "پلن‌های سرور مجازی" in admin.screen().text
    assert (await session.execute(select(func.count()).select_from(Product))).scalar_one() == 0


async def test_host_products_admin_add_and_separation(admin, session):
    await make_category(session, ProductKind.VPS, title="آلمان", icon="🇩🇪")
    # The dedicated host-products section.
    await admin.click_data(AdminCB(section="host"))
    assert "محصولات هاست" in admin.screen().text
    await admin.click(T.BTN_ADD_HOST_PLAN)
    await admin.click("آلمان")                 # location
    await admin.send("هاست اقتصادی")           # title
    await admin.click(T.BTN_PANEL_CPANEL)       # control panel
    await admin.click(T.BTN_WS_LITESPEED)       # web server
    await admin.send("۱ هسته")                  # cpu share
    await admin.send("1 GB")                    # ram
    await admin.send("10")                      # disk
    await admin.click(T.BTN_DISK_NVME)          # disk type
    await admin.click(T.BTN_BW_UNLIMITED)       # bandwidth
    await admin.send("10")                      # addon domains
    await admin.send("50")                      # subdomains
    await admin.send("10")                      # databases
    await admin.send("20")                      # email
    await admin.click(common.BTN_YES)           # ssl
    await admin.click(common.BTN_YES)           # cloudflare
    await admin.click(common.BTN_YES)           # dns
    await admin.click(common.BTN_YES)           # backup
    await admin.send("آلمان")                   # datacenter
    await admin.click(T.BTN_DAYS_30)            # days
    await admin.send("500000")                  # price
    await admin.click(T.BTN_STOCK_UNLIMITED)    # stock
    await admin.click(common.BTN_SKIP)          # description
    await admin.click(T.BTN_FORM_CONFIRM)
    assert T.PLAN_CREATED in admin.screen().text

    product = (await session.execute(select(Product))).scalar_one()
    assert product.specs["ptype"] == "host"
    assert product.specs["host_panel"] == "cPanel" and product.specs["host_webserver"] == "LiteSpeed"
    assert product.specs["host_ram"] == "1 GB" and product.specs["host_cpu"] == "۱ هسته"
    assert product.specs["host_cloudflare"] is True and product.specs["host_dns"] is True
    assert product.price == 500_000

    # It shows in the host section but NOT in the VPS plans list.
    host_plans = await kb.svc.admin_host_plans(session)
    assert [p.id for p in host_plans] == [product.id]
    vps_plans = await kb.svc.admin_plans(session, only_host=False)
    assert product.id not in [p.id for p in vps_plans]


async def test_plan_edit_duplicate_toggle_delete(admin, session):
    _, plan = await make_plan(session)
    await admin.click_data(kb.AxpCB(action="view", id=plan.id))
    assert "پلن: Starter" in admin.screen().text
    await admin.click(T.BTN_PF_PRICE)
    await admin.send("-5")
    assert "عدد صحیح" in admin.screen().text
    await admin.send("1500000")
    assert T.SAVED in admin.screen().text
    await admin.click(T.BTN_PF_RAM)
    await admin.send("0.5")
    await admin.click(T.BTN_PF_STOCK)
    await admin.send("5")
    await admin.click(T.BTN_PF_NOTE)
    await admin.send("پینگ عالی برای ایران")
    await session.refresh(plan)
    assert plan.price == 1_500_000 and plan.specs["ram"] == 0.5 and plan.stock == 5
    assert plan.specs["location_note"] == "پینگ عالی برای ایران" and plan.specs["cpu"] == 2

    await admin.click(T.BTN_DUPLICATE)
    assert T.PLAN_DUPLICATED in admin.screen().text
    copy = (await session.execute(select(Product).where(Product.id != plan.id))).scalar_one()
    assert copy.is_active is False and copy.title.endswith("(کپی)") and copy.specs == plan.specs
    await admin.click(T.BTN_ACTIVATE)
    await session.refresh(copy)
    assert copy.is_active is True
    await admin.click(T.BTN_DELETE)
    await admin.click(T.BTN_DELETE_CONFIRM)
    assert T.PLAN_DELETED in admin.screen().text
    assert (await session.execute(select(func.count()).select_from(Product))).scalar_one() == 1


async def test_two_admins_delivering_same_order(admin, app, session, mock_session):
    service = await make_server(session, app, status=ServiceStatus.PENDING, ip=None)
    session.add(Admin(user_id=1001))
    await session.commit()
    app.invalidate_admins()
    second = admin.as_user(1001, first_name="Admin2")
    for client, ip in ((admin, "1.1.1.1"), (second, "2.2.2.2")):
        await client.click_data(kb.AxsCB(action="deliver", id=service.id))
        await client.send(ip)
        await client.click(T.BTN_PORT_22)
        await client.click(T.BTN_USER_ROOT)
        await client.click(T.BTN_GEN_PASSWORD)
        await client.click(common.BTN_SKIP)
    await admin.click(T.BTN_FORM_CONFIRM)
    await second.click(T.BTN_FORM_CONFIRM)
    assert T.ALREADY_DELIVERED in second.screen().text
    service = await reload_service(session, service.id)
    assert service.vps.ip_address == "1.1.1.1" and service.status == ServiceStatus.ACTIVE.value
    delivered = [r for r in admin.sent(TEXT_METHODS, chat_id=5001) if "سرور شما آماده است" in msg_text(r)]
    assert len(delivered) == 1


async def test_pending_list_and_refund(admin, app, session, mock_session):
    _, plan = await make_plan(session, stock=1)
    plan_id = plan.id
    await make_user(session, 5001, balance=2_000_000)
    tg = admin.as_user(5001, first_name="Ali")
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPS)
    await tg.click("آلمان")
    await tg.click("2CPU")
    await tg.click(T.BTN_BUY_SERVER)
    await tg.click("24.04")
    await tg.click(T.BTN_OS_CONFIRM)
    await tg.click(T.BTN_PAY_ORDER)

    await _home(admin)
    await admin.click(T.BTN_ADM_PENDING.split(" ")[0])
    assert "#1" in admin.screen().text
    await admin.click("#1")
    assert T.BTN_DELIVER in admin.screen().labels()
    await admin.click(T.BTN_REFUND_ORDER)
    assert "1,300,000 تومان" in admin.screen().text
    await admin.click(T.BTN_REFUND_CONFIRM)
    assert "بازگشت" in admin.screen().text
    session.expire_all()
    user = await session.get(User, 5001)
    assert user.balance == 2_000_000
    assert (await session.get(Service, 1)).status == ServiceStatus.CANCELLED.value
    assert (await session.get(Product, plan_id)).stock == 1
    assert any("لغو شد" in msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=5001))
    # refund is idempotent
    await admin.click_data(kb.AxsCB(action="refundok", id=1))
    assert T.REFUND_NOT_PENDING in admin.alerts()
    assert (await session.execute(select(func.count()).select_from(Invoice).where(Invoice.kind == "refund"))).scalar_one() == 1
    # delivering a cancelled order is refused
    await admin.click_data(kb.AxsCB(action="deliver", id=1))
    assert T.ORDER_CANCELLED_ALERT in admin.alerts()


async def test_server_card_edit_status_extend_delete(admin, app, session, mock_session):
    service = await make_server(session, app)
    await admin.click_data(kb.AxsCB(action="view", id=service.id))
    card = admin.screen().text
    assert "<code>178.83.226.52</code>" in card and "<code>S3cretPass</code>" in card and "سوئیس" in card

    await admin.click(T.BTN_SF_IP)
    await admin.send("10.0.0.300")
    assert T.E_IP in admin.screen().text
    await admin.send("5.6.7.8")
    assert T.SAVED in admin.screen().text
    assert any("اطلاعات ورود سرور #1 بروزرسانی شد" in msg_text(r) and "5.6.7.8" in msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=5001))

    await admin.click(T.BTN_SF_PASS)
    await admin.send("NewPass123")
    await admin.click(T.BTN_SF_OS)
    await admin.click("22.04")
    await admin.click(T.BTN_SF_NOTE)
    await admin.send("بکاپ هفتگی فعال است")
    service = await reload_service(session, service.id)
    assert app.cipher.decrypt(service.vps.password_enc) == "NewPass123"
    assert service.vps.os_version == "22.04" and service.vps.admin_note == "بکاپ هفتگی فعال است"

    await admin.click(T.BTN_ST_SUSPEND)
    service = await reload_service(session, service.id)
    assert service.status == ServiceStatus.SUSPENDED.value
    assert any("مسدود شد" in msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=5001))
    await admin.click(T.BTN_ST_ACTIVE)

    before = (await reload_service(session, service.id)).expires_at
    await admin.click(T.BTN_EXTEND)
    await admin.click(T.BTN_DAYS_30)
    await admin.click(T.BTN_FORM_CONFIRM)
    service = await reload_service(session, service.id)
    assert (service.expires_at - before).days == 30
    assert any("تمدید شد" in msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=5001))

    await admin.click(T.BTN_DELETE_SERVER)
    await admin.click(T.BTN_DELETE_CONFIRM)
    assert "حذف شد" in admin.screen().text
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0


async def test_activate_expired_needs_extension(admin, app, session):
    service = await make_server(session, app, status=ServiceStatus.EXPIRED, expires_in=-1)
    await admin.click_data(kb.AxsCB(action="status", id=service.id, arg="active"))
    assert T.STATUS_NEEDS_EXTEND in admin.alerts()
    await admin.click_data(kb.AxsCB(action="extend", id=service.id))
    await admin.send("10")
    await admin.click(T.BTN_FORM_CONFIRM)
    service = await reload_service(session, service.id)
    assert service.status == ServiceStatus.ACTIVE.value and service.expires_at > datetime.now(UTC)


async def test_search_servers(admin, app, session):
    await make_server(session, app, ip="178.83.226.52")
    await make_server(session, app, user_id=7007, ip="91.10.10.10")
    await _home(admin)
    await admin.click(T.BTN_ADM_SERVERS)
    assert "همه سرورها" in admin.screen().text
    await admin.click(T.BTN_ADM_SEARCH)
    await admin.send("8.8.8.8")
    assert "پیدا نشد" in admin.screen().text
    await admin.send("91.10")
    assert "سرور #2" in admin.screen().text
    await admin.click(common.BTN_BACK)
    await admin.click(T.BTN_ADM_SEARCH)
    await admin.send("7007")
    assert "سرور #2" in admin.screen().text
    await admin.click(common.BTN_BACK)
    await admin.click(T.BTN_ADM_SEARCH)
    await admin.send("#1")
    assert "سرور #1" in admin.screen().text


async def test_request_queue_filters(admin, app, session):
    service = await make_server(session, app)
    session.add_all(
        [
            VpsRequest(service_id=service.id, user_id=5001, action="restart", status="done"),
            VpsRequest(service_id=service.id, user_id=5001, action="problem", details="قطعی شبکه", status="pending", file_id="pic"),
        ]
    )
    await session.commit()
    await _home(admin)
    await admin.click(T.BTN_ADM_REQUESTS.split(" ")[0])
    assert "در انتظار بررسی: <b>1</b>" in admin.screen().text
    await admin.click(T.BTN_RF_PENDING.split(" ")[0])
    assert "<b>#2</b>" in admin.screen().text and "<b>#1</b>" not in admin.screen().text
    await admin.click("#2")
    detail = admin.screen()
    assert "قطعی شبکه" in detail.text and "178.83.226.52" in detail.text
    await admin.click(T.BTN_REQ_PHOTO)
    assert admin.screen().kind == "photo"
    await admin.click(common.BTN_BACK)
    assert "درخواست #2" in admin.screen().text
    await admin.click(common.BTN_BACK)
    await admin.click(common.BTN_BACK)
    await admin.click("انجام شده")
    assert "#1" in admin.screen().text
