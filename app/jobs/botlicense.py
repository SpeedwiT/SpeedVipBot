"""Bot license jobs: warn the admins a few days before the license ends (once per end date) and check
the license online with the seller's server."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from aiogram import Bot
from arq import cron

from app.core.context import App
from app.keyboards.botlicense import BlCB
from app.services import botlicense as bl
from app.services.notify import safe_send
from app.texts import botlicense as t
from app.ui.buttons import Kb, green
from app.utils.jalali import jdatetime_str

WARN_DAYS = 3
SENT_KEY = "vipbot:botlicense:warned:{end}"


async def warn_license_expiry(app: App, bot: Bot) -> int:
    status = await bl.status(app, fresh=True)
    if not status.active or status.vendor or status.permanent or status.expires_at is None:
        return 0
    left = status.expires_at - bl.now()
    if left > timedelta(days=WARN_DAYS):
        return 0
    end = int(status.expires_at.timestamp())
    if not await app.redis.set(SENT_KEY.format(end=end), 1, nx=True, ex=(WARN_DAYS + 1) * 86400):
        return 0
    text = t.EXPIRY_SOON.format(days=max(0, left.days), date=jdatetime_str(status.expires_at, app.config.tz))
    markup = Kb().row(green(t.BTN_BL_RENEW, BlCB(action="code"))).markup()
    sent = 0
    for admin_id in sorted(app.config.admin_ids):
        if await safe_send(bot, admin_id, text, markup) is not None:
            sent += 1
    return sent


async def bot_license_check(ctx: dict[str, Any]) -> int:
    return await warn_license_expiry(ctx["app"], ctx["bot"])


async def bot_license_online_check(ctx: dict[str, Any]) -> bool:
    """Ask the seller's license server about revocations (the bot process asks every 2 minutes too)."""
    return await bl.online_check(ctx["app"]) is not None


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [
    cron(bot_license_check, minute={50}, second=0),
    cron(bot_license_online_check, minute=set(range(7, 60, 10)), second=0, run_at_startup=True),
]
