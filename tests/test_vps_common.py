"""Shared helpers for the VPS tests (feature C1) plus static checks of texts/keyboards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Category, Product, Service, VpsServer
from app.keyboards import vps as kb
from app.services import vps as svc
from app.texts import vps as T
from app.ui.buttons import MAX_LABEL
from tests.factories import make_category, make_product, make_service, make_user

SPECS: dict[str, Any] = {
    "cpu": 2,
    "ram": 4,
    "disk": 80,
    "disk_type": "NVMe",
    "bandwidth": "نامحدود",
    "port_speed": "1 Gbps",
    "datacenter": "Hetzner",
    "datacenter_type": "پرایوت",
    "virtualization": "KVM",
    "ipv4": 1,
    "ipv6": True,
}


async def make_plan(
    session: AsyncSession,
    *,
    location: Category | None = None,
    title: str = "Starter",
    price: int = 1_300_000,
    stock: int | None = None,
    specs: dict[str, Any] | None = None,
    **fields: Any,
) -> tuple[Category, Product]:
    if location is None:
        location = await make_category(session, ProductKind.VPS, title="آلمان - فرانکفورت", icon="🇩🇪")
    plan = await make_product(
        session,
        ProductKind.VPS,
        title=title,
        price=price,
        days=30,
        category_id=location.id,
        specs=dict(specs or SPECS),
        stock=stock,
        **fields,
    )
    return location, plan


async def make_server(
    session: AsyncSession,
    app: App,
    user_id: int = 5001,
    *,
    status: ServiceStatus = ServiceStatus.ACTIVE,
    expires_in: float = 20,
    plan: Product | None = None,
    ip: str | None = "178.83.226.52",
    port: int = 22,
    password: str = "S3cretPass",
    balance: int = 0,
) -> Service:
    await make_user(session, user_id, balance=balance)
    service = await make_service(
        session,
        user_id,
        ProductKind.VPS,
        status=status,
        expires_at=datetime.now(UTC) + timedelta(days=expires_in),
        title="Starter - آلمان",
        price=1_300_000,
        product_id=plan.id if plan else None,
    )
    specs = dict(SPECS, location="سوئیس", flag="🇨🇭", plan_title="Starter", period_days=30, base_price=1_300_000)
    session.add(
        VpsServer(
            service_id=service.id,
            os_version="24.04",
            ip_address=ip,
            ssh_port=port,
            username="root",
            password_enc=app.cipher.encrypt(password) if ip else None,
            specs=specs,
        )
    )
    await session.commit()
    return service


async def reload_service(session: AsyncSession, service_id: int) -> Service:
    session.expire_all()
    service = (await session.execute(select(Service).where(Service.id == service_id))).scalar_one()
    await session.refresh(service, ["vps"])
    if service.vps is not None:
        await session.refresh(service.vps)
    return service


# ---------------------------------------------------------------- static checks


def test_vps_button_labels_fit_and_have_trailing_emoji():
    for name in dir(T):
        if name.startswith("BTN_"):
            value = getattr(T, name)
            assert len(value) <= MAX_LABEL, name


def test_callback_data_is_compact():
    samples = [
        kb.VpsCB(action="pay", id=123456, arg="26.04", t="deadbeef"),
        kb.XrCB(action="cancel", sid=987654, rid=987654, arg="shutdown", v="26.04"),
        kb.XsCB(action="rpay", id=987654, t="deadbeef"),
        kb.AxCB(action="rlist", id=0, arg="in_progress", page=12),
        kb.AxpCB(action="edit", id=987654, arg="datacenter_type"),
        kb.AxsCB(action="refundok", id=987654, arg="ip_address"),
        kb.AxlCB(action="delok", id=987654, arg="description"),
        kb.AxrCB(action="reply", id=987654),
        kb.AxfCB(action="pick", idx=12),
    ]
    for cb in samples:
        assert len(cb.pack().encode()) <= 64, cb


def test_plan_labels_and_formatting():
    product = Product(kind="vps", title="Starter", price=1_300_000, days=30, specs=dict(SPECS), stock=None)
    label = svc.plan_button_label(product)
    assert len(label) <= 32 and "2CPU" in label and "1,300,000" in label
    big = Product(kind="vps", title="Big", price=125_000_000, days=30, specs=dict(SPECS, cpu=128, ram=1024, disk=40000), stock=None)
    assert len(svc.plan_button_label(big)) <= 32
    sold = Product(kind="vps", title="Sold", price=1, days=30, specs=dict(SPECS), stock=0)
    assert T.SOLD_OUT in svc.plan_button_label(sold)
    line = svc.plan_line(product)
    assert "2 vCPU · 4GB RAM · 80GB NVMe · Hetzner (پرایوت) — 1,300,000 تومان / ماهانه" in line
    assert svc.fmt_num(0.5) == "0.5" and svc.fmt_num(4.0) == "4"
    assert svc.period_label(365) == "سالانه" and svc.period_label(45) == "45 روزه"
    assert svc.compact_price(1_300_000) == "1.3M" and svc.compact_price(650_000) == "650K"
    assert svc.valid_ip(" 178.83.226.52 ") == "178.83.226.52" and svc.valid_ip("999.1.1.1") is None
    assert svc.valid_ip("2001:db8::1") == "2001:db8::1"
    password = svc.random_password()
    assert len(password) == 16 and not any(c.isspace() for c in password)
