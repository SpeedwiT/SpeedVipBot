"""Web admin: who may manage the site, and the settings/catalogue writes they perform."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.config import get_settings
from app.db.models import Category, Invoice, Panel, Product, Service, Setting, User, WalletTransaction, WebIdentity

settings = get_settings()


async def is_admin(session: AsyncSession, user_id: int | None) -> bool:
    if user_id is None:
        return False
    # a bot admin (shared `admins` table), or listed in SITE_ADMINS (by id or linked email)
    from sqlalchemy import text
    if await session.scalar(text("SELECT 1 FROM admins WHERE user_id = :u"), {"u": user_id}):
        return True
    allow = {x.strip().lower() for x in settings.site_admins.split(",") if x.strip()}
    if str(user_id) in allow:
        return True
    if allow:
        emails = (await session.execute(
            select(WebIdentity.email).where(WebIdentity.user_id == user_id, WebIdentity.email.is_not(None))
        )).scalars().all()
        if any((e or "").lower() in allow for e in emails):
            return True
    return False


async def set_setting(session: AsyncSession, key: str, value: Any) -> None:
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


async def dashboard(session: AsyncSession) -> dict[str, Any]:
    users = await session.scalar(select(func.count()).select_from(User))
    services = await session.scalar(select(func.count()).select_from(Service))
    pending_topups = await session.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.kind == "topup", Invoice.status == "review")
    )
    revenue = await session.scalar(
        select(func.coalesce(func.sum(Invoice.amount), 0)).where(Invoice.kind == "topup", Invoice.status == "paid")
    )
    return {"users": users or 0, "services": services or 0, "pending_topups": pending_topups or 0,
            "revenue": int(revenue or 0)}


async def all_products(session: AsyncSession) -> list[Product]:
    return list((await session.execute(select(Product).order_by(Product.kind, Product.sort_order, Product.id))).scalars())


async def all_categories(session: AsyncSession) -> list[Category]:
    return list((await session.execute(select(Category).order_by(Category.kind, Category.sort_order))).scalars())


async def pending_topups(session: AsyncSession) -> list[tuple[Invoice, User | None]]:
    rows = (await session.execute(
        select(Invoice, User).join(User, User.id == Invoice.user_id, isouter=True)
        .where(Invoice.kind == "topup", Invoice.status == "review").order_by(Invoice.id.desc())
    )).all()
    return [(inv, u) for inv, u in rows]


async def approve_topup(session: AsyncSession, invoice_id: int, admin_id: int, approve: bool,
                        reason: str | None = None) -> bool:
    inv = (await session.execute(
        select(Invoice).where(Invoice.id == invoice_id).with_for_update()
    )).scalar_one_or_none()
    if inv is None or inv.kind != "topup" or inv.status != "review":
        return False
    if approve:
        user = (await session.execute(select(User).where(User.id == inv.user_id).with_for_update())).scalar_one()
        user.balance += inv.amount
        inv.status = "paid"
        inv.reviewed_by = admin_id
        from datetime import datetime, timezone
        inv.paid_at = datetime.now(timezone.utc)
        session.add(WalletTransaction(user_id=user.id, amount=inv.amount, balance_after=user.balance,
                                      invoice_id=inv.id, reason="topup"))
    else:
        inv.status = "rejected"
        inv.reviewed_by = admin_id
        inv.admin_note = reason
    return True
