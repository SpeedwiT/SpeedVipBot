"""Admin gifting a product to a user: the order is created for free and delivered like a purchase."""

from __future__ import annotations

from sqlalchemy import func, select

from app.db.enums import InvoiceKind, InvoiceStatus, ProductKind, ServiceStatus
from app.db.models import Invoice, Product, Service, User, VirtualOrder, VpnAccount, WalletTransaction
from app.keyboards.admin import GiftCB
from app.keyboards.common import AdminListCB
from app.texts import admin as t
from tests.factories import make_product
from tests.test_vpn_support import panel_state, setup_shop  # noqa: F401

ADMIN = 1000


async def open_user_card(admin, user_id: int) -> None:
    await admin.send("/start")
    await admin.click_data(AdminListCB(what="user", id=user_id))


async def test_gift_vpn_creates_and_delivers_a_free_service(admin, app, session, panel_state):
    shop = await setup_shop(session, app, balance=0)

    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("اشتراک VPN 🌐")
    assert "20 گیگ" in admin.screen().text or any(
        "20 گیگ" in b.text for row in admin.screen().markup.inline_keyboard for b in row
    )
    await admin.click_data(GiftCB(action="pick", id=shop.product.id, arg=str(shop.user.id)))
    screen = admin.screen().text
    assert "رایگان" in screen and "20 گیگ" in screen
    await admin.click(t.BTN_GIFT_SEND)

    service = (
        await session.execute(select(Service).where(Service.user_id == shop.user.id))
    ).scalar_one()
    assert service.kind == ProductKind.VPN.value
    assert service.status == ServiceStatus.ACTIVE.value
    assert service.price == 0
    assert service.product_id == shop.product.id

    account = await session.get(VpnAccount, service.id)
    assert account is not None and account.username
    assert ("create", account.username) in [(c[0], c[1].username) for c in panel_state.calls]

    # Paid-for-free: a zero invoice records the gift, and nothing left the user's wallet.
    invoice = (await session.execute(select(Invoice).where(Invoice.user_id == shop.user.id))).scalar_one()
    assert invoice.amount == 0 and invoice.status == InvoiceStatus.PAID.value
    assert invoice.kind == InvoiceKind.PURCHASE.value and invoice.service_id == service.id
    user = await session.get(User, shop.user.id)
    await session.refresh(user)
    assert user.balance == 0
    moved = (
        await session.execute(select(func.count()).select_from(WalletTransaction).where(WalletTransaction.user_id == user.id))
    ).scalar_one()
    assert moved == 0

    assert t.GIFT_DONE_VPN.format(user_id=shop.user.id, id=service.id) in admin.screen().text


async def test_gift_virtual_waits_for_the_admin_to_deliver(admin, app, session):
    shop = await setup_shop(session, app, balance=0)
    product = await make_product(session, ProductKind.VIRTUAL, title="اکانت اسپاتیفای", price=250_000, days=30)

    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("خدمات مجازی 🧩")
    await admin.click_data(GiftCB(action="pick", id=product.id, arg=str(shop.user.id)))
    await admin.click(t.BTN_GIFT_SEND)

    service = (await session.execute(select(Service).where(Service.user_id == shop.user.id))).scalar_one()
    assert service.kind == ProductKind.VIRTUAL.value
    assert service.status == ServiceStatus.PENDING.value and service.price == 0
    assert await session.get(VirtualOrder, service.id) is not None
    assert "خدمات مجازی" in admin.screen().text


async def test_gift_respects_stock_and_decrements_it(admin, app, session, panel_state):
    shop = await setup_shop(session, app, balance=0, stock=1)

    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("اشتراک VPN 🌐")
    await admin.click_data(GiftCB(action="pick", id=shop.product.id, arg=str(shop.user.id)))
    await admin.click(t.BTN_GIFT_SEND)

    product = await session.get(Product, shop.product.id)
    await session.refresh(product)
    assert product.stock == 0

    # Sold out now: the kind screen no longer offers it.
    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("اشتراک VPN 🌐")
    assert t.GIFT_NO_PRODUCTS in admin.alerts()


async def test_gift_of_an_inactive_product_is_refused(admin, app, session, panel_state):
    shop = await setup_shop(session, app, balance=0)
    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("اشتراک VPN 🌐")

    product = await session.get(Product, shop.product.id)
    product.is_active = False
    await session.commit()

    await admin.click_data(GiftCB(action="pick", id=shop.product.id, arg=str(shop.user.id)))
    assert t.GIFT_ERRORS["unavailable"] in admin.alerts()
    assert (await session.execute(select(func.count()).select_from(Service))).scalar_one() == 0


async def test_gift_reports_a_panel_failure_without_losing_the_order(admin, app, session, panel_state):
    shop = await setup_shop(session, app, balance=0)
    panel_state.down = True

    await open_user_card(admin, shop.user.id)
    await admin.click(t.BTN_GIFT)
    await admin.click("اشتراک VPN 🌐")
    await admin.click_data(GiftCB(action="pick", id=shop.product.id, arg=str(shop.user.id)))
    await admin.click(t.BTN_GIFT_SEND)

    service = (await session.execute(select(Service).where(Service.user_id == shop.user.id))).scalar_one()
    assert service.status == ServiceStatus.PENDING.value
    assert "ساخت روی پنل انجام نشد" in admin.screen().text
