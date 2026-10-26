"""Live dollar rate: refreshed every 5 minutes in auto mode (see app.services.rates)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from arq import cron

from app.services import rates
from app.services.settings import K

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=1)


async def refresh_usd_rate(ctx: dict[str, Any]) -> int | None:
    app = ctx["app"]
    if await app.settings.get(K.USD_RATE_MODE) != "auto":
        return None
    try:
        result = await rates.refresh(app)
    except rates.RateError as exc:
        logger.warning("Dollar rate not updated: %s", exc)
        at = await app.settings.get(K.USD_RATE_AT)
        try:
            stale = not at or datetime.now(timezone.utc) - datetime.fromisoformat(at) > STALE_AFTER
        except ValueError:
            stale = True
        if stale:
            await rates.alert_failure(app, ctx["bot"], exc)
        return None
    return result.rate


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [cron(refresh_usd_rate, minute=set(range(1, 60, 5)), second=10, run_at_startup=True)]
