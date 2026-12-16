"""Buying with the wallet: discount codes, checkout, referral commission and refunds.

Typical handler flow (all in one DB transaction):

    quote = await quote_price(session, user_id=user.id, kind=ProductKind.VPN, base_price=product.price, code=code)
    try:
        result = await checkout(session, app, user_id=user.id, kind=ProductKind.VPN, quote=quote,
                                title=product.title, product_id=product.id)
    except InsufficientBalance as exc:
        ... show "not enough balance" with a top-up button for exc.missing ...
    service = await create_service(session, user_id=user.id, kind=ProductKind.VPN, title=..., ...)
    result.invoice.service_id = service.id
    await session.commit()
    await notify_referral(bot, result)   # optional message to the inviter
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus
from app.db.models import DiscountCode, DiscountUsage, Invoice, Service, User
from app.services.settings import K
from app.services.wallet import InsufficientBalance, change_balance, create_invoice

__all__ = [
    "CheckoutResult",
    "DiscountError",
    "InsufficientBalance",
    "Quote",
    "checkout",
    "create_service",
    "quote_price",
    "refund",
]


class DiscountError(Exception):
    """reason: not_found | inactive | expired | used_up | already_used | not_applicable"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Quote:
    base_price: int
    discount_amount: int = 0
    discount_code_id: int | None = None
    code: str | None = None

    @property
    def final_price(self) -> int:
        return max(0, self.base_price - self.discount_amount)


@dataclass
class CheckoutResult:
    invoice: Invoice
    referrer_id: int | None = None
    referral_amount: int = 0


def _discount_value(code: DiscountCode, base_price: int) -> int:
    if code.percent:
        return min(base_price, base_price * min(code.percent, 100) // 100)
    return min(base_price, code.amount)


async def _check_code(
    session: AsyncSession, code: DiscountCode | None, *, user_id: int, kind: ProductKind
) -> DiscountCode:
    if code is None:
        raise DiscountError("not_found")
    if not code.is_active:
        raise DiscountError("inactive")
    if code.expires_at is not None and code.expires_at <= datetime.now(timezone.utc):
        raise DiscountError("expired")
    if code.max_uses is not None and code.used_count >= code.max_uses:
        raise DiscountError("used_up")
    if code.kind and code.kind != kind.value:
        raise DiscountError("not_applicable")
    used_by_user = (
        await session.execute(
            select(func.count())
            .select_from(DiscountUsage)
            .where(DiscountUsage.code_id == code.id, DiscountUsage.user_id == user_id)
        )
    ).scalar_one()
    if code.per_user_limit and used_by_user >= code.per_user_limit:
        raise DiscountError("already_used")
    return code


def product_max_per_user(product: Product) -> int:
    specs = getattr(product, "specs", None) or {}
    try:
        return max(0, int(specs.get("max_per_user") or 0))
    except (TypeError, ValueError):
        return 0


async def user_product_purchases(session: AsyncSession, user_id: int, product_id: int) -> int:
    from sqlalchemy import func
    from app.db.enums import ServiceStatus
    from app.db.models import Service

    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(Service)
                .where(
                    Service.user_id == user_id,
                    Service.product_id == product_id,
                    Service.status != ServiceStatus.CANCELLED.value,
                )
            )
        ).scalar_one()
    )


async def quote_price(
    session: AsyncSession,
    *,
    user_id: int,
    kind: ProductKind,
    base_price: int,
    code: str | None = None,
    app: App | None = None,
) -> Quote:
    """Price for the user, applying active timed festival discount and/or discount code."""
    fest_disc = 0
    fest_label: str | None = None
    if app is not None:
        from app.services import festival

        _, fest_disc, fest_cfg = await festival.apply_festival_price(app, base_price, kind=kind.value)
        if fest_cfg is not None and fest_disc > 0:
            fest_label = str(fest_cfg.get("title") or "جشنواره")
        if kind == ProductKind.VPN:
            _, first_disc, first_cfg = await festival.apply_first_vpn_offer(
                app, session, user_id, max(0, base_price - fest_disc)
            )
            if first_cfg is not None and first_disc > 0:
                fest_disc = min(base_price, fest_disc + first_disc)
                first_title = str(first_cfg.get("title") or "اولین خرید")
                fest_label = f"{fest_label} + {first_title}" if fest_label else first_title

    if not code:
        return Quote(base_price=base_price, discount_amount=fest_disc, code=fest_label if fest_disc > 0 else None)

    normalized = code.strip().upper()
    found = (await session.execute(select(DiscountCode).where(DiscountCode.code == normalized))).scalar_one_or_none()
    checked = await _check_code(session, found, user_id=user_id, kind=kind)
    code_disc = _discount_value(checked, max(0, base_price - fest_disc))
    total_disc = min(base_price, fest_disc + code_disc)
    return Quote(
        base_price=base_price,
        discount_amount=total_disc,
        discount_code_id=checked.id,
        code=checked.code,
    )


