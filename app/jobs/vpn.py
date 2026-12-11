"""VPN jobs: delivery retries (with final refund) and usage/status sync from the panels.

Owner: feature B2. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot. Time-based expiry reminders are NOT sent here: the foundation job
`app/jobs/expiry.py` handles them for every service kind.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup
from arq import cron
from sqlalchemy import select

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Panel, Service, VpnAccount
from app.keyboards import vpn as keyboards
from app.services import vpn
from app.services.notify import notify_admins, safe_send
from app.services.panels.base import UserNotFound, VpnUserInfo
from app.texts import vpn as texts
from app.utils.text import esc, money

logger = logging.getLogger(__name__)

SYNC_BATCH = 200
SYNC_CONCURRENCY = 5
PANEL_FAILURES_BEFORE_SKIP = 3  # a panel that failed this often is skipped for the rest of the run


# ---------------------------------------------------------------- delivery retries


async def retry_delivery(app: App, bot: Bot, service_id: int, attempt: int) -> str:
    """One delivery retry. Returns: skipped | delivered | manual | retry | refunded."""
    async with app.session_factory() as session:
        service, account = await vpn.load_vpn_service(session, service_id, lock=True)
        if service is None or account is None or service.status != ServiceStatus.PENDING.value:
            return "skipped"
        result = await vpn.provision(app, session, service, adopt_existing=True)
        if result.ok:
            await session.commit()
            payer_id = await vpn.send_delivery(app, bot, session, service)
            if payer_id is not None:
                await safe_send(bot, payer_id, texts.GIFT_RETRY_DELIVERED_BUYER.format(username=esc(account.username)))
            await notify_admins(
                bot, app, texts.ADMIN_RETRY_OK.format(username=esc(account.username), service_id=service.id)
            )
            return "delivered"
        if result.status == "no_panel":
            await session.commit()
            await notify_admins(
                bot,
                app,
                texts.ADMIN_MANUAL_NEEDED.format(
                    username=esc(account.username), service_id=service.id, user_id=service.user_id
                ),
            )
            return "manual"
        if attempt < vpn.MAX_DELIVERY_ATTEMPTS and await vpn.enqueue_retry(app, service.id, attempt + 1):
            await session.commit()
            logger.info("VPN delivery attempt %s for service %s failed: %s", attempt, service.id, result.error)
            return "retry"
        username = account.username
        panel = await vpn.panel_name(session, account.panel_id)
        invoice = await vpn.purchase_invoice(session, service)
        notify_user_id = invoice.user_id if invoice is not None else service.user_id
        amount = await vpn.fail_and_refund(session, service, reason="خطای ساخت سرویس روی پنل")
        await session.commit()
    await safe_send(
        bot,
        notify_user_id,
        texts.DELIVERY_FAILED_REFUNDED.format(username=esc(username), amount=money(amount)),
        keyboards.failed_order(),
    )
    await notify_admins(
        bot,
        app,
        texts.ADMIN_DELIVERY_FAILED.format(
            user_id=notify_user_id,
            username=esc(username),
            service_id=service.id,
            panel=esc(panel),
            error=esc(result.error),
            amount=money(amount),
        ),
    )
    return "refunded"


async def vpn_retry_delivery(ctx: dict[str, Any], service_id: int, attempt: int = 1) -> str:
    return await retry_delivery(ctx["app"], ctx["bot"], service_id, attempt)


# ---------------------------------------------------------------- usage / status sync


def _notice(
    service: Service, account: VpnAccount, info: VpnUserInfo, event: str
) -> tuple[str, InlineKeyboardMarkup] | None:
    username = esc(account.username)
    if event == "usage":
        limit = info.data_limit_bytes or 1
        used = account.used_bytes
        template = texts.USAGE_WARNING_TEST if account.is_test else texts.USAGE_WARNING
        text = template.format(
            username=username,
            used=vpn.fmt_bytes(used),
            total=vpn.fmt_bytes(limit),
            percent=min(100, round(used * 100 / limit)),
            left=vpn.fmt_bytes(max(0, limit - used)),
        )
        return text, keyboards.renew_shortcut(service, account.is_test)
    if event == "limited":
        template = texts.TRAFFIC_FINISHED_TEST if account.is_test else texts.TRAFFIC_FINISHED
        return template.format(username=username), keyboards.renew_shortcut(service, account.is_test)
    if event == "disabled":
        return texts.PANEL_DISABLED.format(username=username), keyboards.support_shortcut(service)
    if event == "expired":
        return texts.PANEL_EXPIRED.format(username=username), keyboards.renew_shortcut(service, account.is_test)
    return None  # "reactivated": nothing to say


async def sync_all(app: App, bot: Bot) -> dict[str, int]:
    """Refresh usage/status of every ACTIVE VPN service and send usage / traffic notices."""
    stats: Counter[str] = Counter()
    failures: Counter[int] = Counter()
    semaphore = asyncio.Semaphore(SYNC_CONCURRENCY)
    last_id = 0
    while True:
        notices: list[tuple[int, str, InlineKeyboardMarkup]] = []
        async with app.session_factory() as session:
            rows = (
                await session.execute(
                    select(Service, VpnAccount)
                    .join(VpnAccount, VpnAccount.service_id == Service.id)
                    .where(
                        Service.kind == ProductKind.VPN.value,
                        Service.status == ServiceStatus.ACTIVE.value,
                        VpnAccount.panel_id.is_not(None),
                        Service.id > last_id,
                    )
                    .order_by(Service.id)
                    .limit(SYNC_BATCH)
                )
            ).all()
            if not rows:
                break
            last_id = rows[-1][0].id
            panel_ids = {account.panel_id for _, account in rows}
            panels = {
                panel.id: panel
                for panel in (await session.execute(select(Panel).where(Panel.id.in_(panel_ids)))).scalars()
            }

            async def fetch(
                account: VpnAccount, panels: dict[int, Panel] = panels
            ) -> tuple[VpnUserInfo | None, str | None]:
                panel = panels.get(account.panel_id or 0)
                if panel is None:
                    return None, "no_panel"
                async with semaphore:
                    if failures[panel.id] >= PANEL_FAILURES_BEFORE_SKIP:
                        return None, "skipped"
                    try:
                        return await vpn.fetch_info(app, panel, account), None
                    except UserNotFound:
                        logger.warning("VPN user %s not found on panel %s", account.username, panel.id)
                        return None, "not_found"
                    except Exception as exc:
                        failures[panel.id] += 1
                        logger.info("VPN sync of %s on panel %s failed: %r", account.username, panel.id, exc)
                        return None, "error"

            results = await asyncio.gather(*(fetch(account) for _, account in rows))
            now = vpn.utcnow()
            for (service, account), (info, error) in zip(rows, results, strict=True):
                if info is None:
                    stats[error or "error"] += 1
                    continue
                stats["synced"] += 1
                event = vpn.apply_sync(service, account, info, now)
                if event:
                    stats[event] += 1
                    notice = _notice(service, account, info, event)
                    if notice is not None:
                        notices.append((service.user_id, *notice))
            await session.commit()
        for user_id, text, markup in notices:
            if await safe_send(bot, user_id, text, markup):
                stats["notified"] += 1
        if len(rows) < SYNC_BATCH:
            break
    if stats:
        logger.info("VPN sync: %s", dict(stats))
    return dict(stats)


async def sync_vpn_services(ctx: dict[str, Any]) -> dict[str, int]:
    return await sync_all(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = [vpn_retry_delivery, sync_vpn_services]
CRON_JOBS: list[Any] = [cron(sync_vpn_services, minute={15, 45}, second=0)]
