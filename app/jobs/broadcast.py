"""Broadcast job: copy the admin's message to every user within Telegram's rate limits.

Owner: feature F. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot. Register functions in FUNCTIONS and scheduled jobs in CRON_JOBS.
"""

from __future__ import annotations

from typing import Any

FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = []
