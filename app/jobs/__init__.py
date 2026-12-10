"""Background jobs run by the worker (arq). Each feature module exports FUNCTIONS and CRON_JOBS.

Every job except backups, the bot license checks and the updater watch is skipped while the bot has no active license
(see app.services.botlicense).
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)


def licensed(job: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Run the job only while the bot license is active."""
    if getattr(job, "_licensed", False):
        return job

    @functools.wraps(job)
    async def wrapper(ctx: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from app.services import botlicense

        app = ctx.get("app")
        if app is not None and not await botlicense.operational(app):
            logger.info("Skipping %s: the bot license is not active", job.__name__)
            return None
        return await job(ctx, *args, **kwargs)

    wrapper._licensed = True  # type: ignore[attr-defined]
    return wrapper


def collect() -> tuple[list[Any], list[Any]]:
    from app.jobs import backup, botlicense, broadcast, diagnostics, expiry, force_join, payments, rates, updater, vpn

    gated = (payments, vpn, broadcast, expiry, rates, force_join)
    always = (backup, botlicense, updater, diagnostics)
    functions = [licensed(f) for m in gated for f in m.FUNCTIONS] + [f for m in always for f in m.FUNCTIONS]
    cron_jobs = [c for m in always for c in m.CRON_JOBS]
    for module in gated:
        for job in module.CRON_JOBS:
            job.coroutine = licensed(job.coroutine)
            cron_jobs.append(job)
    return functions, cron_jobs
