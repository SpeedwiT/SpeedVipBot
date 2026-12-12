"""Virtual services: shop, purchase (input, discount, stock), delivery/reject by an admin and the admin catalog."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.db.enums import InvoiceKind, InvoiceStatus, ProductKind, ServiceStatus
from app.db.models import Category, DiscountCode, Invoice, Product, Service, User, VirtualOrder
from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.keyboards.virtual import AgsCB, GsCB
from app.services import virtual as vs
from app.texts import common
from app.texts import virtual as t
from tests.factories import make_category, make_product, make_user
from tests.tg import TEXT_METHODS, msg_text

USER_ID, ADMIN_ID = 5001, 1000


async def setup_shop(session, *, price=300_000, days=90, prompt="یوزرنیم تلگرام خود را با @ ارسال کنید", stock=None):
    category = await make_category(session, ProductKind.VIRTUAL, title="تلگرام پریمیوم", icon="⭐️")
    product = await make_product(
        session, ProductKind.VIRTUAL, title="پریمیوم 3 ماهه", price=price, days=days, category_id=category.id,
        specs={"input_prompt": prompt} if prompt else {}, stock=stock,
    )
    return category, product


async def balance(session, user_id=USER_ID) -> int:
    return (
        await session.execute(select(User.balance).where(User.id == user_id).execution_options(populate_existing=True))
    ).scalar_one()


async def only_service(session) -> Service:
    return (await session.execute(select(Service).execution_options(populate_existing=True))).scalar_one()


async def open_product(tg):
    await tg.send("/start")
    await tg.click(t.BTN_VIRTUAL)
    await tg.click("تلگرام پریمیوم")
    await tg.click("پریمیوم 3 ماهه")


# ---------------------------------------------------------------- shop


async def test_menu_button_only_with_products(tg, session):
    await tg.send("/start")
    assert t.BTN_VIRTUAL not in tg.screen().labels()
    category = await make_category(session, ProductKind.VIRTUAL, title="هوش مصنوعی")
    await tg.send("/start")
    assert t.BTN_VIRTUAL not in tg.screen().labels()  # empty category
    await make_product(session, ProductKind.VIRTUAL, title="ChatGPT Plus", price=900_000, category_id=category.id)
    await tg.send("/start")
    assert t.BTN_VIRTUAL in tg.screen().labels()


async def test_inactive_items_hidden(tg, session):
    category, product = await setup_shop(session)
    other = await make_category(session, ProductKind.VIRTUAL, title="مخفی", is_active=False)
    await make_product(session, ProductKind.VIRTUAL, title="X", price=1000, category_id=other.id)
    await make_product(session, ProductKind.VIRTUAL, title="غیرفعال", price=1000, category_id=category.id, is_active=False)
    await tg.send("/start")
    await tg.click(t.BTN_VIRTUAL)
    labels = tg.screen().labels()
    assert any("تلگرام پریمیوم" in label for label in labels) and not any("مخفی" in label for label in labels)
    await tg.click("تلگرام پریمیوم")
    labels = tg.screen().labels()
    assert any("پریمیوم 3 ماهه" in label for label in labels) and not any("غیرفعال" in label for label in labels)
    await tg.click_data(GsCB(action="cat", id=other.id))
    assert t.UNAVAILABLE in tg.alerts()


async def test_purchase_with_input_and_admin_delivery(tg, admin, session):
    _, product = await setup_shop(session)
    await make_user(session, USER_ID, balance=500_000)
    await open_product(tg)
    text = tg.screen().text
    for part in ("پریمیوم 3 ماهه", "300,000 تومان", "90 روز", t.STOCK_UNLIMITED):
        assert part in text
    await tg.click(t.BTN_VS_BUY)
    assert "یوزرنیم تلگرام" in tg.screen().text
    await tg.send("x" * 301)
    assert t.ERR_INPUT in tg.screen().text
    await tg.send("@ali_premium")
    assert "پیش‌فاکتور" in tg.screen().text and "@ali_premium" in tg.screen().text
    await tg.click(t.BTN_VS_PAY)
    assert "سفارش شما ثبت شد" in tg.screen().text
    assert await balance(session) == 200_000

    service = await only_service(session)
    assert (service.kind, service.status, service.price, service.expires_at) == ("virtual", "pending", 300_000, None)
    order = await session.get(VirtualOrder, service.id)
    assert order.customer_input == "@ali_premium"
    invoice = (await session.execute(select(Invoice))).scalar_one()
    assert invoice.service_id == service.id and invoice.product_id == product.id and invoice.kind == "purchase"
    notice = [r for r in tg.sent(TEXT_METHODS, chat_id=ADMIN_ID) if "سفارش جدید خدمات مجازی" in msg_text(r)]
    assert notice and "@ali_premium" in msg_text(notice[0])

    # the user sees it under "my services"
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert t.ORDER_WAITING.strip() in tg.screen().text

    # admin delivers from the notification
    await admin.click_data(AgsCB(action="deliver", id=service.id))
    await admin.send("پریمیوم روی اکانت شما فعال شد ✅")
    assert t.DELIVERED in admin.screen().text
    service = await only_service(session)
    assert service.status == "active"
    assert timedelta(days=89, hours=23) < service.expires_at - vs.now() <= timedelta(days=90)
    delivered = [r for r in tg.sent(TEXT_METHODS, chat_id=USER_ID) if "تحویل داده شد" in msg_text(r)]
    assert delivered and "پریمیوم روی اکانت شما فعال شد" in msg_text(delivered[0])
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert "پریمیوم روی اکانت شما فعال شد" in tg.screen().text

    # edit the delivery text later
    await admin.click_data(AgsCB(action="order", id=service.id))
    await admin.click(t.BTN_AVS_EDIT_DELIVERY)
    await admin.send("اطلاعات جدید")
    assert t.DELIVERY_UPDATED in admin.screen().text
    await session.refresh(order)
    assert order.delivery_text == "اطلاعات جدید"
    # a delivered order cannot be rejected
    await admin.click_data(AgsCB(action="reject", id=service.id))
    assert t.ALREADY_HANDLED in admin.alerts()


async def test_reject_refunds_and_restores_stock(tg, admin, session):
    _, product = await setup_shop(session, prompt="", stock=2, days=0)
    await make_user(session, USER_ID, balance=300_000)
    await open_product(tg)
    assert "2 عدد" in tg.screen().text
    await tg.click(t.BTN_VS_BUY)  # no input step
    await tg.click(t.BTN_VS_PAY)
    await session.refresh(product)
    assert product.stock == 1 and await balance(session) == 0
    service = await only_service(session)
    await admin.click_data(AgsCB(action="reject", id=service.id))
    await admin.send("یوزرنیم اشتباه بود")
    assert t.REJECTED in admin.screen().text
    service = await only_service(session)
    assert service.status == "cancelled"
    await session.refresh(product)
    assert product.stock == 2 and await balance(session) == 300_000
    refund = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.REFUND.value))).scalar_one()
    assert refund.amount == 300_000
    assert any("رد شد" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=USER_ID))
    # rejecting twice does nothing
    await admin.click_data(AgsCB(action="reject", id=service.id))
    assert t.ALREADY_HANDLED in admin.alerts()
    assert await balance(session) == 300_000


async def test_sold_out_and_insufficient_balance(tg, session):
    _, product = await setup_shop(session, prompt="", stock=0)
    await make_user(session, USER_ID, balance=1_000_000)
    await open_product(tg)
    assert t.STOCK_EMPTY in tg.screen().text and t.BTN_VS_BUY not in tg.screen().labels()
    await tg.click_data(GsCB(action="buy", id=product.id))
    assert t.SOLD_OUT in tg.alerts()

    product.stock = None
    await session.commit()
    await make_user(session, USER_ID, balance=100_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    assert common.BTN_TOPUP_MISSING in tg.screen().labels()
    assert await session.scalar(select(func.count()).select_from(Service)) == 0
    assert await session.scalar(select(func.count()).select_from(Invoice)) == 0


async def test_stock_ran_out_between_invoice_and_payment(tg, session):
    _, product = await setup_shop(session, prompt="", stock=1)
    await make_user(session, USER_ID, balance=1_000_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    product.stock = 0
    await session.commit()
    await tg.click(t.BTN_VS_PAY)
    assert t.SOLD_OUT in tg.alerts()
    assert await balance(session) == 1_000_000


async def test_double_pay_and_stale_invoice(tg, session):
    _, product = await setup_shop(session, prompt="")
    await make_user(session, USER_ID, balance=1_000_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    await tg.click_data(GsCB(action="pay", id=product.id))  # same pre-invoice again
    assert t.ORDER_EXPIRED in tg.alerts()
    assert await session.scalar(select(func.count()).select_from(Service)) == 1
    assert await balance(session) == 700_000


async def test_discount_code(tg, session):
    _, product = await setup_shop(session, prompt="")
    await make_user(session, USER_ID, balance=1_000_000)
    session.add(DiscountCode(code="VIR20", percent=20, kind="virtual"))
    session.add(DiscountCode(code="VPNONLY", percent=50, kind="vpn"))
    await session.commit()
    await open_product(tg)
    await tg.click(t.BTN_VS_DISCOUNT)
    await tg.send("VPNONLY")
    assert common.DISCOUNT_ERRORS["not_applicable"] in tg.screen().text
    await tg.send("vir20")
    assert "240,000 تومان" in tg.screen().text
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    assert await balance(session) == 760_000
    invoice = (await session.execute(select(Invoice))).scalar_one()
    assert (invoice.amount, invoice.original_amount, invoice.status) == (240_000, 300_000, InvoiceStatus.PAID.value)


async def test_other_user_cannot_view_order(tg, session):
    await make_user(session, 5002)
    await setup_shop(session)
    service = Service(user_id=5002, kind="virtual", title="x", status="pending")
    session.add(service)
    await session.commit()
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert t.NOT_YOURS in tg.alerts()


async def test_delivered_order_file_can_be_redownloaded(tg, session):
    """An order delivered with a file (e.g. an .ovpn) offers «دریافت مجدد فایل», which re-sends it."""
    from aiogram.methods import SendDocument

    await make_user(session, USER_ID)
    service = Service(user_id=USER_ID, kind="virtual", title="تست محصول", status="active")
    session.add(service)
    await session.commit()
    session.add(VirtualOrder(
        service_id=service.id, delivery_text="کپشن",
        delivery_file_id="FILEID123", delivery_file_type="document",
    ))
    await session.commit()

    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert t.BTN_VS_GET_FILE in tg.screen().labels()

    await tg.click_data(GsCB(action="file", id=service.id))
    docs = [r for r in tg.session.requests if isinstance(r, SendDocument)]
    assert docs and docs[-1].document == "FILEID123"


async def test_order_without_a_file_has_no_redownload_button(tg, session):
    await make_user(session, USER_ID)
    service = Service(user_id=USER_ID, kind="virtual", title="بدون فایل", status="active")
    session.add(service)
    await session.commit()
    session.add(VirtualOrder(service_id=service.id, delivery_text="فقط متن"))
    await session.commit()
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert t.BTN_VS_GET_FILE not in tg.screen().labels()


async def test_services_list_shows_virtual_order(tg, session):
    await setup_shop(session, prompt="")
    await make_user(session, USER_ID, balance=1_000_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    await tg.click_data(MenuCB(action="services"))
    assert any("پریمیوم 3 ماهه" in label and "✨" in label for label in tg.screen().labels())


# ---------------------------------------------------------------- admin catalog


async def test_admin_creates_category_and_product(admin, tg, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="virtual"))
    assert "خدمات مجازی" in admin.screen().text
    await admin.click(t.BTN_AVS_CATEGORIES)
    await admin.click(t.BTN_AVS_ADD_CATEGORY)
    await admin.send("هوش مصنوعی")
    await admin.send("🤖")
    await admin.click(t.BTN_AVS_SKIP)
    assert "هوش مصنوعی" in admin.screen().text
    await admin.click(t.BTN_AVS_CONFIRM)
    category = (await session.execute(select(Category))).scalar_one()
    assert (category.kind, category.title, category.icon) == ("virtual", "هوش مصنوعی", "🤖")

    await admin.click(t.BTN_AVS_PRODUCTS)
    await admin.click(t.BTN_AVS_ADD_PRODUCT)
    await admin.send("ChatGPT Plus یک ماهه")
    await admin.send("500")
    assert t.ERR_PRICE in admin.screen().text
    await admin.send("1,200,000")
    await admin.send("30")
    await admin.send("ایمیل حساب ChatGPT خود را ارسال کنید")
    await admin.send("تحویل حداکثر 2 ساعت")
    await admin.click(t.BTN_AVS_CONFIRM)
    assert t.PROD_SAVED in admin.screen().text
    product = (await session.execute(select(Product))).scalar_one()
    assert (product.kind, product.category_id, product.price, product.days) == ("virtual", category.id, 1_200_000, 30)
    assert vs.input_prompt(product) == "ایمیل حساب ChatGPT خود را ارسال کنید"
    assert product.description == "تحویل حداکثر 2 ساعت"

    await tg.send("/start")
    assert t.BTN_VIRTUAL in tg.screen().labels()


async def test_admin_edits_product_fields(admin, session):
    _, product = await setup_shop(session)
    await admin.send("/start")
    await admin.click_data(AgsCB(action="prod", id=product.id))
    for button, value in ((t.BTN_AVS_EDIT_PRICE, "450000"), (t.BTN_AVS_EDIT_DAYS, "0"), (t.BTN_AVS_EDIT_STOCK, "5"),
                          (t.BTN_AVS_EDIT_TITLE, "پریمیوم 6 ماهه")):
        await admin.click(button)
        await admin.send(value)
        assert t.SAVED in admin.screen().text
    await admin.click(t.BTN_AVS_EDIT_PROMPT)
    await admin.click(t.BTN_AVS_CLEAR)
    await admin.click(t.BTN_AVS_EDIT_STOCK)
    await admin.click(t.BTN_AVS_CLEAR)
    await session.refresh(product)
    assert (product.price, product.days, product.stock, product.title) == (450_000, 0, None, "پریمیوم 6 ماهه")
    assert vs.input_prompt(product) == ""
    await admin.click(t.BTN_AVS_DEACTIVATE)
    await session.refresh(product)
    assert not product.is_active


async def test_admin_delete_rules(admin, session):
    category, product = await setup_shop(session)
    await admin.send("/start")
    await admin.click_data(AgsCB(action="cat", id=category.id))
    await admin.click(t.BTN_AVS_DELETE)
    assert t.CAT_HAS_PRODUCTS in admin.alerts()
    await admin.click_data(AgsCB(action="prod", id=product.id))
    await admin.click(t.BTN_AVS_DELETE)
    await admin.click(t.BTN_AVS_DELETE_OK)
    assert t.PROD_DELETED in admin.screen().text
    await admin.click_data(AgsCB(action="cat", id=category.id))
    await admin.click(t.BTN_AVS_DELETE)
    await admin.click(t.BTN_AVS_DELETE_OK)
    assert t.CAT_DELETED in admin.screen().text
    assert await session.scalar(select(func.count()).select_from(Category)) == 0


async def test_admin_pending_queue(admin, tg, session):
    await setup_shop(session, prompt="")
    await make_user(session, USER_ID, balance=1_000_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    service = await only_service(session)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="virtual"))
    await admin.click(t.BTN_AVS_PENDING.format(count=1))
    await admin.click(f"#{service.id}")
    assert "سفارش خدمات مجازی" in admin.screen().text and str(USER_ID) in admin.screen().text
    await admin.click(t.BTN_AVS_DELIVER)
    await admin.send("done")
    service = await only_service(session)
    assert service.status == ServiceStatus.ACTIVE.value
    await admin.click_data(AgsCB(action="pending"))
    assert t.PENDING_EMPTY in admin.screen().text


async def test_data_center_lists_virtual_orders(admin, session):
    await make_user(session, USER_ID)
    service = Service(user_id=USER_ID, kind="virtual", title="پریمیوم", status="pending", price=1000)
    session.add(service)
    await session.flush()
    session.add(VirtualOrder(service_id=service.id, customer_input="@who"))
    await session.commit()
    await admin.send("/start")
    await admin.click_data(AdminCB(section="virtual"))
    await admin.click(t.BTN_AVS_ALL_ORDERS)
    await admin.click(f"#{service.id}")
    assert "@who" in admin.screen().text


# ---------------------------------------------------------------- virtual numbers


async def test_telegram_virtual_number_with_manual_login_code(tg, admin, session):
    category = await make_category(session, ProductKind.VIRTUAL, title="شماره مجازی", icon="📱")
    product = await make_product(session, ProductKind.VIRTUAL, title="شماره آمریکا", price=150_000, days=0,
                                 category_id=category.id)
    await make_user(session, USER_ID, balance=500_000)

    # the admin marks the product as a Telegram virtual number
    await admin.send("/start")
    await admin.click_data(AgsCB(action="prod", id=product.id))
    await admin.click(t.BTN_AVS_NUMBER_OFF)
    assert "شماره مجازی تلگرام" in admin.screen().text
    await session.refresh(product)
    assert vs.number_app(product) == "telegram"

    await tg.send("/start")
    await tg.click(t.BTN_VIRTUAL)
    await tg.click("شماره مجازی")
    await tg.click("شماره آمریکا")
    assert "کد ورود تلگرام" in tg.screen().text
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    service = await only_service(session)

    # delivery: the admin is asked for the number; the buyer gets the login guide and the code button
    await admin.click_data(AgsCB(action="deliver", id=service.id))
    assert "شماره را با کد کشور" in admin.screen().text
    await admin.send("+12025550123")
    delivered = [r for r in tg.sent(TEXT_METHODS, chat_id=USER_ID) if "تحویل داده شد" in msg_text(r)][-1]
    assert "راهنمای ورود به تلگرام" in msg_text(delivered)
    assert any(b.text == t.BTN_VS_GET_CODE for row in delivered.reply_markup.inline_keyboard for b in row)

    # the buyer asks for the login code -> admins are notified
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    await tg.click(t.BTN_VS_GET_CODE)
    assert t.CODE_REQUESTED in tg.alerts()
    request = [r for r in tg.sent(TEXT_METHODS, chat_id=ADMIN_ID) if "درخواست کد ورود" in msg_text(r)][-1]
    assert "+12025550123" in msg_text(request)
    await tg.click(t.BTN_VS_GET_CODE)
    assert t.CODE_COOLDOWN in tg.alerts()  # one request a minute

    # the admin sends the code; the buyer receives it and the order keeps the history
    await admin.click_data(AgsCB(action="code", id=service.id))
    assert "+12025550123" in admin.screen().text
    await admin.send("52341")
    assert t.CODE_SENT in admin.screen().text and "52341" in admin.screen().text
    code_message = [r for r in tg.sent(TEXT_METHODS, chat_id=USER_ID) if "کد ورود تلگرام" in msg_text(r)][-1]
    assert "52341" in msg_text(code_message) and "+12025550123" in msg_text(code_message)
    order = await session.get(VirtualOrder, service.id, populate_existing=True)
    assert [c["code"] for c in order.login_codes] == ["52341"] and order.code_requested_at is None
    await tg.click_data(ServiceCB(kind="virtual", id=service.id))
    assert "52341" in tg.screen().text  # the last code on the order screen


async def test_code_only_for_delivered_numbers(tg, session):
    _, product = await setup_shop(session, prompt=None)
    await make_user(session, USER_ID, balance=500_000)
    await open_product(tg)
    await tg.click(t.BTN_VS_BUY)
    await tg.click(t.BTN_VS_PAY)
    service = await only_service(session)
    await tg.click_data(GsCB(action="code", id=service.id))
    assert t.CODE_NOT_READY in tg.alerts()


async def test_number_shop_sort_search_and_pagination(tg, session):
    category = await make_category(session, ProductKind.VIRTUAL, title="شماره مجازی", icon="📱")
    countries = [("🇮🇷 ایران +98", 178_250), ("🇹🇷 ترکیه +90", 287_500), ("🇬🇧 انگلستان +44", 184_000),
                 ("🇸🇾 سوریه +963", 368_000), ("🇦🇪 امارات +971", 150_000), ("🇩🇪 آلمان +49", 210_000),
                 ("🇫🇷 فرانسه +33", 199_000), ("🇺🇸 آمریکا +1", 500_000), ("🇮🇹 ایتالیا +39", 220_000),
                 ("🇪🇸 اسپانیا +34", 205_000), ("🇳🇱 هلند +31", 201_250), ("🇸🇪 سوئد +46", 230_000)]
    for title, price in countries:
        await make_product(session, ProductKind.VIRTUAL, title=title, price=price, category_id=category.id,
                           specs={"number_app": "telegram"})

    await tg.send("/start")
    await tg.click(t.BTN_VIRTUAL)
    await tg.click("شماره مجازی")
    screen = tg.screen()
    # the 3-column table shows a country/price/status header and the search button
    assert any(t.VS_COL_PRICE in l for l in screen.labels()) and t.BTN_VS_SEARCH in screen.labels()
    # cheapest first by default: the first country button is the 150,000 one (امارات)
    country_labels = [l for l in screen.labels() if "+" in l]
    assert "امارات" in country_labels[0] and "1/2" in " ".join(screen.labels())
    assert len(country_labels) == 10  # one page

    # most expensive first
    await tg.click_data(GsCB(action="cat", id=category.id, arg="e"))
    top = [l for l in tg.screen().labels() if "+" in l][0]
    assert "آمریکا" in top  # 500,000

    # search
    await tg.click(t.BTN_VS_SEARCH)
    await tg.send("ترکیه")
    results = [l for l in tg.screen().labels() if "+" in l]
    assert len(results) == 1 and "ترکیه" in results[0]
    assert t.BTN_VS_SEARCH_CLEAR in tg.screen().labels()


async def test_admin_add_virtual_product_then_back_to_main_menu(admin, session):
    """Regression: adding an active virtual product makes main_menu_markup show BTN_VIRTUAL."""
    await admin.send("/admin")
    await admin.click(common.BTN_VIRTUAL)
    await admin.click(t.BTN_AVS_CATEGORIES)
    await admin.click(t.BTN_AVS_ADD_CATEGORY)
    await admin.send("هوش مصنوعی")
    await admin.click(t.BTN_AVS_SKIP)
    await admin.click(t.BTN_AVS_SKIP)
    await admin.click(t.BTN_AVS_CONFIRM)
    await admin.click(t.BTN_AVS_PRODUCTS)
    await admin.click(t.BTN_AVS_ADD_PRODUCT)
    await admin.send("محصول تست")
    await admin.send("100000")
    await admin.send("30")
    await admin.click(t.BTN_AVS_SKIP)
    await admin.click(t.BTN_AVS_SKIP)
    await admin.click(t.BTN_AVS_SKIP)
    await admin.click(t.BTN_AVS_CONFIRM)
    assert t.PROD_SAVED in admin.screen().text

    # Return to admin home, then back to the bot's main menu
    await admin.click_data(AdminCB(section="home"))
    await admin.click_data(MenuCB(action="home"))
    assert common.BTN_VIRTUAL in admin.screen().labels()
