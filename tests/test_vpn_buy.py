"""VPN shop: categories, plans, details, discount, username, confirm, pay, delivery, custom plan."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage, SendPhoto
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, InvoiceStatus, ServiceStatus
from app.db.models import DiscountCode, DiscountUsage, Invoice, Product, Service, User, VpnAccount, WalletTransaction
from app.keyboards.common import MenuCB, TopupCB
from app.keyboards.vpn import VCatCB, VFlowCB, VPlanCB, VRenewCB, VTestCB
from app.services.settings import K
from app.texts import common
from app.texts import vpn as texts
from app.ui.buttons import MAX_LABEL
from app.utils.codes import valid_username
from tests.factories import make_category, make_panel, make_product, make_user
from tests.test_vpn_support import GB, fresh, make_vpn_service, panel_state, setup_shop  # noqa: F401
from tests.tg import TEXT_METHODS, msg_text

ADMIN = 1000


async def _count(session, model, *where) -> int:
    return (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


async def _to_confirm(tg, username: str = "ali12") -> None:
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    await tg.click("ویژه تانل")
    await tg.click("20 گیگ")
    await tg.click(texts.BTN_BUY)
    await tg.send(username)


def _admin_texts(tg) -> list[str]:
    return [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN)]


# ---------------------------------------------------------------- catalogue


async def test_buy_lists_categories_and_hides_empty_or_out_of_stock(tg, session, app):
    shop = await setup_shop(session, app)
    empty = await make_category(session, title="بدون پلن", icon="🧊")
    sold_out = await make_category(session, title="تمام شده", icon="⛔️")
    await make_product(session, title="5 گیگ", price=20_000, data_gb=5, days=30, category_id=sold_out.id, stock=0)
    await make_product(session, title="غیرفعال", price=10_000, category_id=shop.category.id, is_active=False)
    await make_product(session, title="ناموجود", price=10_000, category_id=shop.category.id, stock=0)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    screen = tg.screen()
    assert "خرید اشتراک" in screen.text and "یک دسته‌بندی انتخاب کنید" in screen.text
    labels = screen.labels()
    assert "ویژه تانل 💎" in labels
    assert not any(empty.title in label or sold_out.title in label for label in labels)
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles["ویژه تانل 💎"] == "primary"
    assert styles[texts.BTN_CUSTOM_PLAN] == "success"
    assert styles[texts.BTN_BACK] == "danger"

    await tg.click("ویژه تانل")
    screen = tg.screen()
    assert "انتخاب محصول" in screen.text and "ویژه تانل" in screen.text
    assert "20 گیگ 80,000 تومان" in screen.labels()
    assert not any("غیرفعال" in label or "ناموجود" in label for label in screen.labels())
    assert all(len(label) <= MAX_LABEL for label in screen.labels())
    await tg.click(texts.BTN_BACK)
    assert "یک دسته‌بندی انتخاب کنید" in tg.screen().text


async def test_buy_empty_states(tg, session, app):
    await make_user(session, tg.user_id)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    assert texts.BUY_EMPTY_CUSTOM in tg.screen().text
    assert texts.BTN_CUSTOM_PLAN in tg.screen().labels()
    await app.settings.set(K.VPN_CUSTOM_ENABLED, False)
    await tg.click_data(MenuCB(action="buy"))
    assert texts.BUY_EMPTY in tg.screen().text
    assert tg.screen().labels() == [texts.BTN_BACK]
    # a category without plans
    category = await make_category(session, title="گیمینگ")
    await tg.click_data(VCatCB(id=category.id))
    assert "در حال حاضر پلنی در این دسته‌بندی موجود نیست" in tg.screen().text


async def test_featured_category_from_main_menu(tg, session, app):
    shop = await setup_shop(session, app)
    shop.category.is_featured = True
    await session.commit()
    await tg.send("/start")
    await tg.click("خرید ویژه تانل")
    screen = tg.screen()
    assert "20 گیگ 80,000 تومان" in screen.labels()
    back = screen.find(texts.BTN_BACK)
    assert back.callback_data == MenuCB(action="home").pack()


async def test_product_details_screen(tg, session, app):
    shop = await setup_shop(session, app)
    unlimited = await make_product(session, title="نامحدود", price=500_000, category_id=shop.category.id)
    await tg.send("/start")
    await tg.click_data(VPlanCB(id=shop.product.id))
    text = tg.screen().text
    for part in ("جزئیات محصول", "نام: 20 گیگ", "دسته‌بندی: ویژه تانل", "حجم: 20 گیگ", "مدت: 30 روز",
                 "کاربران: 2 کاربره", "80,000 تومان", "مناسب استفاده‌ی روزمره"):
        assert part in text, part
    screen = tg.screen()
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[texts.BTN_BUY] == "success"
    assert styles[common.BTN_DISCOUNT] == "primary"
    assert styles[texts.BTN_BACK] == "danger"
    await tg.click_data(VPlanCB(id=unlimited.id))
    text = tg.screen().text
    assert "حجم: ∞" in text and "مدت: ∞" in text and "کاربران: ∞" in text


# ---------------------------------------------------------------- full purchase


async def test_full_purchase_with_discount_and_delivery(tg, session, app, panel_state, mock_session):
    shop = await setup_shop(session, app, stock=5)
    session.add(DiscountCode(code="OFF20", percent=20))
    await session.commit()
    other = await make_vpn_service(session, panel_state, shop.user.id, shop.panel, username="taken1")

    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    await tg.click("ویژه تانل")
    await tg.click("20 گیگ")
    await tg.click(common.BTN_DISCOUNT)
    assert common.ENTER_DISCOUNT in tg.screen().text
    assert tg.screen().find(texts.BTN_CANCEL).style == "danger"
    await tg.send("WRONG")
    assert common.DISCOUNT_ERRORS["not_found"] in tg.screen().text
    await tg.send("off20")
    text = tg.screen().text
    assert "OFF20" in text and "16,000 تومان" in text and "64,000 تومان" in text
    assert common.BTN_DISCOUNT not in tg.screen().labels()

    await tg.click(texts.BTN_BUY)
    text = tg.screen().text
    assert "ali12 | mahdi | ws1_ksdf" in text and "ali_ | tele@ | _mahdi | محسن" in text
    assert texts.BTN_RANDOM_NAME in tg.screen().labels() and texts.BTN_CANCEL in tg.screen().labels()
    for bad in ("ali_", "tele@", "_mahdi", "محسن", "a b", "12ab"):
        await tg.send(bad)
        assert "معتبر نیست" in tg.screen().text, bad
    await tg.send("taken1")
    assert "قبلاً ثبت شده" in tg.screen().text
    await tg.send("Ali12")
    text = tg.screen().text
    assert "تایید و پرداخت" in text and "<code>ali12</code>" in text
    assert "64,000 تومان" in text and "200,000 تومان" in text
    assert tg.screen().find(texts.BTN_PAY).style == "success"

    await tg.click(texts.BTN_PAY)
    screen = tg.screen()
    assert screen.kind == "photo"
    assert texts.DELIVERY_TITLE in screen.text
    assert "https://sub.example.com/sub/ali12-tok" in screen.text
    assert "v2rayNG" in screen.text and "Streisand" in screen.text and "v2rayN" in screen.text
    assert "کد پیگیری: <code>TXN-" in screen.text
    labels = screen.labels()
    assert texts.BTN_VIEW_SERVICE in labels and texts.BTN_TUTORIAL in labels and texts.BTN_HOME in labels
    copy = screen.find(texts.BTN_COPY_SUB)
    assert copy.copy_text.text == "https://sub.example.com/sub/ali12-tok"
    photos = tg.sent(SendPhoto, chat_id=tg.user_id)
    assert photos and photos[-1].photo.data.startswith(b"\x89PNG")

    service_id = (await session.execute(select(Service.id).where(Service.id != other[0].id))).scalar_one()
    service = await fresh(session, Service, service_id)
    account = await fresh(session, VpnAccount, service_id)
    assert service.status == ServiceStatus.ACTIVE.value and service.price == 64_000
    assert service.expires_at > datetime.now(timezone.utc) + timedelta(days=29)
    assert account.username == "ali12" and account.panel_id == shop.panel.id and account.data_limit_gb == 20
    assert account.sub_url and account.links and account.panel_ref == "ref-ali12"
    created = [spec for name, spec in panel_state.calls if name == "create"][-1]
    assert created.data_limit_bytes == 20 * GB and created.user_limit == 2
    user = await fresh(session, User, tg.user_id)
    assert user.balance == 200_000 - 64_000
    invoice = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.PURCHASE.value))).scalar_one()
    assert invoice.status == InvoiceStatus.PAID.value and invoice.amount == 64_000
    assert invoice.original_amount == 80_000 and invoice.service_id == service.id
    assert await _count(session, DiscountUsage) == 1
    product = await fresh(session, Product, shop.product.id)
    assert product.stock == 4
    assert any("فروش جدید VPN" in t and "ali12" in t and texts.ADMIN_STATUS_OK in t for t in _admin_texts(tg))

    # the stale pay button cannot buy twice
    await tg.click_data(VFlowCB(action="pay", n="deadbeef"))
    assert texts.ORDER_EXPIRED in tg.alerts()
    assert await _count(session, Service) == 2


async def test_random_username_and_cancel_paths(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    await tg.send("/start")
    await tg.click_data(VPlanCB(id=shop.product.id, action="buy"))
    await tg.click(texts.BTN_CANCEL)
    assert "جزئیات محصول" in tg.screen().text  # back to the product
    await tg.click(texts.BTN_BUY)
    await tg.click(texts.BTN_RANDOM_NAME)
    text = tg.screen().text
    assert "تایید و پرداخت" in text
    import re

    username = re.search(r"نام کاربری: <code>([^<]+)</code>", text).group(1)
    assert valid_username(username)
    await tg.click(texts.BTN_CANCEL)
    assert "جزئیات محصول" in tg.screen().text
    assert await _count(session, Service) == 0
    # typing while the confirm screen is open re-shows it
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    await tg.send("hello")
    assert texts.CONFIRM_USE_BUTTONS in tg.screen().text and texts.BTN_PAY in tg.screen().labels()


async def test_discount_on_confirm_screen(tg, session, app, panel_state):
    await setup_shop(session, app)
    session.add(DiscountCode(code="FIX10", amount=10_000))
    await session.commit()
    await _to_confirm(tg)
    await tg.click(common.BTN_DISCOUNT)
    await tg.click(texts.BTN_CANCEL)  # back to the confirm screen
    assert texts.BTN_PAY in tg.screen().labels()
    await tg.click(common.BTN_DISCOUNT)
    await tg.send("fix10")
    text = tg.screen().text
    assert common.DISCOUNT_APPLIED.split(":")[0].split("<b>")[0] in text
    assert "70,000 تومان" in text
    await tg.click(texts.BTN_PAY)
    user = await fresh(session, User, tg.user_id)
    assert user.balance == 130_000


async def test_insufficient_balance_shows_topup_and_writes_nothing(tg, session, app, panel_state):
    await setup_shop(session, app, balance=10_000)
    await _to_confirm(tg)
    assert "موجودی کافی نیست" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    screen = tg.screen()
    assert "موجودی کیف پول کافی نیست" in screen.text and "70,000 تومان" in screen.text
    assert screen.find(common.BTN_TOPUP_MISSING).callback_data == TopupCB(amount=70_000).pack()
    assert await _count(session, Invoice) == 0
    assert await _count(session, Service) == 0
    assert await _count(session, VpnAccount) == 0
    assert await _count(session, WalletTransaction) == 0
    user = await fresh(session, User, tg.user_id)
    assert user.balance == 10_000
    assert not panel_state.users


async def test_double_click_pay_charges_once(tg, session, app, panel_state):
    await setup_shop(session, app)
    await _to_confirm(tg)
    screen = tg.screen()
    data = screen.find(texts.BTN_PAY).callback_data
    await asyncio.gather(tg.click_data(data, message=screen), tg.click_data(data, message=screen))
    assert await _count(session, Service) == 1
    assert await _count(session, Invoice, Invoice.kind == InvoiceKind.PURCHASE.value) == 1
    user = await fresh(session, User, tg.user_id)
    assert user.balance == 120_000
    assert texts.PROCESSING_ALERT in tg.alerts() or texts.ORDER_EXPIRED in tg.alerts()
    assert len(tg.sent(SendPhoto, chat_id=tg.user_id)) == 1  # one delivery


async def test_out_of_stock_between_steps(tg, session, app, panel_state):
    shop = await setup_shop(session, app, stock=1)
    await _to_confirm(tg)
    shop.product.stock = 0
    await session.commit()
    await tg.click(texts.BTN_PAY)
    assert texts.OUT_OF_STOCK in tg.screen().text or texts.OUT_OF_STOCK in tg.alerts()
    assert await _count(session, Service) == 0
    assert (await fresh(session, User, tg.user_id)).balance == 200_000


async def test_username_taken_on_panel_is_rejected_at_entry(tg, session, app, panel_state):
    await setup_shop(session, app)
    panel_state.add("ali12")  # already on the panel (created outside the bot)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    await tg.click("ویژه تانل")
    await tg.click("20 گیگ")
    await tg.click(texts.BTN_BUY)
    await tg.send("ali12")
    assert "قبلاً ثبت شده" in tg.screen().text  # rejected because it exists on the panel
    await tg.send("ali99")  # a free name is accepted
    assert "تایید و پرداخت" in tg.screen().text and "<code>ali99</code>" in tg.screen().text


async def test_username_taken_on_panel_refunds_and_asks_for_a_new_name(tg, session, app, panel_state):
    """If the chosen name is free at the name step but taken on the panel at creation time (a race),
    refund and ask the buyer to pick a different name — never silently rename the buyer's config."""
    await setup_shop(session, app)
    panel_state.ghost.add("ali12")  # invisible to the entry check, but create will reject it once
    balance_before = (await fresh(session, User, tg.user_id)).balance
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    screen = tg.screen()
    assert "نام کاربری تکراری" in screen.text and "ali12" in screen.text
    # the service was marked failed and the money went back to the wallet
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.FAILED.value
    assert (await fresh(session, User, tg.user_id)).balance == balance_before


