"""Dollar prices of products and bot license plans.

* Any form may assign a price as text "$12.5": before the flush it becomes `price_usd=12.5` and the Toman
  `price` from the current dollar rate (settings `usd_rate`, rounded up to `usd_price_step`).
* When an admin types a new Toman price for a dollar-priced item, its dollar price is switched off (the
  rate job would otherwise overwrite the new price). Rate updates set `session.info[SYNC_FLAG]` so their
  own price changes keep the dollar price."""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from app.db.models.catalog import Product
from app.db.models.license import BotLicensePlan
from app.db.models.system import Setting

SYNC_FLAG = "usd_price_sync"
DEFAULT_RATE = 100_000
DEFAULT_STEP = 1000


def usd_token(value: Any) -> Decimal | None:
    """'$12.5' -> Decimal('12.5'); anything else -> None."""
    if not isinstance(value, str) or not value.startswith("$"):
        return None
    try:
        usd = Decimal(value[1:])
    except InvalidOperation:
        return None
    return usd if usd > 0 else None


def _setting(session: Session, key: str, default: int) -> int:
    value = session.execute(select(Setting.value).where(Setting.key == key)).scalar_one_or_none()
    try:
        return int(value) if value else default
    except (TypeError, ValueError):
        return default


def toman(usd: Decimal, rate: int, step: int) -> int:
    value = int((usd * Decimal(rate)).to_integral_value(rounding=ROUND_CEILING))
    step = max(1, step)
    return -(-value // step) * step


@event.listens_for(Session, "before_flush")
def _apply_usd_tokens(session: Session, flush_context: Any, instances: Any) -> None:
    pending = [
        obj for obj in list(session.new) + list(session.dirty)
        if isinstance(obj, (Product, BotLicensePlan)) and usd_token(obj.price) is not None
    ]
    if not pending:
        return
    with session.no_autoflush:
        rate = _setting(session, "usd_rate", DEFAULT_RATE)
        step = _setting(session, "usd_price_step", DEFAULT_STEP)
    for obj in pending:
        usd = usd_token(obj.price)
        assert usd is not None
        obj.price_usd = usd
        obj.price = toman(usd, rate, step)


@event.listens_for(Session, "before_flush")
def _drop_usd_on_manual_price(session: Session, flush_context: Any, instances: Any) -> None:
    if session.info.get(SYNC_FLAG):
        return
    for obj in session.dirty:
        if isinstance(obj, (Product, BotLicensePlan)) and obj.price_usd is not None:
            state = inspect(obj)
            if state.attrs.price.history.has_changes() and not state.attrs.price_usd.history.has_changes():
                obj.price_usd = None
