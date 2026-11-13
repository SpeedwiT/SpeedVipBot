"""Gifting a product to a user: the admin picks a plan and the buyer gets it for free.

The gift runs through exactly the same code a real purchase does — `purchase.checkout()` with a
price of zero, then the kind's own `place_order()` and provisioning — rather than hand-writing a
Service row. That way the order looks and behaves like any other: it shows up in «سرویس‌های من»,
it can be renewed, it expires on schedule, it counts in the data centre, and a zero-Toman PAID
invoice records who gave it and when. Nothing is charged, no wallet balance moves, and no referral
commission is paid, because the amount is zero.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Category, Product, Service, User, VirtualOrder
from app.services import purchase
from app.services import vpn as vpn_service

logger = logging.getLogger(__name__)

# The kinds a gift can create end to end without asking the admin for anything else. VPS, domain
# and reseller orders need provider/registrar input per order, and a bot licence is issued by its
# own flow, so they are not offered here.
GIFTABLE = (ProductKind.VPN, ProductKind.VIRTUAL)


class GiftError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class GiftResult:
    service: Service
    # VPN only: what provisioning did. "ok" = delivered, "no_panel"/"error"/… = needs the admin.
    provision_status: str = ""
    provision_error: str = ""
    # The buyer's delivery message, ready to send (VPN only; virtual orders are delivered by hand).
    delivery: vpn_service.Delivery | None = None

    @property
    def delivered(self) -> bool:
        return self.delivery is not None


async def giftable_products(session: AsyncSession, kind: ProductKind) -> list[Product]:
    """Active, in-stock products of one kind, newest first."""
    rows = (
        await session.execute(
            select(Product)
            .where(Product.kind == kind.value, Product.is_active.is_(True))
            .order_by(Product.id.desc())
        )
    ).scalars().all()
    return [p for p in rows if p.stock is None or p.stock > 0]


async def product_label(session: AsyncSession, product: Product) -> str:
    """"plan (category)" — what the admin picks from."""
    if not product.category_id:
        return product.title
    category = await session.get(Category, product.category_id)
    return f"{product.title} ({category.title})" if category is not None else product.title


async def _free_quote() -> purchase.Quote:
    return purchase.Quote(base_price=0)


async def gift(
    app: App, session: AsyncSession, *, user_id: int, product_id: int, admin_id: int
) -> GiftResult:
    """Create the gifted order. Raises GiftError; on an error nothing is written.

    The caller commits and then sends `GiftResult.delivery` to the buyer (VPN), or sends them to
    the virtual-delivery screen so the admin can hand the goods over (virtual).
    """
    if await session.get(User, user_id) is None:
        raise GiftError("user_missing")
    product = await session.get(Product, product_id)
    if product is None or not product.is_active:
        raise GiftError("unavailable")
    if product.stock is not None and product.stock <= 0:
        raise GiftError("sold_out")

    if product.kind == ProductKind.VPN.value:
        return await _gift_vpn(app, session, user_id=user_id, product=product)
    if product.kind == ProductKind.VIRTUAL.value:
        return await _gift_virtual(session, app, user_id=user_id, product=product)
    raise GiftError("unsupported_kind")


async def _gift_vpn(app: App, session: AsyncSession, *, user_id: int, product: Product) -> GiftResult:
    try:
        order = await vpn_service.order_for_product(app, session, product.id)
    except vpn_service.OrderError as exc:
        raise GiftError(exc.message) from exc
    order.username = await vpn_service.free_random_username(session, order.panel_id)
    order.base_price = 0
    try:
        placed = await vpn_service.place_order(
            app, session, user_id=user_id, order=order, quote=purchase.Quote(base_price=0)
        )
    except vpn_service.UsernameTaken as exc:
        raise GiftError("name_taken") from exc
    except vpn_service.OrderError as exc:
        raise GiftError(exc.message) from exc
    return GiftResult(service=placed.service)


async def _gift_virtual(session: AsyncSession, app: App, *, user_id: int, product: Product) -> GiftResult:
    """A virtual order starts PENDING, exactly like a paid one: the admin delivers it by hand from
    «خدمات مجازی», which is where the account details or file actually come from."""
    async with session.begin_nested():
        result = await purchase.checkout(
            session,
            app,
            user_id=user_id,
            kind=ProductKind.VIRTUAL,
            quote=purchase.Quote(base_price=0),
            title=product.title,
            product_id=product.id,
        )
        service = await purchase.create_service(
            session,
            user_id=user_id,
            kind=ProductKind.VIRTUAL,
            title=product.title,
            price=0,
            product_id=product.id,
            status=ServiceStatus.PENDING,
        )
        result.invoice.service_id = service.id
        session.add(VirtualOrder(service_id=service.id))
        if product.stock is not None:
            product.stock -= 1
        await session.flush()
    return GiftResult(service=service)