# ---------------------------------------------------------------- delivery problems


async def test_no_panel_keeps_pending_and_alerts_admins(tg, session, app, panel_state):
    await setup_shop(session, app, with_panel=False)
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    assert "سفارش برای آماده‌سازی به پشتیبانی ارسال شد" in tg.screen().text
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.PENDING.value
    assert any("تحویل دستی لازم است" in t for t in _admin_texts(tg))
    assert (await fresh(session, User, tg.user_id)).balance == 120_000
    await tg.click_data(f"sv:vpn:{service.id}:view")
    assert "در حال آماده‌سازی" in tg.screen().text


async def test_panel_error_enqueues_retries_then_refunds(tg, session, app, panel_state, queue, bot, mock_session):
    from app.jobs.vpn import vpn_retry_delivery

    shop = await setup_shop(session, app, stock=3)
    panel_state.down = True
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    assert "سرور در این لحظه پاسخ نداد" in tg.screen().text
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.PENDING.value
    name, args, kwargs = queue.jobs[-1]
    assert name == "vpn_retry_delivery" and args == (service.id,) and kwargs["attempt"] == 1
    assert kwargs["_defer_by"] == timedelta(minutes=1)
    assert any(texts.ADMIN_STATUS_RETRY.split("؛")[0] in t for t in _admin_texts(tg))

    ctx = {"app": app, "bot": bot}
    assert await vpn_retry_delivery(ctx, service.id, attempt=1) == "retry"
    assert queue.jobs[-1][2]["attempt"] == 2 and queue.jobs[-1][2]["_defer_by"] == timedelta(minutes=3)
    assert await vpn_retry_delivery(ctx, service.id, attempt=2) == "retry"
    assert queue.jobs[-1][2]["attempt"] == 3 and queue.jobs[-1][2]["_defer_by"] == timedelta(minutes=5)
    assert await vpn_retry_delivery(ctx, service.id, attempt=3) == "refunded"
    assert await vpn_retry_delivery(ctx, service.id, attempt=3) == "skipped"  # idempotent

    service = await fresh(session, Service, service.id)
    assert service.status == ServiceStatus.FAILED.value
    user = await fresh(session, User, tg.user_id)
    assert user.balance == 200_000
    refunds = (await session.execute(select(Invoice).where(Invoice.kind == InvoiceKind.REFUND.value))).scalars().all()
    assert len(refunds) == 1 and refunds[0].amount == 80_000 and refunds[0].service_id == service.id
    assert (await fresh(session, Product, shop.product.id)).stock == 3
    user_msgs = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=tg.user_id)]
    assert any("ساخت سرویس انجام نشد" in t and "80,000 تومان" in t for t in user_msgs)
    assert any("تحویل خودکار VPN ناموفق بود" in t for t in _admin_texts(tg))
    # the username is free again for a new purchase
    panel_state.down = False
    await _to_confirm(tg, "ali12")
    assert "تایید و پرداخت" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    assert tg.screen().kind == "photo"


