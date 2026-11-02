"""Buying with the wallet and topping it up — writing to the shared ledger exactly like the bot does."""

from __future__ import annotations

import secrets
import string
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Invoice, Service, User, VpnAccount, WalletTransaction


class CheckoutError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def new_code() -> str:
    return "TXN-" + secrets.token_hex(5)


async def _unique_code(session: AsyncSession) -> str:
    for _ in range(6):
        code = new_code()
        if not await session.scalar(select(Invoice.id).where(Invoice.code == code)):
            return code
    return new_code()


def random_username(n: int = 8) -> str:
    return "u" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(n - 1))


async def username_taken(session: AsyncSession, panel_id: int | None, username: str) -> bool:
    cond = VpnAccount.panel_id == panel_id if panel_id is not None else VpnAccount.panel_id.is_(None)
    return bool(await session.scalar(select(VpnAccount.service_id).where(cond, VpnAccount.username == username.lower())))


async def free_username(session: AsyncSession, panel_id: int | None) -> str:
    for _ in range(12):
        name = random_username()
        if not await username_taken(session, panel_id, name):
            return name
    return random_username(12)


async def buy_vpn(session: AsyncSession, *, user_id: int, product, username: str) -> Service:
    """Deduct the wallet and create a PENDING VPN service + account (the bot worker then provisions it)."""
    username = username.lower().strip()
    panel_id = product.panel_id
    if panel_id is None and product.category_id is not None:
        from app.db.models import Category
        cat = await session.get(Category, product.category_id)
        panel_id = cat.panel_id if cat else None

    user = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    if user.balance < product.price:
        raise CheckoutError("insufficient", "موجودی کیف پول کافی نیست.")
    if await username_taken(session, panel_id, username):
        raise CheckoutError("username", "این نام قبلاً استفاده شده است.")

    user.balance -= product.price
    invoice = Invoice(code=await _unique_code(session), user_id=user_id, kind="purchase", method="wallet",
                      status="paid", amount=product.price, product_id=product.id,
                      description=product.title, paid_at=datetime.now(timezone.utc))
    session.add(invoice)
    await session.flush()
    session.add(WalletTransaction(user_id=user_id, amount=-product.price, balance_after=user.balance,
                                  invoice_id=invoice.id, reason="purchase"))
    service = Service(user_id=user_id, kind="vpn", product_id=product.id,
                      title=f"{username} · {product.title}"[:128], status="pending", price=product.price)
    session.add(service)
    await session.flush()
    invoice.service_id = service.id
    session.add(VpnAccount(service_id=service.id, panel_id=panel_id, username=username,
                           data_limit_gb=product.data_gb, days=product.days, user_limit=product.user_limit, links=[]))
    try:
        await session.flush()
    except IntegrityError as exc:
        raise CheckoutError("username", "این نام قبلاً استفاده شده است.") from exc
    return service


async def topup_request(session: AsyncSession, *, user_id: int, amount: int, card_id: int | None,
                        receipt_url: str | None) -> Invoice:
    """A card-to-card top-up awaiting admin review (the admin approves it in the bot or the web admin)."""
    invoice = Invoice(code=await _unique_code(session), user_id=user_id, kind="topup", method="card",
                      status="review", amount=amount, card_id=card_id,
                      gateway_data={"web": True, "receipt_url": receipt_url} if receipt_url else {"web": True},
                      description="شارژ کیف پول از سایت")
    session.add(invoice)
    await session.flush()
    return invoice
