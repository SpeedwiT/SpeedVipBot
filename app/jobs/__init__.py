"""Background jobs run by the worker (arq). Each feature module exports FUNCTIONS and CRON_JOBS."""

from __future__ import annotations

from typing import Any


def collect() -> tuple[list[Any], list[Any]]:
    from app.jobs import backup, broadcast, expiry, license, payments, vpn

    modules = (payments, vpn, broadcast, expiry, backup, license)
    functions = [f for m in modules for f in m.FUNCTIONS]
    cron_jobs = [c for m in modules for c in m.CRON_JOBS]
    return functions, cron_jobs
