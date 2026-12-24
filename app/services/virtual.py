"""Virtual services (Telegram Premium, AI subscriptions, ...): products sold with the wallet and delivered by
an admin. Products are `Product(kind="virtual")` in `Category(kind="virtual")`; `Product.specs["input_prompt"]`
is the question asked from the buyer (e.g. their @username), `Product.stock` None = unlimited.

Order life cycle: PENDING (paid) -> ACTIVE (delivered; expires after `Product.days` when > 0) or
CANCELLED (rejected and refunded).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, ProductKind, ServiceStatus
from app.db.models import Category, Invoice, Product, Service, VirtualOrder
from app.services.purchase import CheckoutResult, Quote, checkout, create_service, refund

KIND = ProductKind.VIRTUAL
INPUT_MAX = 300
DELIVERY_MAX = 2000
REASON_MAX = 300


class VirtualError(Exception):
    """reason: unavailable | sold_out | not_found | handled"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def now() -> datetime:
    return datetime.now(timezone.utc)


NUMBER_APPS = {"telegram": "تلگرام"}  # apps a virtual number can be sold for (login code sent by an admin)
CODE_COOLDOWN = timedelta(seconds=60)  # between two login-code requests of one order
CODE_MAX = 64


def number_app(product: Product | None) -> str | None:
    """The app this product is a virtual number for (e.g. "telegram"), None for other virtual services."""
    value = str(((product.specs or {}) if product is not None else {}).get("number_app") or "")
    return value if value in NUMBER_APPS else None


async def request_code(session: AsyncSession, service_id: int, user_id: int) -> tuple[Service, VirtualOrder]:
    """The buyer of a delivered virtual number asks for its login code.
    Raises VirtualError: not_found | not_ready (not delivered / not a number) | cooldown."""
    service, order = await _locked_order(session, service_id)
    if service.user_id != user_id:
        raise VirtualError("not_found")
    product = await session.get(Product, service.product_id) if service.product_id else None
    if number_app(product) is None or service.status != ServiceStatus.ACTIVE.value:
        raise VirtualError("not_ready")
    if order.code_requested_at is not None and now() - order.code_requested_at < CODE_COOLDOWN:
        raise VirtualError("cooldown")
    order.code_requested_at = now()
    await session.flush()
    return service, order


async def add_code(session: AsyncSession, service_id: int, code: str, admin_id: int | None) -> tuple[Service, VirtualOrder]:
    """An admin sends a login code for a delivered virtual number (kept in the order's history)."""
    service, order = await _locked_order(session, service_id)
    if service.status not in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        raise VirtualError("not_ready")
    order.login_codes = [*(order.login_codes or []), {"code": code[:CODE_MAX], "at": now().isoformat(), "by": admin_id}]
    order.code_requested_at = None
    await session.flush()
    return service, order


def input_prompt(product: Product) -> str:
    return str((product.specs or {}).get("input_prompt") or "").strip()


def product_photos(product: Product) -> list[str]:
    """Return ordered list of Telegram photo file_ids (supports multi-photo gallery + legacy single photo)."""
    specs = product.specs or {}
    raw = specs.get("photo_file_ids")
    out: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            s = str(item or "").strip()
            if s and s not in out:
                out.append(s)
    legacy = str(specs.get("photo_file_id") or "").strip()
    if legacy and legacy not in out:
        out.insert(0, legacy)
    return out[:20]


def product_photo(product: Product, index: int = 0) -> str | None:
    photos = product_photos(product)
    if not photos:
        return None
    return photos[index % len(photos)]


def delivery_mode(product: Product | None) -> str:
    """`"instant"` (automatic file/link delivery) or `"manual"` (admin approval)."""
    value = str(((product.specs or {}) if product is not None else {}).get("delivery_mode") or "manual")
    return "instant" if value == "instant" else "manual"


