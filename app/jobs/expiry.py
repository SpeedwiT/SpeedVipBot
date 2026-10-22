"""Expiry reminders for all services (see app.services.expiry)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.services.expiry import send_expiry_reminders


async def expiry_reminders(ctx: dict[str, Any]) -> int:
    return await send_expiry_reminders(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [cron(expiry_reminders, minute={5, 35}, second=0)]
