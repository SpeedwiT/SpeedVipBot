"""Shared helpers for the wallet/payments tests (fake Zarinpal/NowPayments servers, factories)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Invoice, PaymentCard, User
from app.services import wallet
from app.services.payments import cubepay, nowpayments, zarinpal
from app.services.settings import K

def luhn_valid(prefix: str) -> str:
    """Complete a 15-digit prefix into a Luhn-valid 16-digit number."""
    for last in "0123456789":
        number = prefix + last
        total = 0
        for i, ch in enumerate(reversed(number)):
            d = int(ch)
            if i % 2 == 1:
                d *= 2
                if d > 9:
                    d -= 9
            total += d
        if total % 10 == 0:
            return number
    raise AssertionError


async def make_card(session: AsyncSession, number: str | None = None, **fields: Any) -> PaymentCard:
    card = PaymentCard(
        card_number=number or luhn_valid("603799759999999"),
        holder_name=fields.pop("holder_name", "مهدی نباتی"),
        bank_name=fields.pop("bank_name", "بانک ملی"),
        **fields,
    )
    session.add(card)
    await session.commit()
    return card


async def make_invoice(
    session: AsyncSession,
    user_id: int,
    *,
    amount: int = 100_000,
    kind: InvoiceKind = InvoiceKind.TOPUP,
    method: PaymentMethod = PaymentMethod.CARD,
    status: InvoiceStatus = InvoiceStatus.PENDING,
    **fields: Any,
) -> Invoice:
    if await session.get(User, user_id) is None:
        session.add(User(id=user_id, full_name=f"User {user_id}"))
        await session.flush()
    fields.setdefault("gateway_data", {})
    if status == InvoiceStatus.PENDING:
        fields.setdefault("expires_at", datetime.now(timezone.utc) + timedelta(hours=1))
    invoice = await wallet.create_invoice(
        session, user_id=user_id, kind=kind, method=method, amount=amount, status=status, **fields
    )
    await session.commit()
    return invoice


async def reload(session: AsyncSession, model: Any, ident: Any) -> Any:
    return await session.get(model, ident, populate_existing=True)


async def balance(session: AsyncSession, user_id: int) -> int:
    user = await session.get(User, user_id, populate_existing=True)
    return user.balance if user else 0


async def invoices(session: AsyncSession) -> list[Invoice]:
    query = select(Invoice).order_by(Invoice.id).execution_options(populate_existing=True)
    return list((await session.execute(query)).scalars().all())


# ---------------------------------------------------------------- fake gateways


class FakeZarinpal:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.verifies: list[dict[str, Any]] = []
        self.request_error: int | None = None
        self.verify_code: int = -51  # not paid yet
        self.authority = "A0000000000000000000000000000wwOGYpd"

    def app(self) -> web.Application:
        application = web.Application()
        application.router.add_post("/pg/v4/payment/request.json", self._request)
        application.router.add_post("/pg/v4/payment/verify.json", self._verify)
        return application

    async def _request(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.requests.append(body)
        if self.request_error is not None:
            return web.json_response({"data": [], "errors": {"code": self.request_error, "message": "err", "validations": []}}, status=400)
        return web.json_response({"data": {"code": 100, "message": "Success", "authority": self.authority, "fee": 0}, "errors": []})

    async def _verify(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.verifies.append(body)
        if self.verify_code in (100, 101):
            return web.json_response(
                {"data": {"code": self.verify_code, "message": "Verified", "ref_id": 201, "card_pan": "502229******5995"}, "errors": []}
            )
        return web.json_response({"data": [], "errors": {"code": self.verify_code, "message": "err"}}, status=400)


class FakeCubePay:
    """cubevps.ir card API as documented: create-payment.php / verify-payment.php with Bearer auth."""

    TOKEN = "cube-token-0123456789abcdef"

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.verifies: list[str] = []
        self.create_error: tuple[int, str] | None = None
        self.state = "pending"  # pending | paid | verified | expired
        self.offset = 72  # Toman CubePay adds so the bank SMS can be matched
        self.order_override: str | None = None
        self.card = {"number": "6219861900412221", "holder": "علی رضایی", "sheba": None}
        self.authority = "bdc9e0497c121d6187750d53798dae81"

    def app(self) -> web.Application:
        application = web.Application()
        application.router.add_post("/smspay/api/create-payment.php", self._create)
        application.router.add_post("/smspay/api/verify-payment.php", self._verify)
        return application

    def _authorized(self, request: web.Request) -> bool:
        return request.headers.get("Authorization") == f"Bearer {self.TOKEN}"

    async def _create(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"success": False, "message": "Token invalid"}, status=401)
        body = await request.json()
        self.created.append(body)
        if self.create_error is not None:
            status, message = self.create_error
            return web.json_response({"success": False, "message": message}, status=status)
        toman = body["amount"] // 10 + self.offset
        return web.json_response({
            "success": True, "authority": self.authority,
            "payment_link": f"https://cubevps.ir/smspay/pay.php?authority={self.authority}",
            "pay_amount": toman * 10, "pay_amount_toman": toman, "card": self.card,
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
            "expires_in_minutes": 30, "show_card_in_bot": True,
        })

    async def _verify(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"success": False, "message": "Token invalid"}, status=401)
        authority = (await request.json()).get("authority")
        self.verifies.append(authority)
        if authority != self.authority:
            return web.json_response({"success": False, "message": "not found"}, status=404)
        order = self.order_override or (self.created[-1]["order_id"] if self.created else "")
        amount = self.created[-1]["amount"] if self.created else 0
        if self.state == "paid":
            self.state = "verified"  # only the first verify succeeds
            return web.json_response({"success": True, "message": "Payment verified.", "order_id": order,
                                      "amount": amount, "status": "verified"})
        if self.state == "verified":
            return web.json_response({"success": False, "message": "already verified", "order_id": order,
                                      "status": "verified"}, status=409)
        if self.state == "expired":
            return web.json_response({"success": False, "status": "expired"}, status=410)
        return web.json_response({"success": False, "status": "pending"}, status=402)


class FakeNowPayments:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.headers: list[str | None] = []
        self.status = "waiting"
        self.create_error: tuple[int, str] | None = None
        self.actually_paid = 0.0
        self.min_usd: float | None = 0.1  # GET /min-amount; None -> 500 (unavailable)
        self.min_by_coin: dict[str, float] = {}  # per-coin minimum (USD) overriding min_usd
        self.min_queries: list[dict[str, str]] = []
        self.valid_keys = {"NP-KEY-0123456789ABCDEF"}

    def app(self) -> web.Application:
        application = web.Application()
        application.router.add_post("/payment", self._create)
        application.router.add_get("/payment/{pid}", self._get)
        application.router.add_get("/min-amount", self._min_amount)
        application.router.add_get("/merchant/coins", self._coins)
        return application

    async def _min_amount(self, request: web.Request) -> web.Response:
        self.min_queries.append(dict(request.query))
        minimum = self.min_by_coin.get(request.query.get("currency_from", ""), self.min_usd)
        if minimum is None:
            return web.json_response({"status": False, "code": "INTERNAL_ERROR"}, status=500)
        # min_amount is in coin units (here: 1 coin = 2 USD); fiat_equivalent is the USD value
        return web.json_response({"currency_from": request.query.get("currency_from"),
                                  "currency_to": request.query.get("currency_to"),
                                  "min_amount": minimum / 2, "fiat_equivalent": minimum})

    async def _coins(self, request: web.Request) -> web.Response:
        if request.headers.get("x-api-key") not in self.valid_keys:
            return web.json_response({"status": False, "statusCode": 403, "code": "INVALID_API_KEY",
                                      "message": "Invalid api key"}, status=403)
        return web.json_response({"selectedCurrencies": ["usdttrc20", "trx", "ton"]})

    async def _create(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.headers.append(request.headers.get("x-api-key"))
        self.created.append(body)
        if self.create_error:
            status, code = self.create_error
            return web.json_response({"status": False, "statusCode": status, "code": code, "message": "x"}, status=status)
        return web.json_response(
            {
                "payment_id": "5745459419",
                "payment_status": "waiting",
                "pay_address": "TXYZaddress1234567890",
                "price_amount": body["price_amount"],
                "price_currency": "usd",
                "pay_amount": 1.512345,
                "pay_currency": body["pay_currency"],
                "order_id": body["order_id"],
                "network": "trx",
                "payin_extra_id": None,
            },
            status=201,
        )

    async def _get(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "payment_id": request.match_info["pid"],
                "payment_status": self.status,
                "pay_address": "TXYZaddress1234567890",
                "pay_amount": 1.512345,
                "actually_paid": self.actually_paid,
                "pay_currency": "usdttrc20",
            }
        )


@pytest.fixture
async def fake_zarinpal(monkeypatch, app):
    fake = FakeZarinpal()
    server = TestServer(fake.app())
    await server.start_server()
    monkeypatch.setattr(zarinpal, "BASE_URL_OVERRIDE", str(server.make_url("")).rstrip("/"))
    await app.settings.set(K.ZARINPAL_ENABLED, True)
    await app.settings.set(K.ZARINPAL_MERCHANT, "11111111-2222-3333-4444-555555555555")
    await app.settings.set(K.CARD_ENABLED, False)
    yield fake
    await server.close()


@pytest.fixture
async def fake_nowpayments(monkeypatch, app):
    fake = FakeNowPayments()
    server = TestServer(fake.app())
    await server.start_server()
    monkeypatch.setattr(nowpayments, "BASE_URL_OVERRIDE", str(server.make_url("")).rstrip("/"))
    await app.settings.set(K.NOWPAYMENTS_ENABLED, True)
    await app.settings.set(K.NOWPAYMENTS_API_KEY, "NP-KEY-0123456789ABCDEF")
    await app.settings.set(K.CARD_ENABLED, False)
    yield fake
    await server.close()


@pytest.fixture
async def fake_cubepay(monkeypatch, app):
    fake = FakeCubePay()
    server = TestServer(fake.app())
    await server.start_server()
    monkeypatch.setattr(cubepay, "BASE_URL_OVERRIDE", str(server.make_url("")).rstrip("/"))
    await app.settings.set(K.CUBEPAY_ENABLED, True)
    await app.settings.set(K.CUBEPAY_TOKEN, FakeCubePay.TOKEN)
    await app.settings.set(K.CARD_ENABLED, False)
    yield fake
    await server.close()