def delivery_files(product: Product | None) -> list[tuple[str, str, str]]:
    """Return list of `(file_id, file_kind, file_name)` configured for instant delivery."""
    specs = (product.specs or {}) if product is not None else {}
    raw = specs.get("delivery_files")
    out: list[tuple[str, str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            fid = str(item.get("file_id") or "").strip()
            if not fid:
                continue
            fkind = str(item.get("file_kind") or "document").strip().lower() or "document"
            fname = str(item.get("file_name") or "").strip()
            out.append((fid, fkind, fname))
    if out:
        return out
    fid = str(specs.get("delivery_file_id") or "").strip()
    if fid:
        fkind = str(specs.get("delivery_file_kind") or "document").strip().lower() or "document"
        fname = str(specs.get("delivery_file_name") or "").strip()
        return [(fid, fkind, fname)]
    return []


def delivery_file(product: Product | None) -> tuple[str | None, str, str]:
    """Return the primary `(file_id, file_kind, file_name)` configured for instant delivery."""
    files = delivery_files(product)
    if files:
        return files[0]
    return None, "document", ""


def delivery_url(product: Product | None) -> str:
    return str(((product.specs or {}) if product is not None else {}).get("delivery_url") or "").strip()


def delivery_note(product: Product | None) -> str:
    return str(((product.specs or {}) if product is not None else {}).get("delivery_note") or "").strip()


def instant_ready(product: Product | None) -> bool:
    """True when instant delivery is enabled and at least a file, link, or note is attached."""
    if delivery_mode(product) != "instant":
        return False
    file_id, _, _ = delivery_file(product)
    return bool(file_id or delivery_url(product) or delivery_note(product))


def build_instant_delivery_text(product: Product) -> str:
    parts: list[str] = []
    note = delivery_note(product)
    if note:
        parts.append(note)
    url = delivery_url(product)
    if url:
        parts.append(f"🔗 لینک دانلود مستقیم:\n{url}")
    if not parts:
        files = delivery_files(product)
        if len(files) > 1:
            parts.append(f"📎 تعداد {len(files)} فایل سفارش شما ارسال شد.")
        elif files:
            _, _, file_name = files[0]
            parts.append(f"📎 فایل سفارش شما ارسال شد{f' ({file_name})' if file_name else ''}.")
    return "\n\n".join(parts)[:DELIVERY_MAX]


def _sellable_clause():  # noqa: ANN202 - SQLAlchemy expression
    return (
        Product.kind == KIND.value,
        Product.is_active.is_(True),
        Product.category_id == Category.id,
        Category.is_active.is_(True),
    )


async def shop_categories(session: AsyncSession, parent_id: int | None = None) -> list[Category]:
    """Active virtual categories (or subcategories of `parent_id`) that have active products or active subcategories."""
    from sqlalchemy import or_
    from sqlalchemy.orm import aliased

    Child = aliased(Category)
    GrandChild = aliased(Category)
    has_products = exists().where(*_sellable_clause())
    has_child_products = exists().where(
        Child.parent_id == Category.id,
        Child.kind == KIND.value,
        Child.is_active.is_(True),
        or_(
            exists().where(Product.kind == KIND.value, Product.is_active.is_(True), Product.category_id == Child.id),
            exists().where(
                GrandChild.parent_id == Child.id,
                GrandChild.kind == KIND.value,
                GrandChild.is_active.is_(True),
                exists().where(Product.kind == KIND.value, Product.is_active.is_(True), Product.category_id == GrandChild.id),
            ),
        ),
    )
    parent_filter = Category.parent_id.is_(None) if parent_id is None else (Category.parent_id == parent_id)
    rows = await session.execute(
        select(Category)
        .where(Category.kind == KIND.value, Category.is_active.is_(True), parent_filter, or_(has_products, has_child_products))
        .order_by(Category.sort_order, Category.id)
    )
    return list(rows.scalars().all())


async def shop_subcategories(session: AsyncSession, parent_id: int) -> list[Category]:
    """Active subcategories under `parent_id` that have active products or nested subcategories."""
    return await shop_categories(session, parent_id=parent_id)


async def shop_products(session: AsyncSession, category_id: int) -> list[Product]:
    rows = await session.execute(
        select(Product)
        .join(Category, Category.id == Product.category_id)
        .where(*_sellable_clause(), Category.id == category_id)
        .order_by(Product.sort_order, Product.price, Product.id)
    )
    return list(rows.scalars().all())


async def sellable(session: AsyncSession, product_id: int | None) -> Product | None:
    """The product if it can be shown in the shop (it may still be sold out)."""
    if not product_id:
        return None
    product = await session.get(Product, product_id)
    if product is None or product.kind != KIND.value or not product.is_active or product.category_id is None:
        return None
    category = await session.get(Category, product.category_id)
    if category is None or not category.is_active:
        return None
    return product


def in_stock(product: Product) -> bool:
    return product.stock is None or product.stock > 0


async def place_order(
    session: AsyncSession, app: App, *, user_id: int, product_id: int, quote: Quote, customer_input: str | None
) -> tuple[Service, CheckoutResult]:
    """Charge the wallet and register a PENDING order (raises VirtualError, InsufficientBalance, DiscountError;
    nothing is left behind on an error)."""
    async with session.begin_nested():
        product = (
            await session.execute(select(Product).where(Product.id == product_id).with_for_update())
        ).scalar_one_or_none()
        if product is None or await sellable(session, product.id) is None:
            raise VirtualError("unavailable")
        if not in_stock(product):
            raise VirtualError("sold_out")
        result = await checkout(
            session, app, user_id=user_id, kind=KIND, quote=quote, title=product.title, product_id=product.id
        )
        auto = instant_ready(product)
        moment = now()
        service = await create_service(
            session, user_id=user_id, kind=KIND, title=product.title, price=quote.final_price,
            product_id=product.id, status=ServiceStatus.ACTIVE if auto else ServiceStatus.PENDING,
        )
        if auto:
            service.expires_at = moment + timedelta(days=product.days) if product.days > 0 else None
        result.invoice.service_id = service.id
        if auto:
            file_id, file_kind, _ = delivery_file(product)
            session.add(
                VirtualOrder(
                    service_id=service.id,
                    customer_input=(customer_input or None),
                    delivery_text=build_instant_delivery_text(product),
                    delivery_file_id=file_id,
                    delivery_file_type=("photo" if file_kind == "photo" else "document") if file_id else None,
                    delivered_at=moment,
                )
            )
        else:
            session.add(VirtualOrder(service_id=service.id, customer_input=(customer_input or None)))
        if product.stock is not None:
            product.stock -= 1
        await session.flush()
    return service, result


async def _locked_order(session: AsyncSession, service_id: int) -> tuple[Service, VirtualOrder]:
    service = (
        await session.execute(
            select(Service).where(Service.id == service_id, Service.kind == KIND.value).with_for_update()
        )
    ).scalar_one_or_none()
    if service is None:
        raise VirtualError("not_found")
    order = await session.get(VirtualOrder, service_id)
    if order is None:
        order = VirtualOrder(service_id=service_id)
        session.add(order)
    return service, order


async def deliver(
    session: AsyncSession, service_id: int, text: str, admin_id: int | None,
    *, file_id: str | None = None, file_type: str | None = None,
) -> tuple[Service, bool]:
    """Deliver a pending order (or replace the delivery text of a delivered one).

    An optional Telegram file can ride with the text so the buyer gets a photo / document /
    archive alongside the written account info. ``file_type`` is ``"photo"`` or ``"document"``
    (empty / unknown values are stored as None so the delivery is text-only).

    Returns (service, first)."""
    service, order = await _locked_order(session, service_id)
    first = service.status == ServiceStatus.PENDING.value
    if not first and service.status not in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        raise VirtualError("handled")
    order.delivery_text = text[:DELIVERY_MAX]
    order.delivered_by = admin_id
    order.delivery_file_id = file_id or None
    order.delivery_file_type = file_type if file_type in ("photo", "document") else None
    if first:
        moment = now()
        order.delivered_at = moment
        product = await session.get(Product, service.product_id) if service.product_id else None
        days = product.days if product is not None else 0
        service.expires_at = moment + timedelta(days=days) if days > 0 else None
        service.status = ServiceStatus.ACTIVE.value
    await session.flush()
    return service, first


async def purchase_invoice(session: AsyncSession, service_id: int) -> Invoice | None:
    return (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.service_id == service_id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
            )
            .order_by(Invoice.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def reject(session: AsyncSession, service_id: int, reason: str, admin_id: int | None) -> tuple[Service, int]:
    """Reject a pending order: refund the wallet, release the stock. Returns (service, refunded amount)."""
    service, order = await _locked_order(session, service_id)
    if service.status != ServiceStatus.PENDING.value:
        raise VirtualError("handled")
    invoice = await purchase_invoice(session, service_id)
    refunded = 0
    if invoice is not None:
        await refund(session, invoice, reason=f"رد سفارش خدمات مجازی #{service_id}", admin_id=admin_id)
        refunded = invoice.amount
    order.reject_reason = reason[:REASON_MAX]
    order.delivered_by = admin_id
    service.status = ServiceStatus.CANCELLED.value
    if service.product_id:
        product = (
            await session.execute(select(Product).where(Product.id == service.product_id).with_for_update())
        ).scalar_one_or_none()
        if product is not None and product.stock is not None:
            product.stock += 1
    await session.flush()
    return service, refunded


async def pending_count(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(Service).where(
                Service.kind == KIND.value, Service.status == ServiceStatus.PENDING.value
            )
        ) or 0
    )
