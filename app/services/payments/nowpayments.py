"""NowPayments crypto gateway (https://documenter.getpostman.com/view/7907941/S1a32n38).

    POST {base}/payment          header x-api-key
         {price_amount, price_currency: "usd", pay_currency, order_id, order_description}
         -> {payment_id, payment_status, pay_address, pay_amount, pay_currency, payin_extra_id, network, …}
    GET  {base}/payment/{id}     -> {payment_id, payment_status, actually_paid, …}
    GET  {base}/min-amount?currency_from=usd&currency_to={coin}&fiat_equivalent=usd
         -> {min_amount, fiat_equivalent}: the smallest payment NowPayments accepts for a coin (in USD)
    GET  {base}/merchant/coins   -> 200 with a valid API key (used to check the key when the admin saves it)

Errors look like `{"status": false, "statusCode": 400, "code": "AMOUNT_MINIMAL_ERROR", "message": "…"}`.
`BASE_URL_OVERRIDE` (or the client's `base_url`) points the client at a fake server in tests.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

API_URL = "https://api.nowpayments.io/v1"
BASE_URL_OVERRIDE: str | None = None  # tests: point every client at a local fake server

TIMEOUT = aiohttp.ClientTimeout(total=20)

# payment_status values
PAID_STATUSES = frozenset({"finished", "confirmed", "sending"})  # funds confirmed on the blockchain
PROGRESS_STATUSES = frozenset({"confirming"})  # transaction seen, waiting for confirmations
WAITING_STATUSES = frozenset({"waiting"})
PARTIAL_STATUSES = frozenset({"partially_paid"})
FAILED_STATUSES = frozenset({"failed", "expired", "refunded"})


class NowPaymentsError(Exception):
    """`code` is NowPayments' error code (e.g. AMOUNT_MINIMAL_ERROR, INVALID_API_KEY) or "network"."""

    def __init__(self, code: str | None, message: str = "", status: int | None = None) -> None:
        super().__init__(f"nowpayments error {code} ({status}): {message}")
        self.code = code
        self.message = message
        self.status = status
        self.min_usd: Decimal | None = None  # set for AMOUNT_MINIMAL_ERROR when the minimum is known


@dataclass(frozen=True)
class CryptoPayment:
    payment_id: str
    status: str
    pay_address: str = ""
    pay_amount: str = ""
    pay_currency: str = ""
    price_amount: str = ""
    network: str | None = None
    extra_id: str | None = None  # memo / destination tag, when the coin needs one
    actually_paid: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_paid(self) -> bool:
        return self.status in PAID_STATUSES


def plain_number(value: Any) -> str:
    """0.1707 / 1e-05 / "12.5" -> a plain decimal string without exponent ("" for None)."""
    if value is None or value == "":
        return ""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    text = format(number.normalize(), "f")
    return text


