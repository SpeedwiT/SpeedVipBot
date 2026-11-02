"""Online payment gateways on the website (wallet top-up): Zarinpal, CubePay, NowPayments (crypto).

The site has no aiogram Bot, so it reuses the bot's own, battle-tested gateway code with `bot=None`
(the @username for the gateway callback deep-link comes from the cached setting). The site only *creates*
the gateway invoice and sends the visitor to pay; verification and the (idempotent) wallet credit stay in
the bot's worker, which polls pending gateway invoices on the shared database — so no money logic is
duplicated here and a payment is credited whether the visitor returns to the bot or the site.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import PaymentMethod
from app.services.payments import topup

from web.runtime import get_app


@dataclass
class StartResult:
    invoice_code: str
    mode: str                 # "redirect" (go to pay_url) | "crypto" (show the address on our page)
    pay_url: str | None = None


async def methods(session: AsyncSession) -> list[str]:
    """Online methods configured in the bot (card-to-card is handled by the existing top-up form)."""
    app = get_app()
    all_methods = await topup.available_methods(app, session)
    return [m for m in all_methods if m != PaymentMethod.CARD.value]


async def coins() -> list[str]:
    return await topup.coins(get_app())


async def start(session: AsyncSession, *, method: str, user_id: int, amount: int, coin: str = "") -> StartResult:
    """Create a gateway invoice and tell the caller how to continue. Raises the gateway's own errors."""
    app = get_app()
    if method == PaymentMethod.ZARINPAL.value:
        invoice, pay_url = await topup.start_zarinpal(app, None, session, user_id=user_id, amount=amount)
        return StartResult(invoice_code=invoice.code, mode="redirect", pay_url=pay_url)
    if method == PaymentMethod.CUBEPAY.value:
        invoice = await topup.start_cubepay(app, None, session, user_id=user_id, amount=amount)
        pay_url = (invoice.gateway_data or {}).get("pay_url")
        return StartResult(invoice_code=invoice.code, mode="redirect", pay_url=pay_url)
    if method == PaymentMethod.NOWPAYMENTS.value:
        invoice = await topup.start_nowpayments(app, session, user_id=user_id, amount=amount, coin=coin)
        return StartResult(invoice_code=invoice.code, mode="crypto")
    raise topup.GatewayUnavailable(method)
