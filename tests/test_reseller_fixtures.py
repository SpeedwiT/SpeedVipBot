"""Shared helpers for the reseller tests: a fake panel client and data builders (no tests here)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import select

from app.db.enums import PanelType, ProductKind, ServiceStatus
from app.db.models import Panel, Product, ResellerAccount, Service
from app.services.panels import base as panel_base
from app.services.panels.base import AdminAccount, UserExists
from app.texts import common
from app.texts import reseller as texts
from tests.factories import make_panel, make_product, make_service, make_user

USER_ID = 5001
ADMIN_ID = 1000
PRODUCT_TITLE = "پنل 500 گیگ"


class FakePanelClient:
    """Stands in for the Marzban/Pasarguard client written by the panels feature."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.error: Exception | None = None
        self.taken: set[str] = set()
        self.login_url = "https://panel.example.com/dashboard"
        self.panels: list[Panel] = []
        self.usage: Any = None  # AdminUsage returned by admin_usage (or an exception to raise)

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        self.calls.append(
            {"username": username, "password": password, "data_limit_bytes": data_limit_bytes, "users_limit": users_limit}
        )
        self.expire_at = expire_at
        if self.error is not None:
            raise self.error
        if username in self.taken:
            raise UserExists(f"admin {username} exists")
        return AdminAccount(username, password, self.login_url, data_limit_bytes, users_limit)

    async def delete_admin(self, username: str) -> None:
        self.deleted.append(username)

    async def admin_usage(self, username: str) -> Any:
        if isinstance(self.usage, Exception):
            raise self.usage
        return self.usage


@pytest.fixture
def fake_panel(monkeypatch) -> FakePanelClient:
    client = FakePanelClient()

    def get_client(panel: Panel, app: Any) -> FakePanelClient:
        client.panels.append(panel)
        return client

    monkeypatch.setattr(panel_base, "get_client", get_client)
    return client


async def setup_shop(
    session,
    app,
    *,
    auto: bool = True,
    panel_type: str = PanelType.MARZBAN.value,
    panel_active: bool = True,
    price: int = 700_000,
    days: int = 30,
    balance: int = 1_000_000,
    **user_fields: Any,
) -> tuple[Panel | None, Product]:
    await make_user(session, USER_ID, balance=balance, full_name="Ali", **user_fields)
    panel = (
        await make_panel(session, app, name="سرور آلمان", type=panel_type, is_active=panel_active) if auto else None
    )
    product = await make_product(
        session,
        ProductKind.RESELLER,
        title=PRODUCT_TITLE,
        price=price,
        days=days,
        panel_id=panel.id if panel else None,
        specs={"traffic_gb": 500, "users": 100, "panel_type": "Marzban"},
        description="پشتیبانی 24 ساعته",
    )
    return panel, product


async def open_product(tg) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_BUY_RESELLER)
    await tg.click(texts.BTN_SHOP)
    await tg.click(PRODUCT_TITLE)


async def make_reseller(
    session,
    app,
    product: Product,
    *,
    user_id: int = USER_ID,
    status: ServiceStatus = ServiceStatus.ACTIVE,
    expires_at: datetime | None = None,
    delivered: bool = True,
    password: str = "Secret123",
    username: str = "ali12",
    auto: bool = False,
    panel_id: int | None = None,
    **service_fields: Any,
) -> Service:
    service = await make_service(
        session,
        user_id,
        ProductKind.RESELLER,
        status=status,
        expires_at=expires_at,
        title=product.title,
        price=product.price,
        product_id=product.id,
        **service_fields,
    )
    session.add(
        ResellerAccount(
            service_id=service.id,
            panel_id=panel_id,
            auto=auto,
            username=username,
            panel_url="https://panel.example.com/dashboard" if delivered else None,
            password_enc=app.cipher.encrypt(password) if delivered else None,
            notes="راهنما: از مرورگر کروم وارد شوید" if delivered else None,
            delivered_at=datetime.now(timezone.utc) if delivered else None,
            delivered_by=ADMIN_ID if delivered else None,
        )
    )
    await session.commit()
    return service


async def fetch(session, service_id: int) -> tuple[Service, ResellerAccount]:
    """Fresh rows (populate_existing: objects the test already holds stay usable)."""
    fresh = {"populate_existing": True}
    service = (
        await session.execute(select(Service).where(Service.id == service_id).execution_options(**fresh))
    ).scalar_one()
    account = (
        await session.execute(
            select(ResellerAccount).where(ResellerAccount.service_id == service_id).execution_options(**fresh)
        )
    ).scalar_one()
    return service, account


async def only_service(session) -> tuple[Service, ResellerAccount]:
    services = (await session.execute(select(Service).where(Service.kind == "reseller"))).scalars().all()
    assert len(services) == 1, services
    return await fetch(session, services[0].id)


def admin_texts(mock_session, chat_id: int = ADMIN_ID) -> list[str]:
    return [m.text or "" for m in mock_session.chat_messages(chat_id)]
