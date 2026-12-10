"""Periodic force-join membership audit job (arq, every 1 minute)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.services.force_join import run_force_join_audit


async def check_force_join(ctx: dict[str, Any]) -> dict[str, int]:
    return await run_force_join_audit(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = [check_force_join]
CRON_JOBS: list[Any] = [cron(check_force_join, second=0)]
