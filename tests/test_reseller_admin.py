"""Reseller panels — admin flows: products CRUD FSM, manual delivery FSM, refund, accounts, description."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import DeleteMessage, SendMessage
from aiogram.types import MessageEntity
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, PanelType, ProductKind, ServiceStatus
from app.db.models import Admin, Invoice, Product, Service, User
from app.handlers.user.reseller import DELIVERY_LOCK
from app.keyboards.common import AdminCB, ServiceCB
from app.keyboards.reseller import AdminResellerCB, ResellerCB
from app.services.panels.base import PanelError
from app.services.settings import K
from app.texts import common
from app.texts import reseller as texts
from app.ui.buttons import MAX_LABEL
from tests.factories import make_panel, make_product, make_user
from tests.test_reseller_fixtures import (  # noqa: F401  (fake_panel is a fixture)
    ADMIN_ID,
    PRODUCT_TITLE,
    USER_ID,
    fake_panel,
    fetch,
    make_reseller,
    only_service,
    open_product,
    setup_shop,
)
from tests.tg import TEXT_METHODS, msg_text

A = AdminResellerCB


async def balance_of(session, user_id: int = USER_ID) -> int:
    return (await session.execute(select(User.balance).where(User.id == user_id))).scalar_one()


async def buy_pending_order(tg, app, session, fake_panel, *, error: Exception | None = None) -> int:
    """User buys an automatic product whose panel API fails -> PENDING order. Returns the service id."""
    await setup_shop(session, app)
    fake_panel.error = error or PanelError("HTTP 502")
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.click(texts.BTN_USER_RANDOM_PASSWORD)
    await tg.click(texts.BTN_PAY)
    service, _ = await only_service(session)
    assert service.status == ServiceStatus.PENDING.value
    return service.id


def styles(screen) -> dict[str, str]:
    return {b.text: b.style for b in screen.buttons()}


# ---------------------------------------------------------------- static checks


def test_button_labels_and_callback_sizes():
    for name in dir(texts):
        if name.startswith("BTN_"):
            assert len(getattr(texts, name)) <= MAX_LABEL, name
    for cb in (
        A(action="pdelok", id=10**12, arg="description"),
        A(action="d_sugg", id=10**12),
        ResellerCB(action="accts", id=10**12),
        ServiceCB(kind="reseller", id=10**12, action="renew"),
    ):
        assert len(cb.pack().encode()) <= 64


async def test_regular_user_cannot_use_admin_callbacks(tg, app, session, fake_panel):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    await tg.click_data(A(action="deliver", id=service_id))
    await tg.click_data(AdminCB(section="reseller"))
    assert all("تحویل پنل نمایندگی" not in t for t in tg.texts())
    service, _ = await fetch(session, service_id)
    assert service.status == ServiceStatus.PENDING.value


# ---------------------------------------------------------------- admin home


async def test_admin_home_counts(admin, app, session, fake_panel, tg):
    await buy_pending_order(tg, app, session, fake_panel)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="reseller"))
    screen = admin.screen()
    assert "مدیریت پنل نمایندگی" in screen.text and "در انتظار تحویل: <b>1</b>" in screen.text
    assert "1 فعال از 1" in screen.text
    assert styles(screen)[common.BTN_BACK] == "danger"
    back = screen.find(common.BTN_BACK)
    assert back.callback_data == AdminCB(section="home").pack()
    await admin.click(texts.BTN_ADMIN_PENDING)
    assert "1 سفارش منتظر تحویل" in admin.screen().text
    await admin.click("#1")
    assert "در انتظار" in admin.screen().text and texts.BTN_DELIVER in admin.screen().labels()


# ---------------------------------------------------------------- manual delivery FSM


async def test_manual_delivery_fsm_full(tg, admin, app, session, fake_panel, mock_session):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    await admin.click(texts.BTN_DELIVER)  # from the notification
    screen = admin.screen()
    assert "مرحله 1 از 4" in screen.text and "https://panel.example.com" in screen.text
    assert styles(screen) == {texts.BTN_USE_SUGGESTED: "success", common.BTN_CANCEL: "danger"}

    await admin.send("panel.example.com")
    assert texts.ERR_URL in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("https://reseller.example.com:8443/dashboard/")
    assert "مرحله 2 از 4" in admin.screen().text and "ali12" in admin.screen().text
    await admin.send("bad name")
    assert texts.ERR_ADMIN_USERNAME in admin.screen().text
    await admin.click(texts.BTN_USE_REQUESTED)
    assert "مرحله 3 از 4" in admin.screen().text

    before = len(mock_session.requests)
    await admin.send("abc")  # too short
    assert texts.ERR_PASSWORD in admin.screen().text
    await admin.send("Str0ngPass99")
    deletes = [r for r in mock_session.requests[before:] if isinstance(r, DeleteMessage) and int(r.chat_id) == ADMIN_ID]
    user_message_deletes = [r for r in deletes if r.message_id < 1000]  # admin's own messages (bot ids start at 1000)
    assert len(user_message_deletes) == 2  # the rejected and the accepted password were both removed
    assert "مرحله 4 از 4" in admin.screen().text
    assert styles(admin.screen()) == {common.BTN_SKIP: "primary", common.BTN_CANCEL: "danger"}
    await admin.click(common.BTN_SKIP)

    confirm = admin.screen()
    assert "تایید تحویل پنل" in confirm.text
    assert "<tg-spoiler><code>Str0ngPass99</code></tg-spoiler>" in confirm.text
    assert styles(confirm) == {texts.BTN_CONFIRM_DELIVERY: "success", common.BTN_CANCEL: "danger"}
    await admin.send("hello")
    assert texts.ERR_CHOOSE_BUTTON in admin.screen().text
    await admin.click(texts.BTN_CONFIRM_DELIVERY)
    assert "با موفقیت تحویل داده شد" in admin.screen().text

    service, account = await fetch(session, service_id)
    assert service.status == ServiceStatus.ACTIVE.value
    assert account.delivered_by == ADMIN_ID and not account.auto and account.delivered_at is not None
    assert account.panel_url == "https://reseller.example.com:8443/dashboard/" and account.username == "ali12"
    assert account.password_enc != "Str0ngPass99" and app.cipher.decrypt(account.password_enc) == "Str0ngPass99"

    note = tg.screen()
    assert "تحویل داده شد" in note.text and "<tg-spoiler><code>Str0ngPass99</code></tg-spoiler>" in note.text
    await tg.click(texts.BTN_VIEW_ACCOUNT)
    view = tg.screen()
    assert "<tg-spoiler><code>Str0ngPass99</code></tg-spoiler>" in view.text
    assert view.find(texts.BTN_LOGIN).url == "https://reseller.example.com:8443/dashboard/"

    await admin.click_data(A(action="deliver", id=service_id))
    await admin.click_data(A(action="reject", id=service_id))
    assert admin.alerts()[-2:] == [texts.ALREADY_DELIVERED, texts.ALREADY_DELIVERED]


async def test_two_admins_cannot_deliver_twice(tg, admin, app, session, fake_panel, mock_session):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    session.add(Admin(user_id=1001, added_by=ADMIN_ID))
    await session.commit()
    app.invalidate_admins()
    second = tg.as_user(1001, first_name="Admin2")

    async def fill(client, password: str) -> None:
        await client.click_data(A(action="deliver", id=service_id))
        await client.send("https://p.example.com")
        await client.send(f"user{client.user_id}")
        await client.send(password)
        await client.click(common.BTN_SKIP)

    await fill(admin, "FirstPass1")
    await fill(second, "SecondPass2")
    await admin.click(texts.BTN_CONFIRM_DELIVERY)
    await second.click(texts.BTN_CONFIRM_DELIVERY)
    assert texts.ALREADY_DELIVERED in second.alerts()
    _, account = await fetch(session, service_id)
    assert account.username == "user1000" and app.cipher.decrypt(account.password_enc) == "FirstPass1"
    deliveries = [r for r in tg.sent(TEXT_METHODS, chat_id=USER_ID) if "تحویل داده شد" in msg_text(r)]
    assert len(deliveries) == 1


async def test_delivery_blocked_while_automatic_delivery_runs(tg, admin, app, session, fake_panel):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    await app.redis.set(DELIVERY_LOCK.format(id=service_id), "1", ex=60)
    await admin.click_data(A(action="deliver", id=service_id))
    await admin.click_data(A(action="reject", id=service_id))
    assert admin.alerts()[-2:] == [texts.DELIVERY_BUSY, texts.DELIVERY_BUSY]


async def test_cancel_and_random_password_in_delivery(tg, admin, app, session, fake_panel):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    await admin.click_data(A(action="deliver", id=service_id))
    await admin.click(texts.BTN_USE_SUGGESTED)
    await admin.send("reseller7")
    await admin.click(texts.BTN_RANDOM_PASSWORD)
    await admin.send("لطفاً از مرورگر کروم استفاده کنید")
    assert "تایید تحویل پنل" in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    assert f"اکانت نمایندگی #{service_id}" in admin.screen().text
    # the cancelled form no longer accepts input / confirmation
    await admin.click_data(A(action="d_ok", id=service_id))
    assert texts.FORM_EXPIRED in admin.alerts()
    service, _ = await fetch(session, service_id)
    assert service.status == ServiceStatus.PENDING.value


# ---------------------------------------------------------------- reject + refund


async def test_reject_and_refund(tg, admin, app, session, fake_panel):
    service_id = await buy_pending_order(tg, app, session, fake_panel)
    assert await balance_of(session) == 300_000
    await admin.click(texts.BTN_REJECT)
    assert "700,000 تومان" in admin.screen().text
    await admin.send("ab")
    assert texts.ERR_REASON in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("ظرفیت پنل تکمیل شده است")
    confirm = admin.screen()
    assert "تایید رد سفارش" in confirm.text and "ظرفیت پنل تکمیل شده است" in confirm.text
    assert styles(confirm) == {texts.BTN_CONFIRM_REFUND: "success", common.BTN_CANCEL: "danger"}
    await admin.click(texts.BTN_CONFIRM_REFUND)
    assert f"سفارش #{service_id} لغو شد" in admin.screen().text

    await admin.click_data(A(action="rj_ok", id=service_id))  # double click
    assert texts.FORM_EXPIRED in admin.alerts()
    assert await balance_of(session) == 1_000_000
    service, _ = await fetch(session, service_id)
    assert service.status == ServiceStatus.CANCELLED.value and service.admin_note == "ظرفیت پنل تکمیل شده است"
    refunds = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.REFUND.value))).scalars().all()
    assert len(refunds) == 1 and refunds[0].amount == 700_000 and refunds[0].service_id == service_id
    assert any("سفارش پنل نمایندگی لغو شد" in t and "ظرفیت پنل" in t for t in tg.texts())

    await admin.click_data(A(action="deliver", id=service_id))
    await admin.click_data(A(action="retry", id=service_id))
    assert admin.alerts()[-2:] == [texts.NOT_PENDING, texts.NOT_PENDING]


# ---------------------------------------------------------------- products CRUD


async def test_product_add_fsm_with_automatic_delivery(admin, app, session):
    panel = await make_panel(session, app, name="Germany", type=PanelType.PASARGUARD.value)
    await make_panel(session, app, name="XUI", type=PanelType.XUI.value)  # cannot create admins
    await make_panel(session, app, name="Off", type=PanelType.MARZBAN.value, is_active=False)
    panel_id = panel.id
    await admin.send("/start")
    await admin.click_data(AdminCB(section="reseller"))
    await admin.click(texts.BTN_ADMIN_PRODUCTS)
    assert "هنوز محصولی ثبت نشده" in admin.screen().text
    await admin.click(texts.BTN_ADD_PRODUCT)
    assert "مرحله 1 از 8" in admin.screen().text

    await admin.send("a")
    assert texts.ERR_TITLE in admin.screen().text
    await admin.send("نمایندگی طلایی")
    await admin.send("abc")
    assert "عدد صحیح" in admin.screen().text and texts.BTN_UNLIMITED in admin.screen().labels()
    await admin.send("۵۰۰")
    await admin.click(texts.BTN_UNLIMITED)  # users
    screen = admin.screen()
    assert "مرحله 4 از 8" in screen.text
    labels = screen.labels()
    assert "خودکار روی Germany ⚡" in labels and texts.BTN_MANUAL_DELIVERY in labels
    assert not any("XUI" in label or "Off" in label for label in labels)
    await admin.send("whatever")
    assert texts.ERR_CHOOSE_BUTTON in admin.screen().text
    await admin.click("خودکار روی Germany")
    assert "Pasarguard" in admin.screen().text and texts.BTN_USE_SUGGESTED in admin.screen().labels()
    await admin.click(texts.BTN_USE_SUGGESTED)
    await admin.send("99999")
    assert "عدد صحیح" in admin.screen().text
    await admin.send("30")
    await admin.send("500")
    assert texts.ERR_PRICE in admin.screen().text
    await admin.send("1,500,000")
    assert common.BTN_SKIP in admin.screen().labels()
    await admin.click(common.BTN_SKIP)
    confirm = admin.screen()
    assert "خلاصه‌ی محصول جدید" in confirm.text and "خودکار روی «Germany»" in confirm.text
    assert "1,500,000 تومان" in confirm.text and "500 گیگ" in confirm.text
    await admin.click(texts.BTN_SAVE_PRODUCT)
    assert texts.PRODUCT_SAVED in admin.screen().text
    await admin.click_data(A(action="f_save"))  # double click
    assert texts.FORM_EXPIRED in admin.alerts()

    products = (await session.execute(select(Product).where(Product.kind == ProductKind.RESELLER.value))).scalars().all()
    assert len(products) == 1
    product = products[0]
    assert product.title == "نمایندگی طلایی" and product.price == 1_500_000 and product.days == 30
    assert product.panel_id == panel_id and product.is_active
    assert product.specs == {"traffic_gb": 500, "users": 0, "panel_type": "Pasarguard"}


async def test_product_add_manual_with_description_and_cancel(admin, app, session):
    await admin.send("/start")
    await admin.click_data(A(action="padd"))
    await admin.send("پنل اقتصادی")
    await admin.click(texts.BTN_UNLIMITED)
    await admin.send("50")
    assert "Marzban، Pasarguard یا HMPanel فعالی ثبت نشده" in admin.screen().text
    await admin.click(texts.BTN_MANUAL_DELIVERY)
    assert texts.BTN_USE_SUGGESTED not in admin.screen().labels()
    await admin.send("Marzban")
    await admin.click(texts.BTN_UNLIMITED)
    await admin.send("250000")
    await admin.send_message_object(text="ویژه همکاران", entities=[MessageEntity(type="bold", offset=0, length=4)])
    assert "<b>ویژه</b> همکاران" in admin.screen().text
    await admin.click(texts.BTN_SAVE_PRODUCT)
    product = (await session.execute(select(Product))).scalar_one()
    assert product.panel_id is None and product.days == 0 and product.description == "<b>ویژه</b> همکاران"
    assert product.specs == {"traffic_gb": 0, "users": 50, "panel_type": "Marzban"}

    # cancelling a new form keeps nothing
    await admin.click_data(A(action="padd"))
    await admin.send("محصول لغو شده")
    await admin.click(common.BTN_CANCEL)
    await admin.send("متن بعد از لغو")  # not captured by the form anymore
    assert (await session.execute(select(func.count()).select_from(Product))).scalar_one() == 1


async def test_product_edit_toggle_delete(admin, tg, app, session):
    panel = await make_panel(session, app, name="Main")
    product = await make_product(
        session, ProductKind.RESELLER, title="قدیمی", price=100_000, days=30, specs={"traffic_gb": 10, "users": 5}
    )
    product_id, panel_id = product.id, panel.id
    await admin.send("/start")
    await admin.click_data(A(action="prod", id=product_id))
    detail = admin.screen()
    assert "قدیمی" in detail.text and texts.ADMIN_DELIVERY_MANUAL in detail.text
    assert styles(detail)[texts.BTN_DELETE_PRODUCT] == "danger" and styles(detail)[texts.BTN_DEACTIVATE] == "danger"

    await admin.click(texts.BTN_EDIT_PRICE)
    assert "100,000 تومان" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("ten")
    assert texts.ERR_PRICE in admin.screen().text
    await admin.send("800,000")
    assert texts.PRODUCT_UPDATED in admin.screen().text and "800,000 تومان" in admin.screen().text

    await admin.click(texts.BTN_EDIT_USERS)
    await admin.click(texts.BTN_UNLIMITED)
    await admin.click(texts.BTN_EDIT_TITLE)
    await admin.send("جدید")
    await admin.click(texts.BTN_EDIT_DELIVERY)
    await admin.click("خودکار روی Main")
    assert "خودکار روی «Main»" in admin.screen().text
    await admin.click(texts.BTN_EDIT_PANEL_TYPE)
    await admin.click(texts.BTN_USE_SUGGESTED)
    await admin.click(texts.BTN_EDIT_DESCRIPTION)
    await admin.send("توضیح تازه")
    await admin.click(texts.BTN_EDIT_DESCRIPTION)
    await admin.click(texts.BTN_CLEAR_DESCRIPTION)

    session.expire_all()
    product = await session.get(Product, product_id)
    assert product.title == "جدید" and product.price == 800_000 and product.panel_id == panel_id
    assert product.specs == {"traffic_gb": 10, "users": 0, "panel_type": "Marzban"} and product.description == ""

    await admin.click(texts.BTN_DEACTIVATE)
    assert texts.BTN_ACTIVATE in admin.screen().labels()
    session.expire_all()
    assert not (await session.get(Product, product_id)).is_active

    # a product with a pending order cannot be deleted
    await make_user(session, USER_ID)
    await session.refresh(product)
    pending = await make_reseller(session, app, product, status=ServiceStatus.PENDING, delivered=False)
    pending_id = pending.id
    await admin.click(texts.BTN_DELETE_PRODUCT)
    assert "اطمینان دارید" in admin.screen().text
    await admin.click(texts.BTN_DELETE_CONFIRM)
    assert texts.PRODUCT_HAS_PENDING in admin.alerts()
    row = await session.get(Service, pending_id)
    row.status = ServiceStatus.ACTIVE.value
    await session.commit()
    await admin.click(texts.BTN_DELETE_PRODUCT)
    await admin.click(texts.BTN_DELETE_CONFIRM)
    assert texts.PRODUCT_DELETED in admin.screen().text
    session.expire_all()
    assert await session.get(Product, product_id) is None
    service, _ = await fetch(session, pending_id)
    assert service.product_id is None


# ---------------------------------------------------------------- all accounts: edit credentials, suspend


async def test_accounts_edit_credentials_and_suspend(admin, tg, app, session, mock_session):
    _, product = await setup_shop(session, app, auto=False)
    service = await make_reseller(session, app, product, expires_at=datetime.now(timezone.utc) + timedelta(days=9))
    service_id = service.id
    await admin.send("/start")
    await admin.click_data(A(action="accounts"))
    await admin.click(f"#{service_id}")
    detail = admin.screen()
    assert "<tg-spoiler><code>Secret123</code></tg-spoiler>" in detail.text and "Ali" in detail.text
    assert detail.find(texts.BTN_LOGIN).url == "https://panel.example.com/dashboard"

    await admin.click(texts.BTN_EDIT_CREDENTIALS)
    assert "مقدار فعلی" in admin.screen().text and texts.BTN_KEEP_CURRENT in admin.screen().labels()
    await admin.click(texts.BTN_KEEP_CURRENT)  # url
    await admin.send("newname")
    await admin.send("N3wPassword")
    await admin.click(texts.BTN_CLEAR_DESCRIPTION)  # notes
    assert "تایید ویرایش اطلاعات ورود" in admin.screen().text
    await admin.click(texts.BTN_SAVE_CHANGES)
    assert "اطلاعات ورود به‌روزرسانی شد" in admin.screen().text
    _, account = await fetch(session, service_id)
    assert account.panel_url == "https://panel.example.com/dashboard" and account.username == "newname"
    assert app.cipher.decrypt(account.password_enc) == "N3wPassword" and account.notes is None
    assert "به‌روزرسانی شد" in tg.screen().text and "N3wPassword" in tg.screen().text

    await admin.click_data(A(action="acc", id=service_id))
    await admin.click(texts.BTN_SUSPEND)
    assert texts.ACCOUNT_SUSPENDED in admin.screen().text and texts.BTN_UNSUSPEND in admin.screen().labels()
    assert "مسدود شد" in tg.screen().text
    service, _ = await fetch(session, service_id)
    assert service.status == ServiceStatus.SUSPENDED.value
    await tg.click_data(ServiceCB(kind="reseller", id=service_id, action="renew"))
    assert texts.RENEW_NOT_ALLOWED["suspended"] in tg.alerts()

    await admin.click_data(A(action="susp", id=service_id))  # stale button
    assert texts.ACCOUNT_STATE_CHANGED in admin.alerts()
    await admin.click(texts.BTN_UNSUSPEND)
    service, _ = await fetch(session, service_id)
    assert service.status == ServiceStatus.ACTIVE.value
    assert "دوباره فعال شد" in tg.screen().text


# ---------------------------------------------------------------- description text


async def test_edit_description_text_keeps_formatting(admin, tg, app):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="reseller"))
    await admin.click(texts.BTN_ADMIN_INFO)
    assert "متن فعلی" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("کوتاه")
    assert texts.ERR_INFO in admin.screen().text
    await admin.send_message_object(
        text="شرایط فروش نمایندگی: تحویل آنی",
        entities=[MessageEntity(type="bold", offset=0, length=10)],
    )
    assert texts.INFO_SAVED in admin.screen().text
    app.settings.clear_cache()
    assert await app.settings.get(K.RESELLER_INFO) == "<b>شرایط فروش</b> نمایندگی: تحویل آنی"
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    await tg.click(texts.BTN_INFO)
    assert "<b>شرایط فروش</b> نمایندگی" in tg.screen().text


async def test_info_cancel_keeps_text(admin, app):
    await admin.send("/start")
    await admin.click_data(A(action="info"))
    await admin.click(common.BTN_CANCEL)
    assert "مدیریت پنل نمایندگی" in admin.screen().text
    await admin.send("این متن نباید ذخیره شود چون فرم لغو شده")
    app.settings.clear_cache()
    assert "نباید" not in await app.settings.get(K.RESELLER_INFO)


async def test_retry_button_hidden_for_manual_products(tg, admin, app, session, fake_panel):
    await setup_shop(session, app, auto=False)
    await open_product(tg)
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_PAY)
    service, _ = await only_service(session)
    await admin.click_data(A(action="acc", id=service.id))
    assert texts.BTN_RETRY_AUTO not in admin.screen().labels()
    await admin.click_data(A(action="retry", id=service.id))
    assert texts.NO_AUTO_PANEL in admin.alerts()
    assert PRODUCT_TITLE in admin.screen().text
