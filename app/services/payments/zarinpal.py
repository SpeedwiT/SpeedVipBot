"""Zarinpal payment gateway (REST API v4).

    POST {base}/pg/v4/payment/request.json  {merchant_id, amount (Rial), description, callback_url, metadata}
         -> {"data": {"code": 100, "authority": "A000…"}, "errors": []}
    GET  {base}/pg/StartPay/{authority}      (the page the user pays on)
    POST {base}/pg/v4/payment/verify.json   {merchant_id, amount, authority}
         -> {"data": {"code": 100 | 101, "ref_id": 201, "card_pan": "5022…"}, "errors": []}

On errors Zarinpal answers `{"data": [], "errors": {"code": -9, "message": "…"}}`. Amounts are Rial
(Toman * 10). `BASE_URL_OVERRIDE` (or the client's `base_url`) points the client at a fake server in tests.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

PRODUCTION_URL = "https://payment.zarinpal.com"
SANDBOX_URL = "https://sandbox.zarinpal.com"
BASE_URL_OVERRIDE: str | None = None  # tests: point every client at a local fake server

TIMEOUT = aiohttp.ClientTimeout(total=20)

CODE_OK = 100
CODE_ALREADY_VERIFIED = 101
CODE_NOT_PAID = -51  # "session is not active paid try": the user has not paid (or the payment failed)


class ZarinpalError(Exception):
    """A gateway failure. `code` is Zarinpal's error code, or None for network/format problems."""

    def __init__(self, code: int | None, message: str = "") -> None:
        super().__init__(f"zarinpal error {code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PaymentRequest:
    authority: str
    pay_url: str
    fee: int | None = None


@dataclass(frozen=True)
class Verification:
    paid: bool
    code: int
    ref_id: str | None = None
    card_pan: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def already_verified(self) -> bool:
        return self.code == CODE_ALREADY_VERIFIED


def api_base(sandbox: bool) -> str:
    if BASE_URL_OVERRIDE:
        return BASE_URL_OVERRIDE.rstrip("/")
    return SANDBOX_URL if sandbox else PRODUCTION_URL


def _error_code(payload: dict[str, Any]) -> tuple[int | None, str]:
    errors = payload.get("errors")
    if isinstance(errors, dict) and errors:
        code = errors.get("code")
        return (int(code) if isinstance(code, (int, str)) and str(code).lstrip("-").isdigit() else None), str(
            errors.get("message", "")
        )
    if isinstance(errors, list) and errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        code = first.get("code")
        return (int(code) if isinstance(code, (int, str)) and str(code).lstrip("-").isdigit() else None), str(
            first.get("message", "")
        )
    return None, ""


class ZarinpalClient:
    def __init__(
        self, http: aiohttp.ClientSession, merchant_id: str, *, sandbox: bool = False, base_url: str | None = None
    ) -> None:
        self.http = http
        self.merchant_id = merchant_id
        self.sandbox = sandbox
        self.base = (base_url or api_base(sandbox)).rstrip("/")

    def pay_url(self, authority: str) -> str:
        return f"{self.base}/pg/StartPay/{authority}"

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base}{path}"
        try:
            async with self.http.post(
                url, json=body, headers={"Accept": "application/json"}, timeout=TIMEOUT
            ) as response:
                try:
                    payload = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError) as exc:
                    raise ZarinpalError(None, f"invalid response (HTTP {response.status})") from exc
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ZarinpalError(None, f"network error: {exc!r}") from exc
        if not isinstance(payload, dict):
            raise ZarinpalError(None, "invalid response")
        return payload

    async def request(
        self, *, amount_rial: int, description: str, callback_url: str, order_id: str
    ) -> PaymentRequest:
        payload = await self._post(
            "/pg/v4/payment/request.json",
            {
                "merchant_id": self.merchant_id,
                "amount": amount_rial,
                "description": description,
                "callback_url": callback_url,
                "metadata": {"order_id": order_id},
            },
        )
        data = payload.get("data")
        if isinstance(data, dict) and data.get("code") == CODE_OK and data.get("authority"):
            authority = str(data["authority"])
            fee = data.get("fee")
            return PaymentRequest(authority, self.pay_url(authority), int(fee) if isinstance(fee, int) else None)
        code, message = _error_code(payload)
        if code is None and isinstance(data, dict) and isinstance(data.get("code"), int):
            code = int(data["code"])
        logger.warning("Zarinpal request failed: code=%s message=%s", code, message)
        raise ZarinpalError(code, message)

    async def verify(self, *, amount_rial: int, authority: str) -> Verification:
        """Verify a payment. Returns paid=False for "not paid yet" (-51); raises ZarinpalError otherwise."""
        payload = await self._post(
            "/pg/v4/payment/verify.json",
            {"merchant_id": self.merchant_id, "amount": amount_rial, "authority": authority},
        )
        data = payload.get("data")
        if isinstance(data, dict) and data.get("code") in (CODE_OK, CODE_ALREADY_VERIFIED):
            ref_id = data.get("ref_id")
            return Verification(
                paid=True,
                code=int(data["code"]),
                ref_id=str(ref_id) if ref_id is not None else None,
                card_pan=str(data["card_pan"]) if data.get("card_pan") else None,
                extra={k: data[k] for k in ("fee", "fee_type", "card_hash") if k in data},
            )
        code, message = _error_code(payload)
        if code is None and isinstance(data, dict) and isinstance(data.get("code"), int):
            code = int(data["code"])
        if code == CODE_NOT_PAID:
            return Verification(paid=False, code=code)
        raise ZarinpalError(code, message)


__all__ = [
    "CODE_ALREADY_VERIFIED",
    "CODE_NOT_PAID",
    "CODE_OK",
    "PRODUCTION_URL",
    "PaymentRequest",
    "SANDBOX_URL",
    "Verification",
    "ZarinpalClient",
    "ZarinpalError",
    "api_base",
]