async def test_retry_delivers_and_adopts_user_created_by_timed_out_call(tg, session, app, panel_state, queue, bot):
    from app.jobs.vpn import vpn_retry_delivery

    await setup_shop(session, app)
    panel_state.create_then_fail = True  # the user is created but the call "times out"
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.PENDING.value and "ali12" in panel_state.users
    assert await vpn_retry_delivery({"app": app, "bot": bot}, service.id, attempt=1) == "delivered"
    service = await fresh(session, Service, service.id)
    account = await fresh(session, VpnAccount, service.id)
    assert service.status == ServiceStatus.ACTIVE.value and account.username == "ali12"
    assert any(name == "renew" for name, _ in panel_state.calls)
    photos = tg.sent(SendPhoto, chat_id=tg.user_id)
    assert photos and texts.DELIVERY_TITLE in photos[-1].caption
    assert any("پس از تلاش مجدد" in t for t in _admin_texts(tg))


async def test_no_queue_refunds_immediately(tg, session, app, panel_state):
    app.queue = None
    await setup_shop(session, app)
    panel_state.down = True
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    assert "ساخت سرویس انجام نشد" in tg.screen().text
    assert (await fresh(session, User, tg.user_id)).balance == 200_000
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.FAILED.value


async def test_referral_commission_message(tg, session, app, panel_state, mock_session):
    await make_user(session, 4242, full_name="Inviter")
    shop = await setup_shop(session, app)
    shop.user.referred_by = 4242
    await session.commit()
    await _to_confirm(tg)
    await tg.click(texts.BTN_PAY)
    assert any("پورسانت" in msg_text(r) and "8,000 تومان" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=4242))


