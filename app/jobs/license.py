"""License expiry reminders (only while the license system is on)."""

from __future__ import annotations

from typing import Any

from aiogram import Bot
from arq import cron

from app.core.context import App
from app.keyboards.license import LicCB
from app.services import license as lic
from app.services.notify import safe_send
from app.texts import license as t
from app.ui.buttons import Kb, green
from app.utils.jalali import jdate

REMIND_DAYS = 3


async def send_license_reminders(app: App, bot: Bot) -> int:
    if not await lic.enabled(app):
        return 0
    sent = 0
    async with app.session_factory() as session:
        for item in await lic.due_reminders(session, REMIND_DAYS):
            if item.user_id is None or item.expires_at is None:
                continue
            days = max(0, (item.expires_at - lic.now()).days)
            markup = Kb().row(green(t.BTN_BUY_LICENSE, LicCB(action="plans"))).markup()
            text = t.REMINDER.format(days=days, date=jdate(item.expires_at, app.config.tz))
            item.reminded = True
            if await safe_send(bot, item.user_id, text, markup) is not None:
                sent += 1
        await session.commit()
    return sent


async def license_reminders(ctx: dict[str, Any]) -> int:
    return await send_license_reminders(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [cron(license_reminders, minute={20}, second=0)]
