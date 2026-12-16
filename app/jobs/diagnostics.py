"""Automatic self-healing: every few minutes run the health checks, apply the safe fixes by itself, and
tell the super admins what was wrong and that it was fixed (what still needs them gets a button)."""

from __future__ import annotations

from typing import Any

from arq import cron

from app.core.context import App
from app.keyboards.common import AdminCB
from app.services import diagnostics as diag
from app.services.notify import safe_send
from app.services.settings import K
from app.texts import diagnostics as t
from app.ui.buttons import Kb, green
from app.utils.text import esc, fit


async def auto_heal(ctx: dict[str, Any]) -> int:
    app: App = ctx["app"]
    bot = ctx["bot"]
    if not await app.settings.get(K.DIAG_AUTO_HEAL):
        return 0
    report, fixed, manual = await diag.auto_heal(app, bot)
    if not fixed and not manual:
        return 0  # everything healthy, or nothing new to act on
    if not fixed and manual:
        import hashlib

        sig = hashlib.sha1("|".join(f"{c.key}:{c.detail}" for c in manual).encode("utf-8")).hexdigest()[:12]
        try:
            if not await app.redis.set(f"vipbot:diag:manual_sig:{sig}", 1, nx=True, ex=6 * 3600):
                return 0
        except Exception:
            pass
    problems = [c for c in report.checks if c.status != diag.OK]
    found = t.HEAL_FOUND.format(count=len(problems))
    fixed_block = ""
    if fixed:
        items = "\n".join(t.HEAL_FIXED_ITEM.format(title=esc(title), message=esc(fit(msg, 160))) for title, msg in fixed)
        fixed_block = t.HEAL_FIXED_HEAD.format(items=items)
    manual_block = ""
    if manual:
        items = "\n".join(t.HEAL_MANUAL_ITEM.format(title=esc(c.title), detail=esc(fit(c.detail, 160))) for c in manual)
        manual_block = t.HEAL_MANUAL_HEAD.format(items=items)
    text = t.HEAL_REPORT.format(found=found, fixed=fixed_block, manual=manual_block)
    markup = Kb().row(green(t.BTN_DIAG_OPEN, AdminCB(section="diag"))).markup()
    sent = 0
    for admin_id in sorted(app.config.admin_ids):
        if await safe_send(bot, admin_id, text, markup) is not None:
            sent += 1
    return sent


FUNCTIONS: list[Any] = []
CRON_JOBS: list[Any] = [cron(auto_heal, minute=set(range(4, 60, 15)), second=0)]