# ---------------------------------------------------------------- custom plan


async def test_custom_plan_flow_with_validation(tg, session, app, panel_state):
    panel = await make_panel(session, app, name="Custom")
    await app.settings.set(K.VPN_CUSTOM_PANEL_ID, panel.id)
    await make_user(session, tg.user_id, balance=500_000)
    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    await tg.click(texts.BTN_CUSTOM_PLAN)
    screen = tg.screen()
    assert "5 تا 1000 گیگ" in screen.text and "3,000 تومان" in screen.text
    assert {"10 گیگ", "20 گیگ", "50 گیگ", "100 گیگ"} <= set(screen.labels())
    assert screen.find(texts.BTN_CANCEL).style == "danger"
    await tg.send("2")
    assert "بین 5 و 1000" in tg.screen().text
    await tg.send("abc")
    assert common.INVALID_NUMBER in tg.screen().text
    await tg.send("5000")
    assert "بین 5 و 1000" in tg.screen().text
    await tg.send("۵۰")
    screen = tg.screen()
    assert "حجم انتخابی: <b>50 گیگ</b>" in screen.text and "7 تا 365 روز" in screen.text
    await tg.send("3")
    assert "بین 7 و 365" in tg.screen().text
    await tg.click("30 روز")
    text = tg.screen().text
    assert "50 گیگ × 3,000 تومان = 150,000 تومان" in text
    assert "30 روز × 500 تومان = 15,000 تومان" in text
    assert "جمع کل: <b>165,000 تومان</b>" in text
    await tg.send("custom1")
    assert "165,000 تومان" in tg.screen().text
    await tg.click(texts.BTN_PAY)
    assert tg.screen().kind == "photo"
    account = (await session.execute(select(VpnAccount))).scalar_one()
    assert account.custom and account.panel_id == panel.id and account.data_limit_gb == 50 and account.days == 30
    assert (await fresh(session, User, tg.user_id)).balance == 500_000 - 165_000