async def checkout(
    session: AsyncSession,
    app: App,
    *,
    user_id: int,
    kind: ProductKind,
    quote: Quote,
    title: str,
    product_id: int | None = None,
    service_id: int | None = None,
    invoice_kind: InvoiceKind = InvoiceKind.PURCHASE,
) -> CheckoutResult:
    """Charge the wallet for a purchase/renewal and pay the inviter's referral commission.

    Raises InsufficientBalance (nothing is changed) or DiscountError (code became invalid meanwhile).
    """
    # One savepoint: InsufficientBalance / DiscountError leave nothing behind (no orphan PAID invoice).
    async with session.begin_nested():
        if quote.discount_code_id is not None:
            code = (
                await session.execute(
                    select(DiscountCode).where(DiscountCode.id == quote.discount_code_id).with_for_update()
                )
            ).scalar_one_or_none()
            await _check_code(session, code, user_id=user_id, kind=kind)

        invoice = await create_invoice(
            session,
            user_id=user_id,
            kind=invoice_kind,
            method=PaymentMethod.WALLET,
            amount=quote.final_price,
            status=InvoiceStatus.PAID,
            original_amount=quote.base_price,
            discount_code_id=quote.discount_code_id,
            product_id=product_id,
            service_id=service_id,
            description=title,
        )
        if quote.final_price > 0:
            await change_balance(
                session,
                user_id,
                -quote.final_price,
                reason=invoice_kind.value,
                description=title,
                invoice_id=invoice.id,
            )
        if quote.discount_code_id is not None:
            code.used_count += 1  # type: ignore[union-attr]  # locked above
            session.add(DiscountUsage(code_id=quote.discount_code_id, user_id=user_id, invoice_id=invoice.id))

        result = CheckoutResult(invoice=invoice)
        buyer = await session.get(User, user_id)
        if buyer is not None and buyer.referred_by and quote.final_price > 0:
            enabled, percent = await app.settings.get(K.REFERRAL_ENABLED), await app.settings.get(K.REFERRAL_PERCENT)
            commission = quote.final_price * int(percent or 0) // 100 if enabled else 0
            if commission > 0:
                reward = await create_invoice(
                    session,
                    user_id=buyer.referred_by,
                    kind=InvoiceKind.REFERRAL,
                    method=PaymentMethod.SYSTEM,
                    amount=commission,
                    status=InvoiceStatus.PAID,
                    description=f"پورسانت خرید زیرمجموعه ({invoice.code})",
                )
                await change_balance(
                    session,
                    buyer.referred_by,
                    commission,
                    reason=InvoiceKind.REFERRAL.value,
                    description=reward.description,
                    invoice_id=reward.id,
                )
                referrer = await session.get(User, buyer.referred_by)
                if referrer is not None:
                    referrer.referral_earned += commission
                result.referrer_id, result.referral_amount = buyer.referred_by, commission
        await session.flush()
    return result


async def create_service(
    session: AsyncSession,
    *,
    user_id: int,
    kind: ProductKind,
    title: str,
    price: int,
    product_id: int | None = None,
    status: ServiceStatus = ServiceStatus.PENDING,
    expires_at: datetime | None = None,
) -> Service:
    service = Service(
        user_id=user_id,
        kind=kind.value,
        product_id=product_id,
        title=title,
        status=status.value,
        price=price,
        expires_at=expires_at,
    )
    session.add(service)
    await session.flush()
    return service


async def refund(
    session: AsyncSession,
    invoice: Invoice,
    *,
    reason: str,
    admin_id: int | None = None,
    revert_extras: bool = True,
) -> Invoice | None:
    """Give a paid purchase back to the wallet (e.g. automatic delivery failed). Returns the refund invoice.

    With `revert_extras` the discount-code use is released and the inviter's commission for this purchase
    is taken back (never below a zero balance)."""
    if revert_extras:
        await _revert_extras(session, invoice)
    if invoice.amount <= 0:
        return None
    refund_invoice = await create_invoice(
        session,
        user_id=invoice.user_id,
        kind=InvoiceKind.REFUND,
        method=PaymentMethod.SYSTEM,
        amount=invoice.amount,
        status=InvoiceStatus.PAID,
        service_id=invoice.service_id,
        product_id=invoice.product_id,
        description=f"بازگشت وجه {invoice.code}: {reason}",
        reviewed_by=admin_id,
    )
    await change_balance(
        session,
        invoice.user_id,
        invoice.amount,
        reason=InvoiceKind.REFUND.value,
        description=refund_invoice.description,
        invoice_id=refund_invoice.id,
        created_by=admin_id,
    )
    return refund_invoice


async def _revert_extras(session: AsyncSession, invoice: Invoice) -> None:
    usage = (
        await session.execute(select(DiscountUsage).where(DiscountUsage.invoice_id == invoice.id))
    ).scalar_one_or_none()
    if usage is not None:
        code = (
            await session.execute(select(DiscountCode).where(DiscountCode.id == usage.code_id).with_for_update())
        ).scalar_one_or_none()
        if code is not None and code.used_count > 0:
            code.used_count -= 1
        await session.delete(usage)

    reward = (
        await session.execute(
            select(Invoice).where(
                Invoice.kind == InvoiceKind.REFERRAL.value,
                Invoice.status == InvoiceStatus.PAID.value,
                Invoice.description == f"پورسانت خرید زیرمجموعه ({invoice.code})",
            )
        )
    ).scalar_one_or_none()
    if reward is None or reward.amount <= 0:
        return
    referrer = await session.get(User, reward.user_id, with_for_update=True, populate_existing=True)
    take = min(reward.amount, referrer.balance) if referrer is not None else 0
    if take > 0:
        await change_balance(
            session,
            reward.user_id,
            -take,
            reason=InvoiceKind.REFUND.value,
            description=f"لغو پورسانت خرید {invoice.code} (بازگشت وجه)",
            invoice_id=reward.id,
        )
    if referrer is not None:
        referrer.referral_earned = max(0, referrer.referral_earned - reward.amount)
    reward.status = InvoiceStatus.CANCELLED.value
    reward.admin_note = "لغو به دلیل بازگشت وجه خرید"
