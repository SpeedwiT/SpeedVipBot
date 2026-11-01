"""Background license loop of the bot process (the worker runs the same checks less often).

* Customer bots: ask the license server every CHECK_EVERY seconds, so a license the seller disabled or
  deleted stops the bot within minutes (and a missing server stops it after botlicense.ONLINE_GRACE).
* The seller's bot: find the server's public IP every few minutes. When it changed (new server, IP
  changed after filtering), install links and the addresses sent to customer bots use the new IP at once,
  and the super admins are told.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot

from app.core.context import App
from app.services import botlicense as bl
from app.services import licserver

logger = logging.getLogger(__name__)

IP_EVERY = 300


async def notify_ip_change(app: App, bot: Bot, ip: str) -> None:
    from app.services.notify import safe_send
    from app.texts import botlicense as t
    from app.utils.text import esc

    command = licserver.install_command(app) or "—"
    text = t.VD_IP_CHANGED.format(ip=ip, command=esc(command))
    for admin_id in sorted(app.config.admin_ids):
        await safe_send(bot, admin_id, text)


async def tick(app: App, bot: Bot, *, check_ip: bool) -> None:
    if bl.is_vendor(app):
        if check_ip:
            ip, changed = await licserver.refresh_public_ip(app)
            if changed and ip:
                logger.warning("Public IP of this server is now %s", ip)
                await notify_ip_change(app, bot, ip)
        return
    await bl.online_check(app)
    await write_known_servers(app)


async def write_known_servers(app: App) -> None:
    """Write the license server addresses the bot currently knows to control/servers.json, so the host
    updater (`vipbot`) can reach a moved server even when .env still has the old address."""
    import json
    from pathlib import Path

    try:
        urls = await bl.server_urls(app)
        if not urls:
            return
        directory = Path(app.config.control_dir)
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / ".servers.json.tmp"
        tmp.write_text(json.dumps({"servers": urls}))
        tmp.replace(directory / "servers.json")
    except Exception:
        logger.debug("Could not write known license servers", exc_info=True)


async def run(app: App, bot: Bot) -> None:
    rounds = 0
    while True:
        try:
            await tick(app, bot, check_ip=rounds % max(1, IP_EVERY // bl.CHECK_EVERY) == 0)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("License check failed")
        rounds += 1
        await asyncio.sleep(bl.CHECK_EVERY)


def start(app: App, bot: Bot) -> asyncio.Task:
    return asyncio.create_task(run(app, bot), name="license-watch")


async def stop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
