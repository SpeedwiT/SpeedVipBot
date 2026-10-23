"""Backup jobs: automatic backups on the admin-set interval, manual backups/restores requested in the bot.

Owner: feature H. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot. Register functions in FUNCTIONS and scheduled jobs in CRON_JOBS.
"""

from __future__ import annotations

from typing import Any

FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = []
