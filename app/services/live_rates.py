"""Live currency, gold, and coin rates service (TGJU concurrent fetcher + cache)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
import time
from typing import Any

import aiohttp

from app.core.context import App
from app.services.settings import K

_TGJU_URL = "https://api.tgju.org/v1/market/indicator/summary-table-data/{slug}?length=1&_t={ts}"
_TAG_RE = re.compile(r"<[^>]+>")

CACHE_TTL = 5.0
_cache_at: float = 0.0
_cache_data: dict[str, "RateItem"] = {}


@dataclass(frozen=True)
class RateSpec:
    key: str
    title: str
    slug: str
    unit: str  # "تومان" | "دلار"
    rial_to_toman: bool = True
    category: str = "currency"  # "currency" | "gold" | "coin"


@dataclass
class RateItem:
    key: str
    title: str
    price_text: str
    trend: str  # "up" | "down" | "flat"
    pct_text: str
    price_num: float = 0.0


RATES_CATALOG: tuple[RateSpec, ...] = (
    RateSpec("usd", "🇺🇸 دلار آمریکا", "price_dollar_rl", "تومان", True, "currency"),
    RateSpec("eur", "🇪🇺 یورو", "price_eur", "تومان", True, "currency"),
    RateSpec("gbp", "🇬🇧 پوند انگلیس", "price_gbp", "تومان", True, "currency"),
    RateSpec("aed", "🇦🇪 درهم امارات", "price_aed", "تومان", True, "currency"),
    RateSpec("try", "🇹🇷 لیر ترکیه", "price_try", "تومان", True, "currency"),
    RateSpec("cad", "🇨🇦 دلار کانادا", "price_cad", "تومان", True, "currency"),
    RateSpec("usdt", "💵 تتر (USDT)", "crypto-tether-irr", "تومان", True, "currency"),
    RateSpec("gold18", "🟡 طلای ۱۸ عیار", "geram18", "تومان", True, "gold"),
    RateSpec("gold24", "✨ طلای ۲۴ عیار", "geram24", "تومان", True, "gold"),
    RateSpec("ons", "🌍 انس جهانی طلا", "ons", "دلار", False, "gold"),
    RateSpec("coin_emami", "🪙 سکه امامی", "sekee", "تومان", True, "coin"),
    RateSpec("coin_bahar", "🪙 سکه بهار آزادی", "sekeb", "تومان", True, "coin"),
    RateSpec("coin_half", "🪙 نیم سکه", "nim", "تومان", True, "coin"),
    RateSpec("coin_quarter", "🪙 ربع سکه", "rob", "تومان", True, "coin"),
    RateSpec("coin_gerami", "🪙 سکه گرمی", "gerami", "تومان", True, "coin"),
)

CATALOG_BY_KEY: dict[str, RateSpec] = {item.key: item for item in RATES_CATALOG}
DEFAULT_RATE_KEYS: list[str] = [
    "usd",
    "eur",
    "gbp",
    "aed",
    "try",
    "usdt",
    "gold18",
    "coin_emami",
    "coin_half",
    "coin_quarter",
]


def _parse_num(raw: str) -> float:
    cleaned = str(raw or "").replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _format_price(val: float, spec: RateSpec) -> str:
    if val <= 0:
        return "نامشخص"
    if spec.rial_to_toman:
        toman = int(round(val / 10.0))
        return f"{toman:,} {spec.unit}"
    return f"{val:,.2f} $"


async def _fetch_one(session: aiohttp.ClientSession, spec: RateSpec, prev_num: float = 0.0) -> RateItem | None:
    url = _TGJU_URL.format(slug=spec.slug, ts=int(time.time()))
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=4.5)) as resp:
            if resp.status != 200:
                return None
            payload: dict[str, Any] = await resp.json(content_type=None)
    except Exception:
        return None
    rows = payload.get("data") or []
    if not rows or not isinstance(rows[0], list) or len(rows[0]) < 6:
        return None
    row = rows[0]
    price_num = _parse_num(str(row[3]))
    pct_html = str(row[5] or "")
    pct_clean = _TAG_RE.sub("", pct_html).strip()
    if not pct_clean or pct_clean == "-":
        pct_clean = "0%"

    trend = "flat"
    low_html = pct_html.lower() + str(row[4] or "").lower()
    if 'class="high"' in low_html or (prev_num > 0 and price_num > prev_num):
        trend = "up"
    elif 'class="low"' in low_html or (prev_num > 0 and price_num < prev_num):
        trend = "down"

    return RateItem(
        key=spec.key,
        title=spec.title,
        price_text=_format_price(price_num, spec),
        trend=trend,
        pct_text=pct_clean,
        price_num=price_num,
    )


async def get_selected_keys(app: App) -> list[str]:
    raw = await app.settings.get(K.LIVE_RATES_ITEMS)
    if isinstance(raw, list) and raw:
        valid = [str(k) for k in raw if str(k) in CATALOG_BY_KEY]
        if valid:
            return valid
    return list(DEFAULT_RATE_KEYS)


async def fetch_live_rates(app: App, *, keys: list[str] | None = None, force: bool = False) -> list[RateItem]:
    global _cache_at, _cache_data
    target_keys = keys if keys is not None else await get_selected_keys(app)
    now = time.monotonic()

    if not force and _cache_data and (now - _cache_at) < CACHE_TTL:
        cached = [_cache_data[k] for k in target_keys if k in _cache_data]
        if len(cached) == len(target_keys):
            return cached

    specs = [CATALOG_BY_KEY[k] for k in target_keys if k in CATALOG_BY_KEY]
    if not specs:
        return []

    headers = {"User-Agent": "Mozilla/5.0 (compatible; SpeediTBot/1.0)"}
    async with aiohttp.ClientSession(headers=headers) as http:
        results = await asyncio.gather(
            *[
                _fetch_one(http, spec, _cache_data[spec.key].price_num if spec.key in _cache_data else 0.0)
                for spec in specs
            ],
            return_exceptions=True,
        )

    out: list[RateItem] = []
    for spec, res in zip(specs, results, strict=False):
        if isinstance(res, RateItem):
            _cache_data[spec.key] = res
            out.append(res)
        elif spec.key in _cache_data:
            out.append(_cache_data[spec.key])
    _cache_at = time.monotonic()
    return out


def trend_badge(item: RateItem) -> str:
    if item.trend == "up":
        return f"🟢 📈 +{item.pct_text.lstrip('+-')}"
    if item.trend == "down":
        return f"🔴 📉 -{item.pct_text.lstrip('+-')}"
    return f"⚪️ ➖ {item.pct_text}"
