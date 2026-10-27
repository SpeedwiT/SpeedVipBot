"""CubePay (cubevps.ir): automatic confirmation of card-to-card payments.

Docs: https://github.com/cubepy/cubepay-doc (docs/API-REFERENCE.md). The merchant registers in the
@cubepy_bot Telegram bot, adds the bank card(s) and forwards the bank SMS to CubePay (Android app or iOS
shortcut); CubePay matches each deposit to its invoice by the exact amount.

    POST {base}/smspay/api/create-payment.php   Authorization: Bearer <token>
         {amount (Rial, >= 1000), order_id, callback_url (public https), type: "card",
          redirect_after_payment, customer_user_id, customer_username, description}
      -> {"success": true, "authority", "payment_link", "pay_amount" (Rial), "pay_amount_toman",
          "card": {"number", "holder", "sheba"}, "expires_at", "expires_in_minutes", "show_card_in_bot"}
    POST {base}/smspay/api/verify-payment.php   {authority}
      -> 200 {"success": true, "status": "verified", "order_id", "amount"}  (only the FIRST time)
         409 already verified · 402 not paid yet · 410 expired/failed · 404 unknown authority

`pay_amount_toman` is the exact amount to transfer: CubePay adds a few Toman so the bank SMS can be matched.
Invoices live 30 minutes. The callback is only a notification; payment is final when verify says so.
`BASE_URL_OVERRIDE` points the client at a fake server in tests.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

BASE_URL = "https://cubevps.ir"
BASE_URL_OVERRIDE: str | None = None  # tests: point every client at a local fake server
TIMEOUT = aiohttp.ClientTimeout(total=20)
INVOICE_MINUTES = 30


class CubePayError(Exception):
    """A refused or failed request. `status` is the HTTP status (None for network / format problems)."""

    def __init__(self, status: int | None, message: str = "") -> None:
        super().__init__(f"cubepay error {status}: {message}")
        self.status = status
        self.message = message


@dataclass(frozen=True)
class CubePayment:
    authority: str
    payment_link: str
    pay_amount_toman: int  # exact amount to transfer (with CubePay's matching offset)
    card_number: str
    card_holder: str
    expires_at: datetime
    show_card_in_bot: bool


@dataclass(frozen=True)
class CubeVerify:
    outcome: str  # paid | already | waiting | failed | unknown
    order_id: str = ""
    amount_rial: int = 0
    message: str = ""

    @property
    def paid(self) -> bool:
        return self.outcome in ("paid", "already")


def base_url() -> str:
    return (BASE_URL_OVERRIDE or BASE_URL).rstrip("/")


def _int(value: Any) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return 0


def _expiry(data: dict[str, Any]) -> datetime:
    raw = str(data.get("expires_at") or "")
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        minutes = _int(data.get("expires_in_minutes")) or INVOICE_MINUTES
        return datetime.now(timezone.utc) + timedelta(minutes=minutes)


class CubePayClient:
    def __init__(self, http: aiohttp.ClientSession, token: str) -> None:
        self.http = http
        self.token = token.strip()

    async def _post(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        try:
            async with self.http.post(f"{base_url()}{path}", json=body, headers=headers, timeout=TIMEOUT) as response:
                status = response.status
                try:
                    payload = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    payload = None
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise CubePayError(None, repr(exc)) from exc
        if not isinstance(payload, dict):
            payload = {}
        return status, payload

    async def create_payment(
        self,
        *,
        amount_rial: int,
        order_id: str,
        callback_url: str,
        customer_user_id: int | None = None,
        customer_username: str | None = None,
        description: str = "",
    ) -> CubePayment:
        body: dict[str, Any] = {
            "amount": int(amount_rial),
            "order_id": order_id,
            "callback_url": callback_url,
            "type": "card",
            # the customer stays in Telegram: no browser redirect to the callback URL
            "redirect_after_payment": False,
            "description": description,
        }
        if customer_user_id:
            body["customer_user_id"] = str(customer_user_id)
        if customer_username:
            body["customer_username"] = customer_username.lstrip("@")[:64]
        status, data = await self._post("/smspay/api/create-payment.php", body)
        if status >= 400 or not data.get("success") or not data.get("authority"):
            message = str(data.get("message") or "")
            logger.warning("CubePay create-payment failed: HTTP %s %s", status, message)
            raise CubePayError(status if status >= 400 else None, message)
        card = data.get("card") if isinstance(data.get("card"), dict) else {}
        return CubePayment(
            authority=str(data["authority"]),
            payment_link=str(data.get("payment_link") or ""),
            pay_amount_toman=_int(data.get("pay_amount_toman")) or _int(data.get("pay_amount")) // 10,
            card_number=str(card.get("number") or "").strip(),
            card_holder=str(card.get("holder") or "").strip(),
            expires_at=_expiry(data),
            show_card_in_bot=bool(data.get("show_card_in_bot", True)),
        )

    async def verify(self, authority: str) -> CubeVerify:
        status, data = await self._post("/smspay/api/verify-payment.php", {"authority": authority})
        message = str(data.get("message") or "")
        order_id, amount = str(data.get("order_id") or ""), _int(data.get("amount"))
        if status == 200 and data.get("success"):
            return CubeVerify("paid", order_id, amount, message)
        if status == 409:  # verified before (e.g. by an earlier check): still paid, credited once on our side
            return CubeVerify("already", order_id, amount, message)
        if status == 402:
            return CubeVerify("waiting", order_id, amount, message)
        if status == 410:
            return CubeVerify("failed", order_id, amount, message)
        if status == 404:
            return CubeVerify("unknown", order_id, amount, message)
        # some deployments answer 200 with success=false and the state in "status"
        state = str(data.get("status") or "").lower()
        if state in ("verified", "paid"):
            return CubeVerify("already", order_id, amount, message)
        if state == "pending":
            return CubeVerify("waiting", order_id, amount, message)
        if state in ("expired", "failed", "cancelled", "canceled"):
            return CubeVerify("failed", order_id, amount, message)
        raise CubePayError(status, message or f"HTTP {status}")


__all__ = ["BASE_URL", "CubePayClient", "CubePayError", "CubePayment", "CubeVerify", "INVOICE_MINUTES"]
