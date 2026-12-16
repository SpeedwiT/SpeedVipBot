"""Updater jobs: tell the admin who started an in-bot update how it went, and automatically check for new
versions and notify the admins when one is available (with an update button)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.services import botlicense as bl
from app.services import updater
from app.services.settings import K
from app.services.notify import safe_send
from app.texts import updater as t
from app.utils.text import esc, fit
from app.keyboards.common import AdminCB
from app.ui.buttons import Kb, green


async def update_watch(ctx: dict[str, Any]) -> bool:
    app = ctx["app"]
    result = await updater.finished_pending(app)
    if result is None:
        return False
    request, status = result
    if request.get("action") == "check":
        if status is not None and status.update_available:
            if await app.settings.get(K.UPDATE_AUTO_INSTALL) and not bl.is_vendor(app) and not updater.request_pending(app):
                await start_auto_update(app, ctx["bot"], status.current, status.latest)
            else:
                await notify_update_available(app, ctx["bot"], status.current, status.latest, status.changes)
        return True
    if request.get("action") != "update":
        return True
    if status is None:
        text = t.TIMEOUT
    elif status.state == "done":
        build_val = status.current if status.current and status.current not in ("unknown", "—") else updater.current_build(app)
        text = t.DONE.format(build=esc(build_val))
    else:
        text = t.FAILED.format(message=esc(fit(status.message, 1200)))
    recipients = [int(request.get("by") or 0)] if int(request.get("by") or 0) else sorted(app.config.admin_ids)
    for admin_id in recipients:
        await safe_send(ctx["bot"], admin_id, text)
    return True


async def start_auto_update(app, bot, current: str, latest: str) -> None:
    """Customer opted into automatic updates: install the new build now (the updater rolls back on failure)."""
    try:
        if not await app.redis.set(NOTIFIED_KEY.format(build=latest), 1, nx=True, ex=30 * 86400):
            return
    except Exception:
        pass
    try:
        await updater.send_request(app, "update", 0)
    except OSError:
        await notify_update_available(app, bot, current, latest)
        return
    for admin_id in sorted(app.config.admin_ids):
        await safe_send(bot, admin_id, t.AUTO_UPDATE_STARTED.format(current=esc(current or "?"), latest=esc(latest)))


NOTIFIED_KEY = "vipbot:update:notified:{build}"
CHECK_THROTTLE_KEY = "vipbot:update:autocheck"
CHECK_THROTTLE_SECONDS = 50


async def notify_update_available(
    app,
    bot,
    current: str,
    latest: str,
    changes: list[str] | None = None,
    *,
    notes: str = "",
) -> int:
    """Tell the admins a new version is available (once per build), with structured release notes
    (new features & bug fixes) and a direct update button."""
    if not latest:
        return 0
    try:
        if not await app.redis.set(NOTIFIED_KEY.format(build=latest), 1, nx=True, ex=30 * 86400):
            return 0
    except Exception:
        pass
    from app.services import github_updater

    structured = github_updater.format_structured_changelog(changes or [], notes=notes)
    notes_block = f"\n{structured}\n" if structured else ""
    # A hosted tenant updates through its provider; a self-hosted bot opens the confirm screen.
    action = "provider" if app.config.managed else "install"
    from app.handlers.admin.updater import UpCB

    markup = (
        Kb()
        .row(green(t.BTN_UP_NOW, UpCB(action=action)))
        .row(green(t.BTN_UP_OPEN, AdminCB(section="updater")))
        .markup()
    )
    from app.services.notify import admin_targets

    text = t.UPDATE_AVAILABLE.format(current=esc(current or "?"), latest=esc(latest), notes=notes_block)
    targets = sorted(set(app.config.admin_ids) | set(await admin_targets(app)))
    sent = 0
    for admin_id in targets:
        if await safe_send(bot, admin_id, text, markup) is not None:
            sent += 1
    return sent


async def auto_check(ctx: dict[str, Any]) -> bool:
    """Check for a new version on GitHub (shared hosting or Docker) and notify admins immediately
    with new features and bug fixes."""
    app = ctx["app"]
    if bl.is_vendor(app):
        return False
    try:
        if not await app.redis.set(CHECK_THROTTLE_KEY, 1, nx=True, ex=CHECK_THROTTLE_SECONDS):
            return False
    except Exception:
        pass

    from app.services import github_updater

    gh = await github_updater.resolve_github_config(app)
    if github_updater.is_host_environment(app) or gh.configured:
        res = await github_updater.check_host_updates(app)
        if res.ok and res.update_available:
            if (
                not github_updater.is_host_environment(app)
                and await app.settings.get(K.UPDATE_AUTO_INSTALL)
                and updater.agent_installed(app)
                and not updater.request_pending(app)
            ):
                await start_auto_update(app, ctx["bot"], res.current, res.latest)
            else:
                await notify_update_available(app, ctx["bot"], res.current, res.latest, res.changes, notes=res.notes)
        return res.ok

    if not updater.agent_installed(app) or updater.request_pending(app):
        return False
    if await updater.pending(app) is not None:
        return False
    try:
        await updater.send_request(app, "check", 0)
    except OSError:
        return False
    return True


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [
    cron(update_watch, second=40, run_at_startup=True),
    cron(auto_check, second=15, run_at_startup=True),
]
