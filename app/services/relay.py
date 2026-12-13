"""Downstream reseller bot-license relay: lets an admin bot forward a paid customer license
order to the creator's license server («ارسال به سازنده»), show the wholesale cost, poll for the
creator's one-click approval, and automatically deliver the issued license to the customer."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import aiohttp
from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import BotLicenseActivation, Service
from app.services import botlicense as bl
from app.services.notify import safe_send
from app.services.settings import K
from app.utils.text import esc

logger = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=20)


async def _active_code_and_server(app: App, session: AsyncSession) -> tuple[str | None, str]:
    """Return `(license_code, server_url)` of this downstream bot installation."""
    row = await session.scalar(
        select(BotLicenseActivation)
        .where(BotLicenseActivation.revoked.is_(False))
        .order_by(BotLicenseActivation.id.desc())
        .limit(1)
    )
    code = row.code if row is not None else None
    server = (app.config.license_server or "").strip().rstrip("/")
    if not server:
        from app.core import vendor

        server = (vendor.VENDOR_SERVER or "").strip().rstrip("/")
    return code, server


async def save_relay_order(app: App, service_id: int, data: dict[str, Any]) -> None:
    orders = dict(await app.settings.get(K.RELAY_ORDERS) or {})
    orders[str(service_id)] = data
    await app.settings.set(K.RELAY_ORDERS, orders)


async def get_relay_order(app: App, service_id: int) -> dict[str, Any] | None:
    orders = await app.settings.get(K.RELAY_ORDERS) or {}
    val = orders.get(str(service_id))
    return dict(val) if isinstance(val, dict) else None


async def list_relay_orders(app: App) -> list[dict[str, Any]]:
    orders = await app.settings.get(K.RELAY_ORDERS) or {}
    items = [dict(v) for v in orders.values() if isinstance(v, dict)]
    items.sort(key=lambda x: int(x.get("service_id") or 0), reverse=True)
    return items


async def send_to_creator(
    app: App,
    session: AsyncSession,
    bot: Bot,
    order: dict[str, Any],
) -> tuple[bool, dict[str, Any], str]:
    """POST `/api/v1/relay_request` to the creator server. Returns `(ok, updated_order, error_msg)`."""
    code, server = await _active_code_and_server(app, session)
    if not code or not server:
        return False, order, "آدرس سرور لایسنس یا کد لایسنس فعال این ربات یافت نشد."
    me = await bot.me()
    payload = {
        "code": code,
        "bot_id": me.id,
        "bot_username": me.username or "",
        "order_id": int(order.get("service_id") or 0),
        "days": int(order.get("days") or 30),
        "customer_id": int(order.get("customer_id") or 0),
        "customer_name": str(order.get("customer_name") or ""),
        "customer_paid": int(order.get("customer_paid") or 0),
    }
    try:
        async with app.http.post(f"{server}/api/v1/relay_request", json=payload, timeout=TIMEOUT) as resp:
            data = await resp.json()
    except Exception:
        logger.warning("relay_request failed", exc_info=True)
        return False, order, "ارتباط با سرور سازنده برقرار نشد؛ لحظاتی بعد دوباره تلاش کنید."
    if not data.get("ok"):
        return False, order, str(data.get("message") or data.get("error") or "درخواست رد شد.")
    order = {
        **order,
        "status": "sent",
        "request_id": int(data.get("request_id") or 0),
        "vendor_amount": int(data.get("amount") or 0),
        "payment_info": str(data.get("payment_info") or ""),
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }
    await save_relay_order(app, int(order["service_id"]), order)
    return True, order, ""


async def poll_creator(
    app: App,
    session: AsyncSession,
    bot: Bot,
    order: dict[str, Any],
) -> tuple[bool, str, dict[str, Any]]:
    """POST `/api/v1/relay_status`. Returns `(ok, status, updated_order)`."""
    code, server = await _active_code_and_server(app, session)
    req_id = int(order.get("request_id") or 0)
    if not code or not server or not req_id:
        return False, "missing", order
    me = await bot.me()
    payload = {"code": code, "bot_id": me.id, "request_id": req_id}
    try:
        async with app.http.post(f"{server}/api/v1/relay_status", json=payload, timeout=TIMEOUT) as resp:
            data = await resp.json()
    except Exception:
        logger.warning("relay_status failed", exc_info=True)
        return False, "offline", order
    if not data.get("ok"):
        return False, str(data.get("error") or "error"), order
    status = str(data.get("status") or "awaiting_payment")
    if status == "issued" and data.get("license_code"):
        order = {
            **order,
            "status": "delivered",
            "license_code": str(data["license_code"]),
            "install_command": str(data.get("install_command") or ""),
            "delivered_at": datetime.now(timezone.utc).isoformat(),
        }
        await save_relay_order(app, int(order["service_id"]), order)
        await deliver_to_customer(app, bot, session, order)
    elif status == "rejected":
        order = {
            **order,
            "status": "rejected",
            "reject_reason": str(data.get("reject_reason") or ""),
        }
        await save_relay_order(app, int(order["service_id"]), order)
    return True, status, order


async def deliver_to_customer(app: App, bot: Bot, session: AsyncSession, order: dict[str, Any]) -> None:
    """Mark the customer's botlicense service ACTIVE and send the issued license directly."""
    service_id = int(order.get("service_id") or 0)
    service = await session.get(Service, service_id)
    if service is not None:
        service.status = ServiceStatus.ACTIVE.value
        await session.flush()
    customer_id = int(order.get("customer_id") or 0)
    code = str(order.get("license_code") or "")
    cmd = str(order.get("install_command") or "")
    cmd_block = f"\n\n🖥 دستور نصب تک‌خطی روی سرور لینوکس:\n<code>{esc(cmd)}</code>" if cmd else ""
    text = (
        "🎉 <b>لایسنس ربات شما صادر و تحویل داده شد!</b>\n\n"
        f"🔑 کد لایسنس:\n<code>{esc(code)}</code>"
        f"{cmd_block}\n\n"
        "برای راهنمای نصب روی سرور یا هاست می‌توانید از پشتیبانی همین ربات استفاده کنید."
    )
    if customer_id and code:
        await safe_send(bot, customer_id, text)
