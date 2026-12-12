"""Reseller panels — user flows: shop, automatic delivery, fallback to manual, accounts, renewal."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, ProductKind, ServiceStatus
from app.db.models import DiscountCode, Invoice, ResellerAccount, Service, User
from app.keyboards.common import MenuCB, ServiceCB
from app.keyboards.reseller import AdminResellerCB, ResellerCB
from app.services.panels.base import NotSupported, PanelError, UserExists
from app.services.settings import K
from app.texts import common
from app.texts import reseller as texts
from tests.factories import make_product, make_user
from tests.tg import TEXT_METHODS, msg_text
from tests.test_reseller_fixtures import (  # noqa: F401  (fake_panel is a fixture)
    ADMIN_ID,
    PRODUCT_TITLE,
    USER_ID,
    admin_texts,
    fake_panel,
    fetch,
    make_reseller,
    only_service,
    open_product,
    setup_shop,
)

GIB = 1024**3


async def balance_of(session, user_id: int = USER_ID) -> int:
    return (await session.execute(select(User.balance).where(User.id == user_id))).scalar_one()


# ---------------------------------------------------------------- home / info / shop


async def test_home_screen_layout_and_info(tg, app):
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    screen = tg.screen()
    assert "💎 <b>پنل نمایندگی</b>" in screen.text
    assert "اکانت ادمین پنل خود را بخرید" in screen.text
    rows = screen.markup.inline_keyboard
    assert [(b.text, b.style) for b in rows[0]] == [(texts.BTN_SHOP, "success"), (texts.BTN_MY_ACCOUNTS, "primary")]
    assert [(b.text, b.style) for b in rows[1]] == [(texts.BTN_INFO, "primary")]
    assert [(b.text, b.style) for b in rows[2]] == [(common.BTN_BACK, "danger")]

    await app.settings.set(K.RESELLER_INFO, "<b>شرایط</b> فروش نمایندگی")
    await tg.click(texts.BTN_INFO)
    assert "<b>شرایط</b> فروش نمایندگی" in tg.screen().text
    await tg.click(common.BTN_BACK)
    assert texts.BTN_SHOP in tg.screen().labels()


async def test_shop_empty_and_inactive_hidden(tg, session):
    await make_product(session, ProductKind.RESELLER, title="غیرفعال", price=1000, is_active=False)
    await make_product(session, ProductKind.VPN, title="VPN plan", price=1000)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    await tg.click(texts.BTN_SHOP)
    assert "محصولی موجود نیست" in tg.screen().text
    assert tg.screen().labels() == [common.BTN_BACK]


async def test_product_details_screen(tg, app, session, fake_panel):
    await setup_shop(session, app)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    await tg.click(texts.BTN_SHOP)
    assert any(label == f"{PRODUCT_TITLE} - 700,000 تومان" for label in tg.screen().labels())
    await tg.click(PRODUCT_TITLE)
    text = tg.screen().text
    for part in ("500 گیگ", "100 کاربر", "Marzban", "30 روز", "700,000 تومان", texts.DELIVERY_AUTO, "پشتیبانی 24 ساعته"):
        assert part in text
    styles = {b.text: b.style for b in tg.screen().buttons()}
    assert styles == {texts.BTN_BUY: "success", common.BTN_DISCOUNT: "primary", common.BTN_BACK: "danger"}


async def test_inactive_or_unsupported_panel_means_manual_delivery(tg, app, session, fake_panel):
    await setup_shop(session, app, panel_active=False)
    await open_product(tg)
    assert texts.DELIVERY_MANUAL in tg.screen().text
    await tg.click(texts.BTN_BUY)
    assert "پیش‌فاکتور" in tg.screen().text  # no username step
    await tg.click(texts.BTN_PAY)
    assert "اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود" in tg.screen().text
    assert fake_panel.calls == []
    notice = admin_texts(tg.session)[-1]
    assert "غیرفعال است" in notice


# ---------------------------------------------------------------- automatic delivery


async def test_automatic_delivery_success(tg, app, session, fake_panel, mock_session):
    panel, product = await setup_shop(session, app)
    panel_id = panel.id
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    assert "انتخاب نام کاربری" in tg.screen().text
    assert {b.text: b.style for b in tg.screen().buttons()} == {
        texts.BTN_RANDOM_NAME: "success",
        common.BTN_CANCEL: "danger",
    }

    for bad in ("ali_", "tele@", "محسن", "a b"):
        await tg.send(bad)
        assert "معتبر نیست" in tg.screen().text
        assert common.BTN_CANCEL in tg.screen().labels()
    await tg.send("Ali12")
    assert "انتخاب رمز عبور پنل" in tg.screen().text and texts.BTN_USER_RANDOM_PASSWORD in tg.screen().labels()
    await tg.send("short")
    assert texts.PASSWORD_INVALID in tg.screen().text
    await tg.send("My.Pass-2026")
    confirm = tg.screen()
    assert "پیش‌فاکتور" in confirm.text and "<code>ali12</code>" in confirm.text
    assert texts.CONFIRM_PASSWORD_OWN in confirm.text and "My.Pass-2026" not in confirm.text
    assert texts.DELIVERY_AUTO in confirm.text and "1,000,000 تومان" in confirm.text

    await tg.click(texts.BTN_PAY)
    screen = tg.screen()
    assert "پنل نمایندگی شما آماده است" in screen.text
    call = fake_panel.calls[0]
    assert call["username"] == "ali12"
    assert call["data_limit_bytes"] == 500 * GIB and call["users_limit"] == 100
    assert call["password"] == "My.Pass-2026"  # the password the user chose
    assert f"<tg-spoiler><code>{call['password']}</code></tg-spoiler>" in screen.text
    assert "<code>https://panel.example.com/dashboard</code>" in screen.text
    assert screen.find(texts.BTN_LOGIN).url == "https://panel.example.com/dashboard"
    assert screen.find(texts.BTN_VIEW_ACCOUNT).callback_data == ServiceCB(kind="reseller", id=1, action="view").pack()

    service, account = await only_service(session)
    assert service.status == ServiceStatus.ACTIVE.value
    assert account.auto and account.delivered_at is not None and account.panel_id == panel_id
    assert account.username == "ali12"
    assert account.password_enc != call["password"] and app.cipher.decrypt(account.password_enc) == call["password"]
    expected = datetime.now(timezone.utc) + timedelta(days=30)
    assert abs((service.expires_at - expected).total_seconds()) < 120
    assert await balance_of(session) == 300_000
    invoice = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.PURCHASE.value))).scalar_one()
    assert invoice.service_id == service.id and invoice.amount == 700_000

    notes = admin_texts(mock_session)
    assert notes and "تحویل خودکار" in notes[-1] and "ali12" in notes[-1]
    assert call["password"] not in notes[-1]


async def test_random_username_button(tg, app, session, fake_panel):
    await setup_shop(session, app)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_RANDOM_NAME)
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    assert "پیش‌فاکتور" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    _, account = await only_service(session)
    assert account.username == fake_panel.calls[0]["username"]
    from app.utils.codes import valid_username

    assert valid_username(account.username)


async def test_username_already_used_on_panel_is_refused(tg, app, session, fake_panel):
    panel, product = await setup_shop(session, app)
    await make_user(session, 7777)
    await make_reseller(session, app, product, user_id=7777, username="ali12", panel_id=panel.id)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    assert "قبلاً گرفته شده" in tg.screen().text


async def test_user_exists_retries_with_random_names(tg, app, session, fake_panel):
    await setup_shop(session, app)
    fake_panel.taken = {"ali12"}
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    assert len(fake_panel.calls) == 2
    service, account = await only_service(session)
    assert service.status == ServiceStatus.ACTIVE.value
    assert account.username == fake_panel.calls[1]["username"] != "ali12"
    assert account.username.startswith("ali12")


async def test_user_exists_after_two_retries_falls_back_to_manual(tg, app, session, fake_panel, mock_session):
    await setup_shop(session, app)
    fake_panel.error = UserExists("taken")
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    assert len(fake_panel.calls) == 3  # requested name + 2 random retries
    assert "اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود" in tg.screen().text
    service, account = await only_service(session)
    assert service.status == ServiceStatus.PENDING.value and account.delivered_at is None
    assert account.username == "ali12"  # the requested name is kept for the admin
    assert "تکراری" in admin_texts(mock_session)[-1]


async def test_not_supported_falls_back_then_retry_automatic(tg, admin, app, session, fake_panel, mock_session):
    await setup_shop(session, app)
    fake_panel.error = NotSupported("no admin api")
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)

    screen = tg.screen()
    assert "سفارش ثبت شد" in screen.text
    assert "اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود" in screen.text
    assert await balance_of(session) == 300_000
    service, _ = await only_service(session)
    assert service.status == ServiceStatus.PENDING.value

    notification = admin.screen_with(texts.BTN_DELIVER)
    assert "امکان ساخت اکانت ادمین" in notification.text and "ali12" in notification.text
    styles = {b.text: b.style for b in notification.buttons()}
    assert styles == {texts.BTN_DELIVER: "success", texts.BTN_RETRY_AUTO: "primary", texts.BTN_REJECT: "danger"}

    fake_panel.error = None
    await admin.click(texts.BTN_RETRY_AUTO)
    assert "تحویل خودکار انجام شد" in admin.screen().text
    service, account = await fetch(session, service.id)
    assert service.status == ServiceStatus.ACTIVE.value and account.auto and account.delivered_by == ADMIN_ID
    password = fake_panel.calls[-1]["password"]
    user_msg = tg.screen()
    assert "تحویل داده شد" in user_msg.text and f"<tg-spoiler><code>{password}</code></tg-spoiler>" in user_msg.text
    assert user_msg.find(texts.BTN_LOGIN).url == "https://panel.example.com/dashboard"

    # A second retry / manual delivery on the stale order is refused.
    await admin.click_data(AdminResellerCB(action="retry", id=service.id))
    await admin.click_data(AdminResellerCB(action="deliver", id=service.id))
    assert admin.alerts()[-2:] == [texts.ALREADY_DELIVERED, texts.ALREADY_DELIVERED]
    assert len(fake_panel.calls) == 2


async def test_retry_failure_shows_reason(tg, admin, app, session, fake_panel):
    await setup_shop(session, app)
    fake_panel.error = PanelError("HTTP 502 <Bad Gateway>")
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    assert "HTTP 502 &lt;Bad Gateway&gt;" in admin.screen_with(texts.BTN_DELIVER).text
    await admin.click(texts.BTN_RETRY_AUTO)
    screen = admin.screen()
    assert "دوباره ناموفق بود" in screen.text and texts.BTN_DELIVER in screen.labels()
    service, _ = await only_service(session)
    assert service.status == ServiceStatus.PENDING.value


async def test_timeout_falls_back(tg, app, session, fake_panel, monkeypatch, mock_session):
    import asyncio

    from app.handlers.user import reseller as user_reseller

    await setup_shop(session, app)
    monkeypatch.setattr(user_reseller, "API_TIMEOUT", 0.05)

    async def slow(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(fake_panel, "create_admin", slow)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    assert "پاسخ نداد" in admin_texts(mock_session)[-1]


async def test_delivered_meanwhile_discards_created_admin(tg, app, session, fake_panel):
    """If the order is closed while the API call runs, the panel account is deleted again."""
    _, product = await setup_shop(session, app)
    service = await make_reseller(session, app, product, status=ServiceStatus.PENDING, delivered=False)
    from app.handlers.user import reseller as user_reseller

    async def cancel_during_call(username, password, **kwargs):
        async with app.session_factory() as other:
            row = await other.get(Service, service.id)
            row.status = ServiceStatus.CANCELLED.value
            await other.commit()
        fake_panel.calls.append({"username": username})
        from app.services.panels.base import AdminAccount

        return AdminAccount(username, password, "https://panel.example.com")

    fake_panel.create_admin = cancel_during_call
    async with app.session_factory() as s:
        result = await user_reseller.deliver_automatically(app, s, service.id)
    assert not result.ok and result.closed
    assert fake_panel.deleted == ["ali12"]
    _, account = await fetch(session, service.id)
    assert account.delivered_at is None and account.password_enc is None


# ---------------------------------------------------------------- manual products, discount, money


async def test_manual_product_purchase_with_discount_and_referral(tg, app, session, fake_panel, mock_session):
    await make_user(session, 4242, full_name="Inviter")
    await setup_shop(session, app, auto=False, referred_by=4242)
    session.add(DiscountCode(code="RES10", percent=10, kind="reseller"))
    await session.commit()
    await open_product(tg)
    assert texts.DELIVERY_MANUAL in tg.screen().text
    await tg.click(common.BTN_DISCOUNT)
    assert common.ENTER_DISCOUNT in tg.screen().text
    await tg.send("WRONG")
    assert common.DISCOUNT_ERRORS["not_found"] in tg.screen().text
    assert common.BTN_CANCEL in tg.screen().labels()
    await tg.send("res10")
    text = tg.screen().text
    assert "RES10" in text and "70,000 تومان" in text and "630,000 تومان" in text

    await tg.click(texts.BTN_BUY)
    confirm = tg.screen().text
    assert "630,000 تومان" in confirm and "نام کاربری" not in confirm
    await tg.click(texts.BTN_PAY)
    assert "اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود" in tg.screen().text
    assert await balance_of(session) == 370_000
    assert await balance_of(session, 4242) == 63_000  # 10% referral commission
    assert any(int(r.chat_id) == 4242 and "پورسانت" in msg_text(r) for r in tg.sent(TEXT_METHODS))

    notification = tg.session.chat_messages(ADMIN_ID)[-1]
    assert texts.REASON_MANUAL in notification.text
    assert texts.BTN_RETRY_AUTO not in notification.labels()  # nothing to retry on
    service, account = await only_service(session)
    assert service.price == 630_000 and account.panel_id is None and account.username is None


async def test_insufficient_balance_leaves_nothing_behind(tg, app, session, fake_panel):
    await setup_shop(session, app, auto=False, balance=100_000)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_PAY)
    screen = tg.screen()
    assert "موجودی کیف پول کافی نیست" in screen.text and "600,000 تومان" in screen.text
    assert common.BTN_TOPUP_MISSING in screen.labels()
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0
    assert await balance_of(session) == 100_000


async def test_double_click_on_pay_buys_once(tg, app, session, fake_panel):
    _, product = await setup_shop(session, app, auto=False)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_PAY)
    await tg.click_data(ResellerCB(action="pay", id=product.id))
    assert texts.ORDER_EXPIRED in tg.alerts()
    await only_service(session)
    assert await balance_of(session) == 300_000


async def test_pay_without_invoice_is_refused(tg, app, session, fake_panel):
    _, product = await setup_shop(session, app, auto=False)
    await tg.send("/start")
    await tg.click_data(ResellerCB(action="pay", id=product.id))
    assert texts.ORDER_EXPIRED in tg.alerts()
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0


async def test_inactive_product_cannot_be_bought(tg, app, session, fake_panel):
    _, product = await setup_shop(session, app, auto=False)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    product.is_active = False
    await session.commit()
    await tg.click(texts.BTN_PAY)
    assert texts.PRODUCT_UNAVAILABLE in tg.alerts()
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0


# ---------------------------------------------------------------- my accounts / view / ownership


async def test_my_accounts_list_and_view(tg, app, session):
    _, product = await setup_shop(session, app, auto=False)
    active = await make_reseller(session, app, product, expires_at=datetime.now(timezone.utc) + timedelta(days=10))
    pending = await make_reseller(session, app, product, status=ServiceStatus.PENDING, delivered=False)
    await make_reseller(session, app, product, status=ServiceStatus.CANCELLED, delivered=False)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    await tg.click(texts.BTN_MY_ACCOUNTS)
    labels = tg.screen().labels()
    assert len(labels) == 3  # cancelled orders are hidden; + back
    assert any(f"#{active.id}" in label and label.endswith("✅") for label in labels)
    assert any(f"#{pending.id}" in label and label.endswith("⏳") for label in labels)

    await tg.click(f"#{active.id}")
    screen = tg.screen()
    assert "<tg-spoiler><code>Secret123</code></tg-spoiler>" in screen.text
    assert "<code>ali12</code>" in screen.text and "از مرورگر کروم" in screen.text
    assert "روز مانده" in screen.text
    assert screen.find(texts.BTN_LOGIN).url == "https://panel.example.com/dashboard"
    assert screen.find(texts.BTN_RENEW).style == "success"
    await tg.click(common.BTN_BACK)

    await tg.click(f"#{pending.id}")
    screen = tg.screen()
    assert texts.STATUS_PENDING in screen.text and "Secret123" not in screen.text
    assert texts.BTN_LOGIN not in screen.labels() and texts.BTN_RENEW not in screen.labels()


async def test_foundation_my_services_opens_reseller_view(tg, app, session):
    _, product = await setup_shop(session, app, auto=False)
    service = await make_reseller(session, app, product)
    await tg.send("/start")
    await tg.click(common.BTN_MY_SERVICES)
    await tg.click(PRODUCT_TITLE)
    assert "جزئیات پنل نمایندگی" in tg.screen().text
    assert ServiceCB(kind="reseller", id=service.id).pack() == ServiceCB(kind="reseller", id=service.id, action="view").pack()


async def test_other_user_cannot_view_or_renew(tg, app, session):
    _, product = await setup_shop(session, app, auto=False)
    service = await make_reseller(session, app, product, expires_at=datetime.now(timezone.utc) + timedelta(days=3))
    intruder = tg.as_user(6001, first_name="Eve")
    await make_user(session, 6001, balance=5_000_000)
    await intruder.send("/start")
    for action in ("view", "renew"):
        await intruder.click_data(ServiceCB(kind="reseller", id=service.id, action=action))
    await intruder.click_data(ResellerCB(action="rdisc", id=service.id))
    await intruder.click_data(ResellerCB(action="rpay", id=service.id))
    assert intruder.alerts().count(common.NOT_ALLOWED) == 3
    assert texts.ORDER_EXPIRED in intruder.alerts()
    assert all("Secret123" not in t for t in intruder.texts())
    assert await balance_of(session, 6001) == 5_000_000
    # a VPN service id is not a reseller service
    vpn = await make_reseller(session, app, product)
    vpn_row = await session.get(Service, vpn.id)
    vpn_row.kind = "vpn"
    await session.commit()
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="reseller", id=vpn.id, action="view"))
    assert common.NOT_FOUND in tg.alerts()


# ---------------------------------------------------------------- renewal


async def test_renew_extends_and_resets_reminders(tg, admin, app, session, mock_session):
    _, product = await setup_shop(session, app, auto=False)
    old_expiry = datetime.now(timezone.utc) + timedelta(days=2)
    service = await make_reseller(session, app, product, expires_at=old_expiry, reminders_sent=[3])
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="reseller", id=service.id, action="view"))
    await tg.click(texts.BTN_RENEW)
    screen = tg.screen()
    assert "تمدید پنل نمایندگی" in screen.text and "30 روز" in screen.text and "700,000 تومان" in screen.text
    assert {b.text: b.style for b in screen.buttons()} == {
        texts.BTN_RENEW_PAY: "success",
        common.BTN_DISCOUNT: "primary",
        common.BTN_BACK: "danger",
    }
    await tg.click(texts.BTN_RENEW_PAY)
    assert "تمدید شد" in tg.screen().text
    await tg.click_data(ResellerCB(action="rpay", id=service.id))  # double click
    assert texts.ORDER_EXPIRED in tg.alerts()

    row, _ = await fetch(session, service.id)
    assert abs((row.expires_at - (old_expiry + timedelta(days=30))).total_seconds()) < 5
    assert row.reminders_sent == [] and row.status == ServiceStatus.ACTIVE.value
    assert await balance_of(session) == 300_000
    renewal = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.RENEWAL.value))).scalars().all()
    assert len(renewal) == 1 and renewal[0].service_id == service.id
    assert any("تمدید پنل نمایندگی" in t for t in admin_texts(mock_session))


async def test_renew_expired_service_with_discount(tg, app, session):
    _, product = await setup_shop(session, app, auto=False)
    session.add(DiscountCode(code="RENEW50", percent=50))
    await session.commit()
    service = await make_reseller(
        session, app, product, status=ServiceStatus.EXPIRED, expires_at=datetime.now(timezone.utc) - timedelta(days=5)
    )
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="reseller", id=service.id, action="renew"))
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("nope")
    assert common.DISCOUNT_ERRORS["not_found"] in tg.screen().text
    await tg.send("renew50")
    assert "350,000 تومان" in tg.screen().text
    await tg.click(texts.BTN_RENEW_PAY)
    row, _ = await fetch(session, service.id)
    assert row.status == ServiceStatus.ACTIVE.value
    expected = datetime.now(timezone.utc) + timedelta(days=30)
    assert abs((row.expires_at - expected).total_seconds()) < 120
    assert await balance_of(session) == 650_000


async def test_renew_refused_for_pending_unlimited_and_insufficient(tg, app, session):
    _, product = await setup_shop(session, app, auto=False, balance=1000)
    pending = await make_reseller(session, app, product, status=ServiceStatus.PENDING, delivered=False)
    unlimited = await make_reseller(session, app, product, expires_at=None)
    soon = await make_reseller(session, app, product, expires_at=datetime.now(timezone.utc) + timedelta(days=1))
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="reseller", id=pending.id, action="renew"))
    await tg.click_data(ServiceCB(kind="reseller", id=unlimited.id, action="renew"))
    assert texts.RENEW_NOT_ALLOWED["pending"] in tg.alerts()
    assert texts.RENEW_NOT_ALLOWED["unlimited"] in tg.alerts()
    await tg.click_data(ServiceCB(kind="reseller", id=soon.id, action="renew"))
    await tg.click(texts.BTN_RENEW_PAY)
    assert "موجودی کیف پول کافی نیست" in tg.screen().text
    assert (await session.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0


async def test_menu_entry_and_back_navigation(tg):
    await tg.send("/start")
    await tg.click_data(MenuCB(action="reseller"))
    await tg.click(texts.BTN_MY_ACCOUNTS)
    assert "هنوز پنل نمایندگی ندارید" in tg.screen().text
    assert texts.BTN_SHOP in tg.screen().labels()
    await tg.click(common.BTN_BACK)
    await tg.click(common.BTN_BACK)
    assert common.BTN_WALLET in tg.screen().labels()


def test_reseller_account_row_has_no_plain_password_column():
    assert "password" not in ResellerAccount.__table__.columns



async def test_hmpanel_reseller_is_delivered_automatically_with_expiry(tg, app, session, fake_panel):
    """HMPanel resellers are created through its admin API (username/password login), with the period."""
    from datetime import UTC, datetime, timedelta

    from app.db.enums import PanelType

    await setup_shop(session, app, panel_type=PanelType.HMPANEL.value, days=30)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("shop12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    assert "پنل نمایندگی شما آماده است" in tg.screen().text
    assert fake_panel.calls[0]["username"] == "shop12"
    expected = datetime.now(UTC) + timedelta(days=30)
    assert abs((fake_panel.expire_at - expected).total_seconds()) < 120


async def test_password_message_is_deleted_and_strict_panels_need_strong_passwords(tg, app, session, fake_panel, mock_session):
    from aiogram.methods import DeleteMessage

    from app.db.enums import PanelType
    from app.handlers.user.reseller import valid_panel_password

    assert valid_panel_password("abcdefgh") and not valid_panel_password("abc def gh")
    assert not valid_panel_password("abcdefgh", PanelType.PASARGUARD.value)
    assert valid_panel_password("AbCd12!xyzwq", PanelType.PASARGUARD.value)
    await setup_shop(session, app, panel_type=PanelType.PASARGUARD.value)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    assert "رمز قوی" in tg.screen().text
    await tg.send("abcdefgh")
    assert texts.PASSWORD_INVALID in tg.screen().text
    assert any(isinstance(r, DeleteMessage) for r in mock_session.requests)
    await tg.send("AbCd12!xyzwq")
    await tg.click(texts.BTN_PAY)
    assert fake_panel.calls[0]["password"] == "AbCd12!xyzwq"


async def test_reseller_sees_remaining_traffic_and_users(tg, app, session, fake_panel):
    from app.services.panels.base import AdminUsage, PanelError as Err

    await setup_shop(session, app)  # 500 GB / 100 users plan
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_RANDOM_NAME)
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    service, _ = await only_service(session)
    await tg.click_data(ServiceCB(kind="reseller", id=service.id, action="view"))
    assert texts.BTN_USAGE in tg.screen().labels()

    # Marzban-like panel: usage and users only; the limits come from the plan
    fake_panel.usage = AdminUsage(used_bytes=120 * GIB, users_total=23, users_active=20)
    await tg.click(texts.BTN_USAGE)
    text = tg.screen().text
    assert "حجم کل: <b>500 گیگ</b>" in text and "مصرف‌شده: <b>120 گیگ</b>" in text
    assert "باقی‌مانده: <b>380 گیگ</b>" in text and "24٪" in text
    assert "ساخته‌شده: <b>23</b> از 100" in text and "فعال: <b>20</b>" in text and "<b>77</b> کاربر دیگر" in text
    assert texts.USAGE_PLAN_NOTE.strip() in text
    assert texts.BTN_USAGE_REFRESH in tg.screen().labels()

    fake_panel.usage = Err("down")
    await tg.click(texts.BTN_USAGE_REFRESH)
    assert "اطلاعات از پنل دریافت نشد" in tg.screen().text