async def test_custom_plan_forged_preset_and_disabled(tg, session, app, panel_state):
    await make_user(session, tg.user_id, balance=500_000)
    await tg.send("/start")
    await tg.click_data(VFlowCB(action="custom"))
    await tg.click_data(VFlowCB(action="gb", v=99999))  # forged preset
    assert any("بین 5 و 1000" in a for a in tg.alerts())
    await tg.click_data(VFlowCB(action="days", v=30))  # wrong step
    assert texts.ORDER_EXPIRED in tg.alerts()
    await app.settings.set(K.VPN_CUSTOM_ENABLED, False)
    await tg.click_data(VFlowCB(action="custom"))
    assert texts.CUSTOM_DISABLED in tg.alerts()


async def test_custom_without_panel_is_manual(tg, session, app, panel_state):
    await make_user(session, tg.user_id, balance=500_000)
    await tg.send("/start")
    await tg.click_data(VFlowCB(action="custom"))
    await tg.click("10 گیگ")
    await tg.click("30 روز")
    await tg.send("manual1")
    await tg.click(texts.BTN_PAY)
    assert "به پشتیبانی ارسال شد" in tg.screen().text
    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.PENDING.value and service.price == 45_000


# ---------------------------------------------------------------- gift purchase


async def test_gift_vpn_plan_end_to_end_and_recipient_delivery(tg, session, app, panel_state):
    shop = await setup_shop(session, app)
    await make_user(session, tg.user_id, balance=200_000, full_name="سارا", username="sara")
    recipient = await make_user(session, 5002, balance=0, full_name="رضا", username="reza")
    await session.commit()

    sara_tg = tg.as_user(tg.user_id, first_name="سارا", username="sara")
    await sara_tg.send("/start")
    await sara_tg.click(common.BTN_BUY_VPN)
    await sara_tg.click("ویژه تانل")
    await sara_tg.click("20 گیگ")
    assert texts.BTN_GIFT in sara_tg.screen().labels()
    await sara_tg.click(texts.BTN_GIFT)
    assert "خرید هدیه اشتراک VPN" in sara_tg.screen().text

    # Validation: unknown user & self-gift rejected
    await sara_tg.send("@unknown_person")
    assert "یافت نشد" in sara_tg.screen().text
    await sara_tg.send("@sara")
    assert texts.GIFT_SELF_NOT_ALLOWED in sara_tg.screen().text

    # Valid recipient by @username
    await sara_tg.send("@Reza")
    assert "نام کاربری" in sara_tg.screen().text
    await sara_tg.send("gift_reza1")

    confirm_text = sara_tg.screen().text
    assert "گیرنده هدیه" in confirm_text and "5002" in confirm_text and "80,000 تومان" in confirm_text
    await sara_tg.click(texts.BTN_PAY)

    # Buyer paid and sees gift confirmation; recipient did not lose balance
    buyer = await fresh(session, User, tg.user_id)
    rec_after = await fresh(session, User, recipient.id)
    assert buyer.balance == 120_000 and rec_after.balance == 0
    assert "هدیه شما با موفقیت ارسال شد" in sara_tg.screen().text

    # Service belongs to the recipient and is active on the panel
    service = (await session.execute(select(Service))).scalar_one()
    assert service.user_id == recipient.id and service.status == ServiceStatus.ACTIVE.value
    assert "gift_reza1" in panel_state.users

    # Recipient received full VPN config + gift banner naming the sender
    rec_photos = tg.sent(SendPhoto, chat_id=recipient.id)
    assert len(rec_photos) == 1
    assert "هدیه داده شد" in rec_photos[0].caption
    assert "سارا" in rec_photos[0].caption and "@sara" in rec_photos[0].caption
    assert "gift_reza1" in rec_photos[0].caption
    assert "https://sub.example.com/sub/gift_reza1-tok" in rec_photos[0].caption

    # Recipient can also open their gifted service under "سرویس‌های من"
    rec_tg = tg.as_user(recipient.id, first_name="رضا", username="reza")
    await rec_tg.send("/start")
    await rec_tg.click(common.BTN_MY_SERVICES)
    await rec_tg.click("gift_reza1")
    assert "gift_reza1" in rec_tg.screen().text


