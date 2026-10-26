"""Expiry reminders for every kind of service (VPN, VPS, domain, reseller).

The worker runs `send_expiry_reminders()` every 30 minutes:
  * N days before expiry (thresholds from K.EXPIRY_REMINDER_DAYS, default 3 and 1) the owner gets a
    reminder with a green "renew" button;
  * when a service passes its expiry it is marked EXPIRED, the owner is told, and admins get a note
    for services they manage by hand (VPS / reseller / domain).
Each threshold is sent once per period; renewals must call `reset_reminders(service)`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from sqlalchemy import select

from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import Service
from app.keyboards.common import ServiceCB
from app.services.notify import notify_admins, safe_send
from app.services.settings import K
from app.texts import common
from app.ui.buttons import Kb, blue, green
from app.utils.jalali import jdatetime_str
from app.utils.text import esc

logger = logging.getLogger(__name__)

EXPIRED_MARK = 0
MANUAL_KINDS = {"vps", "reseller", "domain", "virtual"}


def reset_reminders(service: Service) -> None:
    """Call after a renewal so the next period gets its reminders again."""
    service.reminders_sent = []
    service.notified_usage = False


def _remaining_text(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    if hours >= 48:
        return f"{hours // 24} روز"
    if hours >= 1:
        return f"{hours} ساعت"
    return "کمتر از یک ساعت"


def _keyboard(service: Service):
    renew: object = ServiceCB(kind=service.kind, id=service.id, action="renew")
    if service.kind == "virtual":  # virtual services are bought again from the shop
        from app.keyboards.virtual import GsCB

        renew = GsCB(action="prod", id=service.product_id) if service.product_id else GsCB(action="home")
    return (
        Kb()
        .row(green(common.BTN_RENEW_SERVICE, renew))
        .row(blue(common.BTN_VIEW_SERVICE, ServiceCB(kind=service.kind, id=service.id, action="view")))
        .markup()
    )


async def send_expiry_reminders(app: App, bot: Bot, now: datetime | None = None) -> int:
    """Send due reminders / expiry notices; returns how many messages were sent."""
    now = now or datetime.now(timezone.utc)
    thresholds = sorted({int(d) for d in (await app.settings.get(K.EXPIRY_REMINDER_DAYS) or []) if int(d) > 0}, reverse=True)
    horizon = now + timedelta(days=max(thresholds, default=0))
    sent = 0
    async with app.session_factory() as session:
        services = (
            await session.execute(
                select(Service)
                .where(
                    Service.status == ServiceStatus.ACTIVE.value,
                    Service.expires_at.is_not(None),
                    Service.expires_at <= horizon,
                )
                .order_by(Service.expires_at)
                .limit(500)
            )
        ).scalars().all()
        expired_manual: list[Service] = []
        for service in services:
            done = set(service.reminders_sent or [])
            remaining = service.expires_at - now
            icon = common.SERVICE_KIND.get(service.kind, "•")
            if remaining.total_seconds() <= 0:
                service.status = ServiceStatus.EXPIRED.value
                if EXPIRED_MARK not in done:
                    service.reminders_sent = sorted(done | {EXPIRED_MARK}, reverse=True)
                    text = common.SERVICE_EXPIRED_NOTICE.format(
                        icon=icon, title=esc(service.title), date=jdatetime_str(service.expires_at, app.config.tz)
                    )
                    if await safe_send(bot, service.user_id, text, _keyboard(service)):
                        sent += 1
                    if service.kind in MANUAL_KINDS:
                        expired_manual.append(service)
                continue
            due = [t for t in thresholds if remaining <= timedelta(days=t) and t not in done]
            if not due:
                continue
            smallest = min(due)
            service.reminders_sent = sorted(done | {t for t in thresholds if t >= smallest}, reverse=True)
            text = common.SERVICE_EXPIRY_REMINDER.format(
                icon=icon,
                title=esc(service.title),
                remaining=_remaining_text(remaining),
                date=jdatetime_str(service.expires_at, app.config.tz),
            )
            if await safe_send(bot, service.user_id, text, _keyboard(service)):
                sent += 1
        await session.commit()

    if expired_manual:
        lines = "\n".join(
            f"{common.SERVICE_KIND.get(s.kind, '•')} #{s.id} {esc(s.title)} — کاربر <code>{s.user_id}</code>"
            for s in expired_manual[:30]
        )
        await notify_admins(bot, app, common.ADMIN_SERVICES_EXPIRED.format(count=len(expired_manual), lines=lines))
    return sent
