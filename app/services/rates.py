"""Live dollar rate (Toman per USD) and dollar-priced products.

* Auto mode (default): every few minutes the worker reads the USDT/Toman price from several Iranian
  exchanges (Nobitex, Wallex, Bitpin, Tetherland), takes the median of the answers, adds the admin's markup
  and stores it as `K.USD_RATE`, the single rate the whole bot uses (crypto top-ups, dollar prices).
  A jump of more than MAX_JUMP from the last market price is accepted only when two or more exchanges
  agree, so one broken source cannot change prices.
* Manual mode: the admin types the rate.
* Products (and bot license plans) can have `price_usd`; their Toman `price` is recalculated from the
  rate (rounded up to `K.USD_PRICE_STEP`) whenever the rate changes. Editing a product's Toman price by
  hand turns its dollar price off again (see app.db.pricing).
"""

from __future__ import annotations

import asyncio
import logging
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

import aiohttp
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.context import App
from app.db.models import BotLicensePlan, DomainTld, Product
from app.db.pricing import SYNC_FLAG
from app.services.settings import K
from app.utils.text import to_en_digits

logger = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=12)
MAX_JUMP = Decimal("0.20")  # 20 %
MIN_RATE, MAX_RATE = 1_000, 100_000_000  # sanity limits (Toman)
ALERT_KEY = "vipbot:usd-rate:alert"


class RateError(Exception):
    """reason: no_source | jump | manual"""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


# ---------------------------------------------------------------------------- sources (Toman per USDT)