async def test_custom_plan_gift_toggle_and_failure_refunds_buyer(tg, session, app, panel_state):
    await make_user(session, tg.user_id, balance=200_000, full_name="سارا")
    recipient = await make_user(session, 5002, balance=0, full_name="رضا")
    panel = await make_panel(session, app, name="Custom")
    await app.settings.set(K.VPN_CUSTOM_PANEL_ID, panel.id)
    await session.commit()

    await tg.send("/start")
    await tg.click(common.BTN_BUY_VPN)
    await tg.click(texts.BTN_CUSTOM_PLAN)
    await tg.click("10 گیگ")
    await tg.click("30 روز")
    await tg.send("gift_c1")
    assert texts.BTN_GIFT in tg.screen().labels()

    # Switch to gift by numeric ID, then back to self, then gift again
    await tg.click(texts.BTN_GIFT)
    await tg.send(str(recipient.id))
    assert "5002" in tg.screen().text
    await tg.click(texts.BTN_GIFT_SELF)
    assert "5002" not in tg.screen().text
    await tg.click(texts.BTN_GIFT)
    await tg.send(str(recipient.id))

    # Simulate panel provisioning failure (no job queue -> immediate refund to buyer!)
    app.queue = None
    panel_state.down = True
    await tg.click(texts.BTN_PAY)
    assert (await fresh(session, User, tg.user_id)).balance == 200_000
    assert (await fresh(session, User, recipient.id)).balance == 0
    assert (await session.execute(select(Service))).scalar_one().status == ServiceStatus.FAILED.value


# ---------------------------------------------------------------- static checks


def test_labels_and_callbacks_fit():
    for name in dir(texts):
        if name.startswith("BTN_"):
            assert len(getattr(texts, name)) <= MAX_LABEL, name
    big = 9_223_372_036_854_775_807
    for cb in (
        VCatCB(id=big, home=1),
        VPlanCB(id=big, action="disc"),
        VFlowCB(action="confirm", v=big, n="abcdef12"),
        VTestCB(id=big),
        VRenewCB(id=big, action="plans", arg=big),
        MenuCB(action="renew", arg=big),
    ):
        assert len(cb.pack().encode()) <= 64, cb


def test_vpn_buttons_in_theme_catalogue():
    from app.services.theme import known_buttons
    from app.ui.emoji import normalize_label

    keys = {b.key for b in known_buttons()}
    for name in dir(texts):
        if name.startswith("BTN_"):
            assert normalize_label(getattr(texts, name)) in keys, name
