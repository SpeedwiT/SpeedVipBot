"""Telegram Wallet / TON direct payment service.

Calculates live TON equivalent from Toman using USD/Toman + TON/USD rates, builds one-tap
`ton://transfer/...` and Tonkeeper deep links to the admin's TON wallet address, and verifies
incoming on-chain TON transfers via TonCenter / TonAPI.
"""

from __future__ import annotations

import contextlib
import json
import re
from typing import Any
from urllib.parse import quote

from app.core.context import App
from app.services.settings import K

_TON_FRIENDLY_RE = re.compile(r"^[EUk0][Qq][A-Za-z0-9_-]{46}$")
_TON_RAW_RE = re.compile(r"^-?\d+:[0-9a-fA-F]{64}$")
TON_PRICE_CACHE_KEY = "vipbot:ton_usd_price"
TON_PRICE_TTL = 180


def normalize_ton_address(addr: str | None) -> str:
    s = (addr or "").strip()
    if s.startswith("ton://transfer/"):
        s = s[len("ton://transfer/") :].split("?", 1)[0].strip()
    if not _TON_RAW_RE.match(s) and ("+" in s or "/" in s):
        s = s.replace("+", "-").replace("/", "_")
    return s


def is_valid_ton_address(addr: str | None) -> bool:
    s = normalize_ton_address(addr)
    return bool(_TON_FRIENDLY_RE.match(s) or _TON_RAW_RE.match(s))


async def fetch_ton_usd_price(app: App) -> float:
    """Live TON/USD price with 3-minute Redis cache and multi-source fallback."""
    with contextlib.suppress(Exception):
        cached = await app.redis.get(TON_PRICE_CACHE_KEY)
        if cached:
            val = float(cached.decode("utf-8") if isinstance(cached, bytes) else cached)
            if val > 0:
                return val

    price = 0.0
    # 1. TonAPI rates
    with contextlib.suppress(Exception):
        async with app.http.get("https://tonapi.io/v2/rates?tokens=ton&currencies=usd", timeout=6) as resp:
            if resp.status == 200:
                data = await resp.json()
                p = float((((data or {}).get("rates") or {}).get("TON") or {}).get("prices", {}).get("USD") or 0)
                if p > 0:
                    price = p
    # 2. Binance ticker
    if price <= 0:
        with contextlib.suppress(Exception):
            async with app.http.get("https://api.binance.com/api/v3/ticker/price?symbol=TONUSDT", timeout=6) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    p = float((data or {}).get("price") or 0)
                    if p > 0:
                        price = p
    # 3. CoinGecko
    if price <= 0:
        with contextlib.suppress(Exception):
            async with app.http.get(
                "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=usd", timeout=6
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    p = float(((data or {}).get("the-open-network") or {}).get("usd") or 0)
                    if p > 0:
                        price = p

    if price <= 0:
        raise ValueError("خطا در دریافت نرخ لحظه‌ای TON")

    with contextlib.suppress(Exception):
        await app.redis.set(TON_PRICE_CACHE_KEY, str(price), ex=TON_PRICE_TTL)
    return price


async def calculate_ton_amount(app: App, toman: int) -> tuple[float, int, float, int]:
    """Return (ton_amount, nanoton, ton_usd_price, usd_toman_rate)."""
    usd_rate = int(await app.settings.get(K.USD_RATE) or 0)
    if usd_rate <= 0:
        with contextlib.suppress(Exception):
            from app.services import rates
            await rates.refresh_usd_rate(app)
            usd_rate = int(await app.settings.get(K.USD_RATE) or 0)
    if usd_rate <= 0:
        raise ValueError("نرخ دلار تنظیم نشده است")
    ton_usd = await fetch_ton_usd_price(app)
    ton = round(max(0.001, float(toman) / (float(usd_rate) * ton_usd)), 4)
    nanoton = int(round(ton * 1_000_000_000))
    return ton, nanoton, ton_usd, int(usd_rate)


def build_transfer_urls(address: str, nanoton: int, comment: str) -> tuple[str, str]:
    """Return (ton_deep_link, tonkeeper_https_link)."""
    q_comment = quote(comment, safe="")
    ton_url = f"ton://transfer/{address}?amount={nanoton}&text={q_comment}"
    tk_url = f"https://app.tonkeeper.com/transfer/{address}?amount={nanoton}&text={q_comment}"
    return ton_url, tk_url


async def verify_ton_payment(
    app: App,
    *,
    address: str,
    expected_nanoton: int,
    comment: str,
) -> tuple[bool, str]:
    """Check recent incoming TON transfers to `address` matching `comment` and `expected_nanoton`."""
    min_nano = int(expected_nanoton * 0.98)
    api_key = str(await app.settings.get(K.TG_WALLET_API_KEY) or "").strip()

    # 1. TonCenter v2 getTransactions
    with contextlib.suppress(Exception):
        headers = {"X-API-Key": api_key} if api_key else {}
        url = f"https://toncenter.com/api/v2/getTransactions?address={quote(address, safe='')}&limit=25"
        async with app.http.get(url, headers=headers, timeout=8) as resp:
            if resp.status == 200:
                data = await resp.json()
                for tx in (data or {}).get("result") or []:
                    in_msg = tx.get("in_msg") or {}
                    msg_text = str(in_msg.get("message") or "").strip()
                    val = int(in_msg.get("value") or 0)
                    if msg_text == comment and val >= min_nano:
                        tx_hash = str(((tx.get("transaction_id") or {}).get("hash")) or "")
                        return True, tx_hash

    # 2. TonAPI v2 events fallback
    with contextlib.suppress(Exception):
        url = f"https://tonapi.io/v2/accounts/{quote(address, safe='')}/events?limit=25"
        async with app.http.get(url, timeout=8) as resp:
            if resp.status == 200:
                data = await resp.json()
                for ev in (data or {}).get("events") or []:
                    for act in ev.get("actions") or []:
                        if act.get("type") != "TonTransfer":
                            continue
                        tr = act.get("TonTransfer") or {}
                        tr_comment = str(tr.get("comment") or "").strip()
                        amount = int(tr.get("amount") or 0)
                        if tr_comment == comment and amount >= min_nano:
                            return True, str(ev.get("event_id") or "")

    return False, ""
