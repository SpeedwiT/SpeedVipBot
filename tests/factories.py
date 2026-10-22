"""Small helpers to create test data. Feature tests may add their own helpers in their own files."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import PanelType, ProductKind, ServiceStatus
from app.db.models import Category, Panel, Product, Service, User


async def make_user(session: AsyncSession, user_id: int = 5001, *, balance: int = 0, **fields: Any) -> User:
    user = await session.get(User, user_id)
    if user is None:
        user = User(id=user_id, full_name=fields.pop("full_name", f"User {user_id}"), balance=balance, **fields)
        session.add(user)
    else:
        user.balance = balance
        for key, value in fields.items():
            setattr(user, key, value)
    await session.commit()
    return user


async def make_panel(session: AsyncSession, app: App, **fields: Any) -> Panel:
    panel = Panel(
        name=fields.pop("name", "Main panel"),
        type=fields.pop("type", PanelType.MARZBAN.value),
        base_url=fields.pop("base_url", "https://panel.example.com"),
        username=fields.pop("username", "admin"),
        password_enc=app.cipher.encrypt(fields.pop("password", "secret")),
        sub_url=fields.pop("sub_url", "https://sub.example.com"),
        options=fields.pop("options", {}),
        **fields,
    )
    session.add(panel)
    await session.commit()
    return panel


async def make_category(session: AsyncSession, kind: ProductKind = ProductKind.VPN, **fields: Any) -> Category:
    category = Category(kind=kind.value, title=fields.pop("title", "ویژه تانل"), **fields)
    session.add(category)
    await session.commit()
    return category


async def make_product(session: AsyncSession, kind: ProductKind = ProductKind.VPN, **fields: Any) -> Product:
    product = Product(
        kind=kind.value,
        title=fields.pop("title", "20 گیگ"),
        price=fields.pop("price", 80_000),
        **fields,
    )
    session.add(product)
    await session.commit()
    return product


async def make_service(
    session: AsyncSession,
    user_id: int,
    kind: ProductKind = ProductKind.VPN,
    *,
    status: ServiceStatus = ServiceStatus.ACTIVE,
    expires_at: datetime | None = None,
    **fields: Any,
) -> Service:
    service = Service(
        user_id=user_id,
        kind=kind.value,
        title=fields.pop("title", "سرویس تست"),
        status=status.value,
        price=fields.pop("price", 0),
        expires_at=expires_at,
        **fields,
    )
    session.add(service)
    await session.commit()
    return service
