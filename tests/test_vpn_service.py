"""VPN shop: test account, service view, renew list / renewals and the usage-sync job."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage, SendPhoto
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, ProductKind, ServiceStatus
from app.db.models import DiscountCode, Invoice, Service, User, VpnAccount
from app.keyboards.common import MenuCB, ServiceCB
from app.keyboards.vpn import VRenewCB, VTestCB
from app.services.settings import K
from app.texts import common
from app.texts import vpn as texts
from tests.factories import make_category, make_panel, make_product, make_service, make_user
from tests.test_vpn_support import GB, fresh, make_vpn_service, panel_state, setup_shop  # noqa: F401
from tests.tg import TEXT_METHODS, msg_text

ADMIN = 1000


async def _count(session, model, *where) -> int:
    return (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


def _user_texts(tg, chat_id=None) -> list[str]:
    return [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=chat_id or tg.user_id)]


# ---------------------------------------------------------------- test account


async def test_test_account_once_only(tg, session, app, panel_state, mock_session):
    shop = await setup_shop(session, app, balance=0)
    await app.settings.set(K.TEST_DATA_GB, 2)
    await app.settings.set(K.TEST_DAYS, 3)
    await tg.send("/start")
    await tg.click(common.BTN_TEST)
    screen = tg.screen()
    assert "اکانت تست" in screen.text and "2 گیگ" in screen.text and "3 روز" in screen.text
    await tg.click("ویژه تانل")
    text = tg.screen().text
    assert "دسته‌بندی: ویژه تانل" in text and "ali12 | mahdi" in text
    await tg.send("bad name")
    assert "معتبر نیست" in tg.screen().text
    await tg.send("tester1")
    screen = tg.screen()
    assert screen.kind == "photo" and texts.DELIVERY_TITLE_TEST in screen.text
    assert "https://sub.example.com/sub/tester1-tok" in screen.text

    user = await fresh(session, User, tg.user_id)
    assert user.test_used and user.balance == 0
    account = (await session.execute(select(VpnAccount))).scalar_one()
    assert account.is_test and account.data_limit_gb == 2 and account.days == 3
    assert account.panel_id == shop.panel.id
    service = await fresh(session, Service, account.service_id)
    assert service.price == 0 and service.status == ServiceStatus.ACTIVE.value
    assert await _count(session, Invoice) == 0
    assert panel_state.users["tester1"].data_limit_bytes == 2 * GB
    assert any("اکانت تست جدید" in t for t in _user_texts(tg, ADMIN))

    # second attempt is refused, also through forged buttons
    await tg.click_data(MenuCB(action="test"))
    assert texts.TEST_USED in tg.alerts()
    await tg.click_data(VTestCB(id=shop.category.id))
    assert tg.alerts().count(texts.TEST_USED) == 2
    assert await _count(session, Service) == 1


async def test_test_account_disabled_and_unavailable(tg, session, app, panel_state):
    await make_user(session, tg.user_id)
    await tg.send("/start")
    await tg.click_data(MenuCB(action="test"))
    assert texts.TEST_UNAVAILABLE in tg.screen().text  # no category offers tests
    plain = await make_category(session, title="بدون پنل", test_enabled=True)  # no panel -> hidden
    await tg.click_data(MenuCB(action="test"))
    assert texts.TEST_UNAVAILABLE in tg.screen().text
    await tg.click_data(VTestCB(id=plain.id))
    assert texts.TEST_CATEGORY_UNAVAILABLE in tg.alerts()
    await app.settings.set(K.TEST_ENABLED, False)
    await tg.click_data(MenuCB(action="test"))
    assert texts.TEST_DISABLED in tg.alerts()


async def test_test_account_panel_failure_keeps_test_available(tg, session, app, panel_state):
    await setup_shop(session, app)
    panel_state.down = True
    await tg.send("/start")
    await tg.click(common.BTN_TEST)
    await tg.click("ویژه تانل")
    await tg.send("tester1")
    assert "ساخت اکانت تست انجام نشد" in tg.screen().text
    assert not (await fresh(session, User, tg.user_id)).test_used
    assert await _count(session, Service) == 0
    panel_state.down = False
    await tg.click_data(MenuCB(action="test"))
    await tg.click("ویژه تانل")
    await tg.click(texts.BTN_RANDOM_NAME)
    assert tg.screen().kind == "photo"
    assert (await fresh(session, User, tg.user_id)).test_used


async def test_test_account_double_click_creates_one(tg, session, app, panel_state):
    await setup_shop(session, app)
    await tg.send("/start")
    await tg.click(common.BTN_TEST)
    await tg.click("ویژه تانل")
    screen = tg.screen()
    data = screen.find(texts.BTN_RANDOM_NAME).callback_data
    await asyncio.gather(tg.click_data(data, message=screen), tg.click_data(data, message=screen))
    assert await _count(session, Service) == 1
    assert await _count(session, VpnAccount) == 1
    assert len([c for c in panel_state.calls if c[0] == "create"]) == 1
    assert (await fresh(session, User, tg.user_id)).test_used


# ---------------------------------------------------------------- service view


async def test_service_view_live_data_qr_links_and_refresh(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    service, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, product=shop.product)
    panel_state.users["ali12"].used_bytes = 5 * GB
    panel_state.users["ali12"].online_at = datetime.now(timezone.utc)
    await tg.send("/start")
    await tg.click(common.BTN_MY_SERVICES)
    await tg.click("ali12")
    screen = tg.screen()
    text = screen.text
    assert "جزئیات سرویس" in text and "<code>ali12</code>" in text
    assert "20 گیگ (ویژه تانل)" in text and common.SERVICE_STATUS["active"] in text
    assert "5 گیگ از 20 گیگ (25٪)" in text and "▰▰▱▱▱▱▱▱▱▱" in text
    assert "10 روز" in text and "https://sub.example.com/sub/ali12-tok" in text and "آخرین اتصال" in text
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[texts.BTN_QR] == "primary" and styles[texts.BTN_REFRESH] == "primary"
    assert styles[texts.BTN_RENEW] == "success" and styles[texts.BTN_LINKS] == "primary"
    assert styles[texts.BTN_BACK] == "danger"
    assert screen.find(texts.BTN_BACK).callback_data == MenuCB(action="services").pack()
    account = await fresh(session, VpnAccount, service.id)
    assert account.used_bytes == 5 * GB and account.last_synced_at is not None

    await tg.click(texts.BTN_QR)
    qr = tg.screen()
    assert qr.kind == "photo" and "QR کد اشتراک" in qr.text
    assert tg.sent(SendPhoto)[-1].photo.data.startswith(b"\x89PNG")
    await tg.click(texts.BTN_BACK)
    assert "جزئیات سرویس" in tg.screen().text and tg.screen().kind in ("text", "rich")

    await tg.click(texts.BTN_LINKS)
    assert "vless://uuid-ali12@host.example.com" in tg.screen().text
    await tg.click(texts.BTN_BACK)

    panel_state.users["ali12"].used_bytes = 7 * GB
    await tg.click(texts.BTN_REFRESH)
    assert texts.REFRESHED in tg.alerts()
    assert "7 گیگ از 20 گیگ" in tg.screen().text

    panel_state.down = True
    await tg.click(texts.BTN_REFRESH)
    assert texts.REFRESH_FAILED in tg.alerts()
    text = tg.screen().text
    assert "ارتباط با سرور برقرار نشد" in text and "7 گیگ از 20 گیگ" in text  # stored data


async def test_service_view_status_changes_and_test_badge(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    service, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, username="tester1", is_test=True)
    panel_state.users["tester1"].status = "limited"
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=service.id))
    text = tg.screen().text
    assert "اکانت تست" in text and common.SERVICE_STATUS["expired"] in text
    assert texts.BTN_RENEW not in tg.screen().labels()  # tests are not renewable
    assert (await fresh(session, Service, service.id)).status == ServiceStatus.EXPIRED.value


async def test_service_ownership_is_enforced(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    service, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, product=shop.product)
    intruder = tg.as_user(6002, first_name="Eve")
    await make_user(session, 6002, balance=1_000_000)
    await intruder.send("/start")
    for action in ("view", "refresh", "qr", "links", "renew"):
        await intruder.click_data(ServiceCB(kind="vpn", id=service.id, action=action))
    await intruder.click_data(VRenewCB(id=service.id, action="plans"))
    await intruder.click_data(VRenewCB(id=service.id, action="pick", arg=shop.product.id))
    assert intruder.alerts().count(common.NOT_ALLOWED) == 7
    assert not any("ali12" in (t or "") for t in intruder.texts(6002))
    assert await _count(session, Invoice) == 0
    assert not [c for c in panel_state.calls if c[0] == "get"]


async def test_pending_and_failed_views(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    pending, _ = await make_vpn_service(
        session, panel_state, tg.user_id, shop.panel, status=ServiceStatus.PENDING, on_panel=False
    )
    failed, _ = await make_vpn_service(
        session, panel_state, tg.user_id, shop.panel, username="old~9", status=ServiceStatus.FAILED, on_panel=False
    )
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=pending.id))
    assert "در حال آماده‌سازی" in tg.screen().text
    await tg.click_data(ServiceCB(kind="vpn", id=failed.id))
    assert "ساخت این سرویس انجام نشد" in tg.screen().text and "<code>old</code>" in tg.screen().text
    await tg.click_data(ServiceCB(kind="vpn", id=pending.id, action="qr"))
    assert texts.NO_LINK in tg.alerts()


# ---------------------------------------------------------------- renew list


async def test_renew_list_all_kinds_and_empty(tg, session, app, panel_state):
    await make_user(session, tg.user_id)
    await tg.send("/start")
    await tg.click(common.BTN_RENEW)
    assert "سرویس قابل تمدیدی ندارید" in tg.screen().text
    assert common.BTN_BUY_VPN in tg.screen().labels()

    shop = await setup_shop(session, app)
    await make_vpn_service(session, panel_state, tg.user_id, shop.panel, product=shop.product)
    await make_vpn_service(session, panel_state, tg.user_id, shop.panel, username="tester1", is_test=True)
    await make_service(session, tg.user_id, ProductKind.VPS, title="سرور آلمان")
    await make_service(session, tg.user_id, ProductKind.DOMAIN, title="example.com", status=ServiceStatus.EXPIRED)
    await make_service(session, tg.user_id, ProductKind.RESELLER, title="نمایندگی", status=ServiceStatus.PENDING)
    await make_user(session, 6002)
    await make_vpn_service(session, panel_state, 6002, shop.panel, username="other1", product=shop.product)
    await tg.click_data(MenuCB(action="renew"))
    screen = tg.screen()
    labels = " ".join(screen.labels())
    assert "ali12" in labels and "سرور آلمان" in labels and "example.com" in labels
    assert "tester1" not in labels and "نمایندگی" not in labels and "other1" not in labels
    vps = screen.find("سرور آلمان")
    assert vps.callback_data.startswith("sv:vps:") and vps.callback_data.endswith(":renew")


# ---------------------------------------------------------------- renewals


async def test_renew_same_plan(tg, session, app, panel_state):
    shop = await setup_shop(session, app, balance=100_000)
    service, _ = await make_vpn_service(
        session,
        panel_state,
        tg.user_id,
        shop.panel,
        product=shop.product,
        used_gb=15,
        expires_in=timedelta(days=2),
        reminders_sent=[3],
        notified_usage=True,
    )
    await tg.send("/start")
    await tg.click(common.BTN_RENEW)
    await tg.click("ali12")
    text = tg.screen().text
    assert "تمدید سرویس" in text and "80,000 تومان" in text and "حجم مصرفی صفر می‌شود" in text
    assert texts.BTN_OTHER_PLAN not in tg.screen().labels()  # no other plan in the category
    await tg.click(texts.BTN_PAY)
    text = tg.screen().text
    assert "سرویس با موفقیت تمدید شد" in text and "TXN-" in text

    service = await fresh(session, Service, service.id)
    account = await fresh(session, VpnAccount, service.id)
    assert service.status == ServiceStatus.ACTIVE.value
    assert service.expires_at > datetime.now(timezone.utc) + timedelta(days=29)
    assert service.reminders_sent == [] and service.notified_usage is False
    assert account.used_bytes == 0 and panel_state.users["ali12"].used_bytes == 0
    renew_call = [c for c in panel_state.calls if c[0] == "renew"][-1][1]
    assert renew_call[1] == 20 * GB and renew_call[3] is True
    assert (await fresh(session, User, tg.user_id)).balance == 20_000
    invoice = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.RENEWAL.value))).scalar_one()
    assert invoice.service_id == service.id and invoice.amount == 80_000
    assert any("تمدید سرویس VPN" in t for t in _user_texts(tg, ADMIN))


async def test_renew_other_plan_with_discount(tg, session, app, panel_state):
    shop = await setup_shop(session, app, balance=300_000)
    bigger = await make_product(
        session, title="50 گیگ", price=150_000, data_gb=50, days=60, category_id=shop.category.id
    )
    session.add(DiscountCode(code="RENEW10", percent=10))
    await session.commit()
    service, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, product=shop.product)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=service.id, action="renew"))
    await tg.click(texts.BTN_OTHER_PLAN)
    assert "انتخاب پلن تمدید" in tg.screen().text
    await tg.click("50 گیگ")
    assert "150,000 تومان" in tg.screen().text
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("renew10")
    assert "135,000 تومان" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    assert "سرویس با موفقیت تمدید شد" in tg.screen().text
    service = await fresh(session, Service, service.id)
    account = await fresh(session, VpnAccount, service.id)
    assert service.product_id == bigger.id and account.data_limit_gb == 50 and account.days == 60
    assert "50 گیگ" in service.title
    assert service.expires_at > datetime.now(timezone.utc) + timedelta(days=59)
    assert (await fresh(session, User, tg.user_id)).balance == 300_000 - 135_000


async def test_renew_custom_account_recomputes_price(tg, session, app, panel_state):
    panel = await make_panel(session, app)
    await make_user(session, tg.user_id, balance=500_000)
    service, _ = await make_vpn_service(session, panel_state, tg.user_id, panel, gb=40, days=20, custom=True)
    await app.settings.set(K.VPN_PRICE_PER_GB, 2_000)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=service.id, action="renew"))
    text = tg.screen().text
    assert "90,000 تومان" in text  # 40 * 2,000 + 20 * 500
    await tg.click(texts.BTN_PAY)
    assert "سرویس با موفقیت تمدید شد" in tg.screen().text
    assert (await fresh(session, User, tg.user_id)).balance == 410_000


async def test_renew_panel_failure_refunds(tg, session, app, panel_state):
    shop = await setup_shop(session, app, balance=100_000)
    old_expiry = datetime.now(timezone.utc) + timedelta(days=2)
    service, _ = await make_vpn_service(
        session, panel_state, tg.user_id, shop.panel, product=shop.product, expires_in=timedelta(days=2)
    )
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=service.id, action="renew"))
    panel_state.down = True
    await tg.click(texts.BTN_PAY)
    assert "تمدید انجام نشد" in tg.screen().text and "80,000 تومان" in tg.screen().text
    assert (await fresh(session, User, tg.user_id)).balance == 100_000
    service = await fresh(session, Service, service.id)
    assert abs((service.expires_at - old_expiry).total_seconds()) < 60
    refund = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.REFUND.value))).scalar_one()
    assert refund.amount == 80_000
    assert any("تمدید خودکار VPN ناموفق بود" in t for t in _user_texts(tg, ADMIN))


async def test_renew_guards(tg, session, app, panel_state):
    shop = await setup_shop(session, app, balance=1_000)
    test_service, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, username="t1", is_test=True)
    manual, _ = await make_vpn_service(session, panel_state, tg.user_id, None, username="m1", product=shop.product)
    normal, _ = await make_vpn_service(session, panel_state, tg.user_id, shop.panel, product=shop.product)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vpn", id=test_service.id, action="renew"))
    assert texts.RENEW_TEST in tg.alerts()
    await tg.click_data(ServiceCB(kind="vpn", id=manual.id, action="renew"))
    assert "تمدید خودکار این سرویس امکان‌پذیر نیست" in tg.screen().text
    assert texts.BTN_SUPPORT in tg.screen().labels()
    # insufficient balance: shortcut, nothing written
    await tg.click_data(ServiceCB(kind="vpn", id=normal.id, action="renew"))
    await tg.click(texts.BTN_PAY)
    assert "موجودی کیف پول کافی نیست" in tg.screen().text
    assert tg.screen().find(texts.BTN_BACK).callback_data == ServiceCB(kind="vpn", id=normal.id, action="renew").pack()
    assert await _count(session, Invoice) == 0
    # the plan is no longer sold and nothing else fits -> support screen
    shop.product.is_active = False
    await session.commit()
    await tg.click_data(ServiceCB(kind="vpn", id=normal.id, action="renew"))
    assert "پلن دیگری برای تمدید آن موجود نیست" in tg.screen().text
    # ...but another plan of the same category is offered
    await make_product(session, title="30 گیگ", price=100, data_gb=30, days=30, category_id=shop.category.id)
    await tg.click_data(ServiceCB(kind="vpn", id=normal.id, action="renew"))
    assert "انتخاب پلن تمدید" in tg.screen().text and any("30 گیگ" in label for label in tg.screen().labels())
    # forged product of another category is refused
    elsewhere = await make_category(session, title="دیگر")
    foreign = await make_product(session, title="خارجی", price=1, data_gb=1, days=1, category_id=elsewhere.id)
    await tg.click_data(VRenewCB(id=normal.id, action="pick", arg=foreign.id))
    assert texts.PRODUCT_UNAVAILABLE in tg.alerts()


# ---------------------------------------------------------------- sync job


async def test_sync_job_usage_traffic_and_disabled(app, bot, session, panel_state, mock_session):
    from app.jobs.vpn import sync_vpn_services

    shop = await setup_shop(session, app)
    await make_user(session, 7001)
    warn, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, product=shop.product, username="warn1", gb=10)
    full, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, product=shop.product, username="full1")
    off, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, product=shop.product, username="off1")
    test, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, username="test1", gb=1, is_test=True)
    quiet, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, product=shop.product, username="ok1")
    gone, _ = await make_vpn_service(session, panel_state, 7001, shop.panel, username="gone1", on_panel=False)
    panel_state.users["warn1"].used_bytes = int(8.7 * GB)
    panel_state.users["full1"].status = "limited"
    panel_state.users["full1"].used_bytes = 20 * GB
    panel_state.users["off1"].status = "disabled"
    panel_state.users["test1"].used_bytes = int(0.9 * GB)
    panel_state.users["ok1"].used_bytes = 2 * GB

    stats = await sync_vpn_services({"app": app, "bot": bot})
    assert stats["synced"] == 5 and stats["not_found"] == 1 and stats["notified"] == 4
    texts_7001 = [msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == 7001]
    warning = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "warn1" in msg_text(r)][0]
    assert "حجم سرویس رو به اتمام است" in msg_text(warning) and "87٪" in msg_text(warning)
    buttons = [b for row in warning.reply_markup.inline_keyboard for b in row]
    assert buttons[0].style == "success" and buttons[0].callback_data == ServiceCB(kind="vpn", id=warn.id, action="renew").pack()
    assert any("حجم سرویس به پایان رسید" in t and "full1" in t for t in texts_7001)
    assert any("روی سرور غیرفعال شده" in t and "off1" in t for t in texts_7001)
    test_msg = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "test1" in msg_text(r)][0]
    assert "اکانت تست" in msg_text(test_msg)
    assert test_msg.reply_markup.inline_keyboard[0][0].callback_data == MenuCB(action="buy").pack()

    rows = {s.id: s for s in (await session.execute(select(Service).execution_options(populate_existing=True))).scalars()}
    assert rows[warn.id].notified_usage and rows[warn.id].status == ServiceStatus.ACTIVE.value
    assert rows[full.id].status == ServiceStatus.EXPIRED.value
    assert rows[off.id].status == ServiceStatus.EXPIRED.value
    assert rows[quiet.id].status == ServiceStatus.ACTIVE.value and not rows[quiet.id].notified_usage
    assert rows[gone.id].status == ServiceStatus.ACTIVE.value
    assert (await fresh(session, VpnAccount, quiet.id)).used_bytes == 2 * GB

    # nothing is sent twice
    stats = await sync_vpn_services({"app": app, "bot": bot})
    assert stats.get("notified", 0) == 0 and stats["synced"] == 3


async def test_sync_job_skips_a_down_panel(app, bot, session, panel_state):
    from app.jobs.vpn import sync_vpn_services

    shop = await setup_shop(session, app)
    for index in range(6):
        await make_vpn_service(session, panel_state, shop.user.id, shop.panel, product=shop.product, username=f"user{index}a")
    panel_state.down = True
    stats = await sync_vpn_services({"app": app, "bot": bot})
    assert stats["error"] >= 3 and stats["error"] + stats.get("skipped", 0) == 6
    assert len([c for c in panel_state.calls if c[0] == "get"]) < 6 + 5  # gave up early
