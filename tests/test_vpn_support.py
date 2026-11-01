"""Shared fixtures/helpers for the VPN shop tests (fake panel client, shop setup). No tests here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Category, Panel, Product, Service, User, VpnAccount
from app.services import vpn as vpn_service
from app.services.panels.base import (
    InboundInfo,
    PanelClient,
    PanelError,
    PanelStatus,
    UserExists,
    UserNotFound,
    VpnUserInfo,
    VpnUserSpec,
)
from tests.factories import make_category, make_panel, make_product, make_user

GB = 1024**3


@dataclass
class FakePanelState:
    """In-memory panel shared by every FakeClient of a test."""

    users: dict[str, VpnUserInfo] = field(default_factory=dict)
    down: bool = False  # every call raises PanelError
    create_then_fail: bool = False  # create the user, then raise (simulates a timeout after success)
    ghost: set[str] = field(default_factory=set)  # exists for create (UserExists) but invisible to get_user (race)
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def add(self, username: str, **fields: Any) -> VpnUserInfo:
        info = VpnUserInfo(
            username=username,
            status=fields.pop("status", "active"),
            used_bytes=fields.pop("used_bytes", 0),
            data_limit_bytes=fields.pop("data_limit_bytes", 20 * GB),
            expire_at=fields.pop("expire_at", datetime.now(timezone.utc) + timedelta(days=30)),
            sub_url=fields.pop("sub_url", f"https://sub.example.com/sub/{username}-tok"),
            links=fields.pop("links", [f"vless://uuid-{username}@host.example.com:443?security=reality#{username}"]),
            panel_ref=fields.pop("panel_ref", f"ref-{username}"),
            **fields,
        )
        self.users[username] = info
        return info


class FakeClient(PanelClient):
    def __init__(self, panel: Panel, app: App, state: FakePanelState) -> None:
        super().__init__(panel, app)
        self.state = state

    def _check(self) -> None:
        if self.state.down:
            raise PanelError("connection refused")

    async def test_connection(self) -> None:
        self._check()

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        self.state.calls.append(("create", spec))
        self._check()
        if spec.username in self.state.ghost:
            self.state.ghost.discard(spec.username)  # the suffixed retry then succeeds
            raise UserExists(spec.username)
        if spec.username in self.state.users:
            raise UserExists(spec.username)
        info = self.state.add(
            spec.username, data_limit_bytes=spec.data_limit_bytes, expire_at=spec.expire_at
        )
        if self.state.create_then_fail:
            self.state.create_then_fail = False
            raise PanelError("read timeout")
        return replace(info, links=list(info.links))

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        self.state.calls.append(("get", username))
        self._check()
        if username in self.state.ghost or username not in self.state.users:
            raise UserNotFound(username)
        info = self.state.users[username]
        return replace(info, links=list(info.links))

    async def renew_user(
        self,
        username: str,
        *,
        data_limit_bytes: int | None,
        expire_at: datetime | None,
        reset_usage: bool = True,
        panel_ref: str | None = None,
    ) -> VpnUserInfo:
        self.state.calls.append(("renew", (username, data_limit_bytes, expire_at, reset_usage)))
        self._check()
        if username not in self.state.users:
            raise UserNotFound(username)
        info = self.state.users[username]
        info.data_limit_bytes = data_limit_bytes
        info.expire_at = expire_at
        info.status = "active"
        if reset_usage:
            info.used_bytes = 0
        return replace(info, links=list(info.links))

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        self.state.users.pop(username, None)

    async def system_status(self) -> PanelStatus:
        return PanelStatus()

    async def list_inbounds(self) -> list[InboundInfo]:
        return []


@pytest.fixture
def panel_state(monkeypatch) -> FakePanelState:
    state = FakePanelState()
    monkeypatch.setattr(vpn_service, "get_client", lambda panel, app: FakeClient(panel, app, state))
    return state


@dataclass
class Shop:
    panel: Panel | None
    category: Category
    product: Product
    user: User


async def setup_shop(
    session: AsyncSession,
    app: App,
    *,
    balance: int = 200_000,
    stock: int | None = None,
    with_panel: bool = True,
    user_id: int = 5001,
) -> Shop:
    panel = await make_panel(session, app) if with_panel else None
    category = await make_category(
        session, title="ویژه تانل", icon="💎", panel_id=panel.id if panel else None, test_enabled=True
    )
    product = await make_product(
        session,
        title="20 گیگ",
        price=80_000,
        data_gb=20,
        days=30,
        user_limit=2,
        category_id=category.id,
        stock=stock,
        description="مناسب استفاده‌ی روزمره",
    )
    user = await make_user(session, user_id, balance=balance, full_name="Ali")
    return Shop(panel, category, product, user)


async def make_vpn_service(
    session: AsyncSession,
    state: FakePanelState,
    user_id: int,
    panel: Panel | None,
    *,
    product: Product | None = None,
    username: str = "ali12",
    gb: int = 20,
    days: int = 30,
    used_gb: float = 0,
    expires_in: timedelta | None = timedelta(days=10),
    status: ServiceStatus = ServiceStatus.ACTIVE,
    is_test: bool = False,
    custom: bool = False,
    on_panel: bool = True,
    **service_fields: Any,
) -> tuple[Service, VpnAccount]:
    expires_at = datetime.now(timezone.utc) + expires_in if expires_in is not None else None
    service = Service(
        user_id=user_id,
        kind=ProductKind.VPN.value,
        product_id=product.id if product else None,
        title=f"{username} · {product.title if product else 'پلن'}",
        status=status.value,
        price=product.price if product else 0,
        expires_at=expires_at,
        **service_fields,
    )
    session.add(service)
    await session.flush()
    account = VpnAccount(
        service_id=service.id,
        panel_id=panel.id if panel else None,
        username=username,
        data_limit_gb=gb,
        days=days,
        user_limit=0,
        used_bytes=int(used_gb * GB),
        sub_url=f"https://sub.example.com/sub/{username}-tok",
        links=[f"vless://uuid-{username}@host.example.com:443?security=reality#{username}"],
        panel_ref=f"ref-{username}",
        is_test=is_test,
        custom=custom,
    )
    session.add(account)
    await session.commit()
    if on_panel:
        state.add(username, data_limit_bytes=gb * GB if gb else None, expire_at=expires_at, used_bytes=int(used_gb * GB))
    return service, account


async def fresh(session: AsyncSession, model: type, ident: Any) -> Any:
    """Reload one row (the handlers committed in their own sessions)."""
    return await session.get(model, ident, populate_existing=True)
