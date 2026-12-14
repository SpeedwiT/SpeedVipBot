"""Timed festival / campaign discount system (percentage or fixed amount, date range or N-day duration)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Service
from app.services.settings import K
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.utils.text import to_en_digits

try:
    import jdatetime
except ImportError:  # pragma: no cover
    jdatetime = None

FESTIVAL_SCOPES = {
    "all": "همه محصولات",
    "vpn": "VPN",
    "vps": "سرور مجازی (VPS)",
    "virtual": "خدمات مجازی",
    "domain": "دامنه",
    "reseller": "پنل نمایندگی",
    "botlicense": "لایسنس ربات",
}

_DATE_RE = re.compile(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[\sT]+(\d{1,2}):(\d{1,2}))?$")


def _parse_iso(val: object) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_festival_datetime(raw: str, tz: Any) -> datetime | None:
    """Parse Jalali (`1405/09/25 [18:00]`) or Gregorian (`2026-12-20 [18:00]`) into UTC datetime."""
    s = to_en_digits((raw or "").strip())
    m = _DATE_RE.match(s)
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hour = int(m.group(4) or 0)
    minute = int(m.group(5) or 0)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    try:
        if 1300 <= year <= 1599 and jdatetime is not None:
            jdt = jdatetime.datetime(year, month, day, hour, minute, 0)
            gdt = jdt.togregorian()
            return gdt.replace(tzinfo=tz).astimezone(timezone.utc)
        dt = datetime(year, month, day, hour, minute, 0, tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def get_festival(app: App) -> dict[str, Any]:
    raw = await app.settings.get(K.FESTIVAL_DISCOUNT)
    return dict(raw) if isinstance(raw, dict) else {}


async def save_festival(app: App, data: dict[str, Any]) -> None:
    await app.settings.set(K.FESTIVAL_DISCOUNT, data)


async def active_festival(
    app: App,
    kind: str | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return the active festival config if enabled, within `[starts_at, ends_at)`, and matching `kind`."""
    cfg = await get_festival(app)
    if not cfg.get("enabled"):
        return None
    percent = int(cfg.get("percent") or 0)
    amount = int(cfg.get("amount") or 0)
    if percent <= 0 and amount <= 0:
        return None
    scope = str(cfg.get("scope") or "all")
    if kind and scope != "all" and scope != kind:
        return None
    current = now or datetime.now(timezone.utc)
    starts = _parse_iso(cfg.get("starts_at"))
    ends = _parse_iso(cfg.get("ends_at"))
    if starts is not None and current < starts:
        return None
    if ends is not None and current >= ends:
        return None
    return cfg


def compute_festival_discount(cfg: dict[str, Any], base_price: int) -> int:
    if base_price <= 0:
        return 0
    percent = int(cfg.get("percent") or 0)
    amount = int(cfg.get("amount") or 0)
    if percent > 0:
        return min(base_price, base_price * min(percent, 100) // 100)
    if amount > 0:
        return min(base_price, amount)
    return 0


async def apply_festival_price(
    app: App,
    base_price: int,
    *,
    kind: str | None = None,
    now: datetime | None = None,
) -> tuple[int, int, dict[str, Any] | None]:
    """Return `(final_price, discount_amount, active_festival_or_none)`."""
    cfg = await active_festival(app, kind=kind, now=now)
    if cfg is None:
        return base_price, 0, None
    disc = compute_festival_discount(cfg, base_price)
    return max(0, base_price - disc), disc, cfg


def make_duration_festival(
    *,
    title: str = "جشنواره تخفیف",
    percent: int = 0,
    amount: int = 0,
    days: int = 7,
    scope: str = "all",
    now: datetime | None = None,
) -> dict[str, Any]:
    start = now or datetime.now(timezone.utc)
    end = start + timedelta(days=max(1, days))
    return {
        "enabled": True,
        "title": title.strip() or "جشنواره تخفیف",
        "percent": max(0, min(100, percent)),
        "amount": max(0, amount),
        "scope": scope if scope in FESTIVAL_SCOPES else "all",
        "starts_at": start.isoformat(),
        "ends_at": end.isoformat(),
    }


# ------------------------------------------------------------------ First-time VPN buyer offer


async def get_first_vpn_offer(app: App) -> dict[str, Any]:
    raw = await app.settings.get(K.VPN_FIRST_OFFER)
    return dict(raw) if isinstance(raw, dict) else {}


async def save_first_vpn_offer(app: App, data: dict[str, Any]) -> None:
    await app.settings.set(K.VPN_FIRST_OFFER, data)


async def is_first_vpn_buyer(session: AsyncSession, user_id: int) -> bool:
    """True iff the user has zero non-free, non-failed VPN services (one-time per user)."""
    paid_count = (
        await session.execute(
            select(func.count())
            .select_from(Service)
            .where(
                Service.user_id == user_id,
                Service.kind == ProductKind.VPN.value,
                Service.price > 0,
                Service.status != ServiceStatus.FAILED.value,
            )
        )
    ).scalar_one()
    return int(paid_count or 0) == 0


async def apply_first_vpn_offer(
    app: App,
    session: AsyncSession,
    user_id: int,
    base_price: int,
) -> tuple[int, int, dict[str, Any] | None]:
    """Return `(final_price, discount_amount, offer_cfg_or_none)` if user is eligible."""
    if base_price <= 0:
        return base_price, 0, None
    cfg = await get_first_vpn_offer(app)
    if not cfg.get("enabled"):
        return base_price, 0, None
    if not await is_first_vpn_buyer(session, user_id):
        return base_price, 0, None
    disc = compute_festival_discount(cfg, base_price)
    if disc <= 0:
        return base_price, 0, None
    return max(0, base_price - disc), disc, cfg