def _number(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number > 0 else None


async def _get_json(http: aiohttp.ClientSession, url: str, params: dict[str, str] | None = None) -> Any:
    async with http.get(url, params=params, timeout=TIMEOUT, headers={"Accept": "application/json",
                                                                      "User-Agent": "SpeedVipBot"}) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


async def nobitex(http: aiohttp.ClientSession, base: str = "https://api.nobitex.ir") -> Decimal | None:
    data = await _get_json(http, f"{base}/market/stats", {"srcCurrency": "usdt", "dstCurrency": "rls"})
    stats = (data or {}).get("stats", {}).get("usdt-rls", {})
    rial = _number(stats.get("latest")) or _number(stats.get("bestSell"))
    return rial / 10 if rial else None


async def wallex(http: aiohttp.ClientSession, base: str = "https://api.wallex.ir") -> Decimal | None:
    data = await _get_json(http, f"{base}/v1/markets")
    symbol = (data or {}).get("result", {}).get("symbols", {}).get("USDTTMN", {})
    return _number(symbol.get("stats", {}).get("lastPrice"))


async def bitpin(http: aiohttp.ClientSession, base: str = "https://api.bitpin.ir") -> Decimal | None:
    data = await _get_json(http, f"{base}/api/v1/mkt/tickers/")
    rows = data if isinstance(data, list) else (data or {}).get("results", [])
    for row in rows or []:
        if str(row.get("symbol", "")).upper() in ("USDT_IRT", "USDTIRT"):
            return _number(row.get("price"))
    return None


async def tetherland(http: aiohttp.ClientSession, base: str = "https://api.tetherland.com") -> Decimal | None:
    data = await _get_json(http, f"{base}/currencies")
    usdt = (data or {}).get("data", {}).get("currencies", {}).get("USDT", {})
    return _number(usdt.get("price"))


SOURCES = {"nobitex": nobitex, "wallex": wallex, "bitpin": bitpin, "tetherland": tetherland}
SOURCE_NAMES = {"nobitex": "نوبیتکس", "wallex": "والکس", "bitpin": "بیت‌پین", "tetherland": "تترلند"}


async def fetch_quotes(http: aiohttp.ClientSession, sources: dict[str, Any] | None = None) -> dict[str, Decimal]:
    """Toman per USDT from every exchange that answered with a sane number."""
    sources = sources or SOURCES

    async def one(name: str, fetch: Any) -> tuple[str, Decimal | None]:
        try:
            return name, await fetch(http)
        except Exception as exc:  # any source may be down or change its format
            logger.info("USD rate source %s failed: %r", name, exc)
            return name, None

    results = await asyncio.gather(*(one(name, fetch) for name, fetch in sources.items()))
    return {name: value for name, value in results if value is not None and MIN_RATE <= value <= MAX_RATE}


def combine(quotes: dict[str, Decimal]) -> Decimal:
    return Decimal(statistics.median(sorted(quotes.values())))


# ---------------------------------------------------------------------------- the rate


def apply_markup(market: Decimal, markup_percent: Any) -> int:
    try:
        markup = Decimal(str(markup_percent or 0))
    except InvalidOperation:
        markup = Decimal(0)
    value = market * (1 + markup / 100)
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def toman_from_usd(usd: Decimal, rate: int, step: int = 1000) -> int:
    value = (Decimal(usd) * Decimal(rate)).to_integral_value(rounding=ROUND_CEILING)
    step = max(1, int(step or 1))
    return int(-(-int(value) // step) * step)


@dataclass
class RefreshResult:
    rate: int
    market: Decimal | None = None
    quotes: dict[str, Decimal] = field(default_factory=dict)
    synced: int = 0
    changed: bool = False


async def refresh(app: App, *, sources: dict[str, Any] | None = None) -> RefreshResult:
    """Auto mode: fetch, combine and store the rate, then reprice dollar products. Raises RateError."""
    if await app.settings.get(K.USD_RATE_MODE) != "auto":
        raise RateError("manual")
    quotes = await fetch_quotes(app.http, sources)
    if not quotes:
        raise RateError("no_source")
    market = combine(quotes)
    previous = _number(await app.settings.get(K.USD_RATE_MARKET))
    if previous and abs(market - previous) / previous > MAX_JUMP and len(quotes) < 2:
        raise RateError("jump", f"{previous} -> {market} from one source only")
    rate = apply_markup(market, await app.settings.get(K.USD_RATE_MARKUP))
    old_rate = int(await app.settings.get(K.USD_RATE) or 0)
    await app.settings.set(K.USD_RATE_MARKET, str(market.quantize(Decimal("1"))))
    await app.settings.set(K.USD_RATE_SOURCES, {name: int(value) for name, value in quotes.items()})
    await app.settings.set(K.USD_RATE_AT, datetime.now(timezone.utc).isoformat())
    await app.settings.set(K.USD_RATE, rate)
    async with app.session_factory() as session:
        synced = await sync_prices(app, session, rate)
        await session.commit()
    return RefreshResult(rate=rate, market=market, quotes=quotes, synced=synced, changed=rate != old_rate)


async def set_manual(app: App, rate: int) -> int:
    """Manual mode with this rate; reprices dollar products. Returns how many prices changed."""
    await app.settings.set(K.USD_RATE_MODE, "manual")
    await app.settings.set(K.USD_RATE, rate)
    await app.settings.set(K.USD_RATE_AT, datetime.now(timezone.utc).isoformat())
    async with app.session_factory() as session:
        synced = await sync_prices(app, session, rate)
        await session.commit()
    return synced


async def sync_prices(app: App, session: AsyncSession, rate: int | None = None) -> int:
    """Set the Toman price of every dollar-priced product/plan from the rate; returns how many changed."""
    rate = rate or int(await app.settings.get(K.USD_RATE) or 0)
    if rate <= 0:
        return 0
    step = int(await app.settings.get(K.USD_PRICE_STEP) or 1000)
    changed = 0
    session.info[SYNC_FLAG] = True
    try:
        for model in (Product, BotLicensePlan):
            rows = (await session.execute(select(model).where(model.price_usd.is_not(None)))).scalars().all()
            for row in rows:
                price = toman_from_usd(row.price_usd, rate, step)
                if row.price != price:
                    row.price = price
                    changed += 1
        # Domain TLDs carry two independently dollar-priced fields (register / renew).
        tlds = (
            await session.execute(
                select(DomainTld).where(
                    DomainTld.register_price_usd.is_not(None) | DomainTld.renew_price_usd.is_not(None)
                )
            )
        ).scalars().all()
        for tld in tlds:
            if tld.register_price_usd is not None:
                price = toman_from_usd(tld.register_price_usd, rate, step)
                if tld.register_price != price:
                    tld.register_price = price
                    changed += 1
            if tld.renew_price_usd is not None:
                price = toman_from_usd(tld.renew_price_usd, rate, step)
                if tld.renew_price != price:
                    tld.renew_price = price
                    changed += 1
        await session.flush()
    finally:
        session.info.pop(SYNC_FLAG, None)
    return changed


async def set_usd_price(app: App, session: AsyncSession, item: Product | BotLicensePlan, usd: Decimal | None) -> None:
    """Give an item a dollar price (its Toman price follows the rate) or turn it off (usd=None)."""
    session.info[SYNC_FLAG] = True
    try:
        item.price_usd = usd
        if usd is not None:
            rate = int(await app.settings.get(K.USD_RATE) or 0)
            step = int(await app.settings.get(K.USD_PRICE_STEP) or 1000)
            if rate > 0:
                item.price = toman_from_usd(usd, rate, step)
        await session.flush()
    finally:
        session.info.pop(SYNC_FLAG, None)


# ---------------------------------------------------------------------------- input parsing

_USD_RE = re.compile(r"^(?:\$|usd)?\s*(\d+(?:[.,]\d{1,2})?)\s*(?:\$|usd|دلار)?$", re.IGNORECASE)


def parse_usd(text: str | None) -> Decimal | None:
    """'$12.5', '12.5$', '12.5 دلار', 'usd 12' -> Decimal; plain numbers without a dollar mark -> None."""
    raw = to_en_digits((text or "").strip()).replace("٫", ".").replace("،", ",")
    if not raw or not re.search(r"\$|usd|دلار", raw, re.IGNORECASE):
        return None
    match = _USD_RE.match(raw.replace(" ", "")) or _USD_RE.match(raw)
    if not match:
        return None
    value = Decimal(match.group(1).replace(",", "."))
    return value if Decimal("0.01") <= value <= Decimal("100000") else None


def price_input(text: str | None, low: int, high: int) -> int | str | None:
    """A typed price: '12.5$' -> '$12.5' (dollar price, stored by app.db.pricing), '80000' -> 80000 (Toman,
    within low..high), else None."""
    usd = parse_usd(text)
    if usd is not None:
        return "$" + format(usd.normalize(), "f")
    from app.utils.text import parse_int

    value = parse_int(text)
    return value if value is not None and low <= value <= high else None


def show_price_input(value: object) -> str:
    """Form summary of a price value (int Toman or '$12.5')."""
    from app.utils.text import money

    if isinstance(value, str) and value.startswith("$"):
        return f"{value[1:]}$ (دلاری، با نرخ لحظه‌ای)"
    return money(int(value or 0))  # type: ignore[arg-type]


def item_price(item: object) -> str:
    """Admin card: '1,250,000 تومان' or '1,250,000 تومان (💵 12.5$ دلاری)'."""
    from app.utils.text import money

    price_val = int(getattr(item, "price", 0) or 0)
    text = "رایگان 🎁" if price_val == 0 else money(price_val)
    usd = getattr(item, "price_usd", None)
    return f"{text} (💵 {format_usd(usd)} دلاری)" if usd is not None else text


def format_usd(value: Decimal | None) -> str:
    if value is None:
        return "—"
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{text}$"


async def alert_failure(app: App, bot: Any, error: RateError) -> None:
    """Tell the admins (at most every 3 hours) that the live rate could not be updated."""
    from app.services.notify import notify_admins
    from app.texts import rates as t

    try:
        if not await app.redis.set(ALERT_KEY, 1, nx=True, ex=3 * 3600):
            return
    except Exception:
        logger.warning("Could not throttle the USD rate alert", exc_info=True)
    rate = int(await app.settings.get(K.USD_RATE) or 0)
    await notify_admins(bot, app, t.ADMIN_ALERT.format(reason=t.ERRORS.get(error.reason, error.reason), rate=f"{rate:,}"))
