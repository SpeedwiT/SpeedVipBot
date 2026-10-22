"""Wallet: every balance change goes through here (row lock + ledger entry), never `user.balance += x`.

All functions work inside the caller's session/transaction and flush, but do not commit; the caller
commits once the whole operation (e.g. invoice + service creation) succeeded.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Invoice, User, WalletTransaction
from app.utils.codes import new_txn_code


class InsufficientBalance(Exception):
    def __init__(self, balance: int, required: int) -> None:
        super().__init__(f"balance {balance} < required {required}")
        self.balance = balance
        self.required = required

    @property
    def missing(self) -> int:
        return self.required - self.balance


async def lock_user(session: AsyncSession, user_id: int) -> User:
    user = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    return user


async def change_balance(
    session: AsyncSession,
    user_id: int,
    amount: int,
    *,
    reason: str,
    description: str = "",
    invoice_id: int | None = None,
    created_by: int | None = None,
) -> WalletTransaction:
    """Add (amount > 0) or remove (amount < 0) balance atomically. Raises InsufficientBalance."""
    if amount == 0:
        raise ValueError("amount must not be zero")
    user = await lock_user(session, user_id)
    if user.balance + amount < 0:
        raise InsufficientBalance(user.balance, -amount)
    user.balance += amount
    entry = WalletTransaction(
        user_id=user_id,
        amount=amount,
        balance_after=user.balance,
        invoice_id=invoice_id,
        reason=reason,
        description=description,
        created_by=created_by,
    )
    session.add(entry)
    await session.flush()
    return entry


async def create_invoice(
    session: AsyncSession,
    *,
    user_id: int,
    kind: InvoiceKind,
    method: PaymentMethod,
    amount: int,
    status: InvoiceStatus = InvoiceStatus.PENDING,
    **fields: object,
) -> Invoice:
    """Insert an invoice with a fresh unique TXN code (retries on the rare collision)."""
    for _ in range(5):
        invoice = Invoice(
            code=new_txn_code(),
            user_id=user_id,
            kind=kind.value,
            method=method.value,
            status=status.value,
            amount=amount,
            **fields,
        )
        if status == InvoiceStatus.PAID and invoice.paid_at is None:
            invoice.paid_at = datetime.now(timezone.utc)
        try:
            async with session.begin_nested():
                session.add(invoice)
                await session.flush()
            return invoice
        except IntegrityError as exc:
            if "code" not in str(exc.orig):
                raise
    raise RuntimeError("could not generate a unique invoice code")


async def mark_invoice_paid(
    session: AsyncSession, invoice: Invoice, *, reviewed_by: int | None = None, credit: bool = True
) -> Invoice:
    """Mark a pending/review top-up invoice paid and credit the wallet (idempotent per invoice).

    The invoice row is locked first, so two concurrent confirmations (admin click + gateway poll)
    credit only once.
    """
    locked = (await session.execute(select(Invoice).where(Invoice.id == invoice.id).with_for_update())).scalar_one()
    if locked.status == InvoiceStatus.PAID:
        return locked
    if locked.status not in (InvoiceStatus.PENDING, InvoiceStatus.REVIEW):
        raise ValueError(f"invoice {locked.code} is {locked.status}")
    locked.status = InvoiceStatus.PAID.value
    locked.paid_at = datetime.now(timezone.utc)
    locked.reviewed_by = reviewed_by
    if credit:
        await change_balance(
            session,
            locked.user_id,
            locked.amount,
            reason=locked.kind,
            description=f"شارژ کیف پول - {locked.code}",
            invoice_id=locked.id,
            created_by=reviewed_by,
        )
    await session.flush()
    return locked


async def find_invoice(session: AsyncSession, code: str) -> Invoice | None:
    return (await session.execute(select(Invoice).where(Invoice.code == code))).scalar_one_or_none()
