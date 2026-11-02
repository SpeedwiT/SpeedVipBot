"""Independent provisioning for the website.

When a VPN order is paid on the site, the site provisions the panel user *itself* by calling the bot's
`app.services.vpn.provision` with a website-built `App`. This means delivery works even if the Telegram
bot process is down. If provisioning fails (e.g. the panel is briefly unreachable), the service is left
PENDING and, when the bot's Redis queue is reachable, a retry job is also enqueued as a safety net, so the
bot worker will pick it up later — but the site never depends on that to deliver.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ServiceStatus
from app.db.models import Service
from app.services import vpn

from web.runtime import get_app
from web.services.queue import enqueue_vpn_delivery

logger = logging.getLogger("speedshop.provision")


async def provision_service(session: AsyncSession, service_id: int) -> str:
    """Provision a pending VPN service in-process. Returns: delivered | pending | no_panel | error.

    The caller owns the session/transaction; this commits on success so the delivered config is visible
    immediately on the account page.
    """
    app = get_app()
    service, account = await vpn.load_vpn_service(session, service_id, lock=True)
    if service is None or account is None or service.status != ServiceStatus.PENDING.value:
        return "skipped"
    try:
        result = await vpn.provision(app, session, service, adopt_existing=True)
    except Exception:  # never let a panel error break the request
        logger.exception("web provisioning crashed for service %s", service_id)
        result = None

    if result is not None and result.ok:
        await session.commit()
        return "delivered"

    # Leave it pending; hand it to the bot worker as a fallback if Redis is reachable.
    await session.commit()
    status = getattr(result, "status", "error") or "error"
    try:
        await enqueue_vpn_delivery(service_id)
    except Exception:
        logger.warning("could not enqueue fallback delivery for service %s", service_id)
    return "no_panel" if status == "no_panel" else "pending"


async def provision_and_summary(session: AsyncSession, service_id: int) -> tuple[str, Service | None]:
    outcome = await provision_service(session, service_id)
    service = await session.get(Service, service_id)
    return outcome, service