def usd_from_toman(toman: int, usd_rate: int) -> Decimal:
    """Toman -> USD with the admin's rate, rounded UP to whole cents (never undercharge)."""
    if usd_rate <= 0:
        raise ValueError("usd_rate must be positive")
    return (Decimal(toman) / Decimal(usd_rate)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def api_base() -> str:
    return (BASE_URL_OVERRIDE or API_URL).rstrip("/")


def _parse_payment(data: dict[str, Any]) -> CryptoPayment:
    return CryptoPayment(
        payment_id=str(data.get("payment_id", "")),
        status=str(data.get("payment_status", "") or "").lower(),
        pay_address=str(data.get("pay_address") or ""),
        pay_amount=plain_number(data.get("pay_amount")),
        pay_currency=str(data.get("pay_currency") or "").lower(),
        price_amount=plain_number(data.get("price_amount")),
        network=str(data["network"]) if data.get("network") else None,
        extra_id=str(data["payin_extra_id"]) if data.get("payin_extra_id") else None,
        actually_paid=plain_number(data.get("actually_paid")) or None,
        raw=data,
    )


class NowPaymentsClient:
    def __init__(self, http: aiohttp.ClientSession, api_key: str, *, base_url: str | None = None) -> None:
        self.http = http
        self.api_key = api_key
        self.base = (base_url or api_base()).rstrip("/")

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None = None, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        url = f"{self.base}{path}"
        headers = {"x-api-key": self.api_key, "Accept": "application/json"}
        try:
            async with self.http.request(
                method, url, json=body, params=params, headers=headers, timeout=TIMEOUT
            ) as response:
                try:
                    payload = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError) as exc:
                    raise NowPaymentsError("invalid_response", "", response.status) from exc
                status = response.status
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise NowPaymentsError("network", repr(exc)) from exc
        if not isinstance(payload, dict):
            raise NowPaymentsError("invalid_response", "", status)
        if status >= 400 or payload.get("status") is False:
            code = str(payload.get("code") or f"HTTP_{status}")
            message = str(payload.get("message") or "")
            logger.warning("NowPayments %s %s failed: %s %s", method, path, code, message)
            raise NowPaymentsError(code, message, status)
        return payload

    async def create_payment(
        self, *, price_usd: Decimal, pay_currency: str, order_id: str, description: str
    ) -> CryptoPayment:
        payload = await self._call(
            "POST",
            "/payment",
            {
                "price_amount": float(price_usd),
                "price_currency": "usd",
                "pay_currency": pay_currency,
                "order_id": order_id,
                "order_description": description,
            },
        )
        payment = _parse_payment(payload)
        if not payment.payment_id or not payment.pay_address:
            raise NowPaymentsError("invalid_response", "payment without id/address")
        return payment

    async def min_amount_usd(self, pay_currency: str) -> Decimal | None:
        """Smallest price (USD) NowPayments accepts when paying with this coin; None when it cannot be read.

        `/min-amount` takes the coin the customer pays with as `currency_from` (the payout currency of the
        account is used when `currency_to` is left out); asking `usd -> coin` returned the much higher
        minimum of a fiat-to-coin exchange. `min_amount` is in coin units, so only `fiat_equivalent` (USD)
        is used."""
        payload = None
        for params in (
            {"currency_from": pay_currency, "fiat_equivalent": "usd"},
            {"currency_from": pay_currency, "currency_to": pay_currency, "fiat_equivalent": "usd"},
        ):
            try:
                payload = await self._call("GET", "/min-amount", params=params)
                break
            except NowPaymentsError as exc:
                logger.info("NowPayments minimum for %s unavailable (%s): %s", pay_currency, params, exc)
        if payload is None:
            return None
        try:
            value = Decimal(str(payload.get("fiat_equivalent")))
        except (InvalidOperation, TypeError):
            return None
        return value if value > 0 else None

    async def estimate(self, price_usd: Decimal, pay_currency: str) -> str | None:
        """How much of the coin `price_usd` is right now (NowPayments /estimate); None when unavailable."""
        try:
            payload = await self._call(
                "GET",
                "/estimate",
                params={"amount": str(price_usd), "currency_from": "usd", "currency_to": pay_currency},
            )
        except NowPaymentsError as exc:
            logger.info("NowPayments estimate for %s unavailable: %s", pay_currency, exc)
            return None
        value = plain_number(payload.get("estimated_amount"))
        return value or None

    async def check_api_key(self) -> None:
        """Raise NowPaymentsError (e.g. INVALID_API_KEY / HTTP_401 / network) unless the key works."""
        await self._call("GET", "/merchant/coins")

    async def get_payment(self, payment_id: str) -> CryptoPayment:
        payload = await self._call("GET", f"/payment/{payment_id}")
        return _parse_payment(payload)


__all__ = [
    "API_URL",
    "CryptoPayment",
    "FAILED_STATUSES",
    "NowPaymentsClient",
    "NowPaymentsError",
    "PAID_STATUSES",
    "PARTIAL_STATUSES",
    "PROGRESS_STATUSES",
    "WAITING_STATUSES",
    "api_base",
    "plain_number",
    "usd_from_toman",
]
