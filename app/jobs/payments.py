"""Payment jobs: verify pending Zarinpal/NowPayments invoices, expire stale invoices.

Owner: feature A. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot. Register functions in FUNCTIONS and scheduled jobs in CRON_JOBS.
"""

from __future__ import annotations

from typing import Any

from arq import cron

from app.services.payments.topup import check_pending_gateways, expire_stale_invoices


async def check_gateway_payments(ctx: dict[str, Any]) -> int:
    """Every minute: credit pending gateway invoices that were paid (user notified)."""
    return await check_pending_gateways(ctx["app"], ctx["bot"])


async def expire_invoices(ctx: dict[str, Any]) -> int:
    """Every 5 minutes: PENDING invoices past their deadline -> EXPIRED (gateways verified one last time)."""
    return await expire_stale_invoices(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = [check_gateway_payments, expire_invoices]
CRON_JOBS: list[Any] = [
    cron(check_gateway_payments, second=20),
    cron(expire_invoices, minute=set(range(0, 60, 5)), second=40),
]
