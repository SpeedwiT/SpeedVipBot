"""Tells the admin who started an in-bot update how it went (the bot restarts during the update)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.services import updater
from app.services.notify import safe_send
from app.texts import updater as t
from app.utils.text import esc, fit


async def update_watch(ctx: dict[str, Any]) -> bool:
    app = ctx["app"]
    result = await updater.finished_pending(app)
    if result is None:
        return False
    request, status = result
    if request.get("action") != "update":
        return True
    if status is None:
        text = t.TIMEOUT
    elif status.state == "done":
        text = t.DONE.format(build=esc(status.current or updater.current_build(app)))
    else:
        text = t.FAILED.format(message=esc(fit(status.message, 1200)))
    await safe_send(ctx["bot"], int(request.get("by") or 0), text)
    return True


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [cron(update_watch, second=40, run_at_startup=True)]
