"""Admin: live server monitoring (AdminCB section="monitor"). Super admins, creators and licensed owners.

Pick a panel → the bot checks its host from Iran + a few datacenters (via check-host.net) and replies
with a professional monitoring card (status, ping from Iran, best/worst, uptime, per-probe latency).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Panel
from app.filters import IsAdmin, IsPrivate
from app.keyboards.common import AdminCB
from app.keyboards.monitor import MonCB, all_result, result, section
from app.services import monitor
from app.texts import monitor as t
from app.ui.screen import render
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="admin.monitor")
router.callback_query.filter(IsAdmin(), IsPrivate())

PANEL_TYPE_LABEL = {"xui": "3x-ui", "marzban": "مرزبان", "pasarguard": "پاسارگارد", "hmpanel": "HmPanel"}


async def _panels(session: AsyncSession) -> list[Panel]:
    return list((await session.execute(select(Panel).order_by(Panel.id))).scalars().all())


def _ms(v) -> str:
    return f"{v:.0f}ms" if v is not None else t.NONE


def report_caption(name: str, rep: monitor.HostReport) -> str:
    status = t.STATUS_UP if rep.up else t.STATUS_DOWN
    uptime = f"{rep.uptime:.0f}%" if rep.uptime is not None else t.NONE
    best = f"{rep.best.city or rep.best.cc.upper()} {_ms(rep.best.latency_ms)}" if rep.best else t.NONE
    worst = f"{rep.worst.city or rep.worst.cc.upper()} {_ms(rep.worst.latency_ms)}" if rep.worst else t.NONE
    return t.RESULT.format(
        name=esc(name), status=status, uptime=uptime, host=esc(f"{rep.host}:{rep.port}"),
        ip=t.IP_LINE.format(ip=esc(rep.ip)) if rep.ip else "",
        iran=_ms(rep.iran_avg), reached=rep.reached, total=rep.total, best=esc(best), worst=esc(worst),
    )


async def _card(name: str, subtitle: str, rep: monitor.HostReport) -> bytes | None:
    try:
        from app.utils.monitorcard import render_monitor_card
        return await asyncio.to_thread(render_monitor_card, rep, title=name, subtitle=subtitle)
    except Exception:
        logger.warning("monitor card render failed", exc_info=True)
        return None


@router.callback_query(AdminCB.filter(F.section == "monitor"))
@router.callback_query(MonCB.filter(F.action == "home"))
async def cb_section(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    panels = await _panels(session)
    await render(call, app, t.SECTION if panels else t.SECTION_EMPTY, section(panels))


@router.callback_query(MonCB.filter(F.action == "panel"))
async def cb_panel(call: CallbackQuery, callback_data: MonCB, app: App, session: AsyncSession) -> None:
    panel = await session.get(Panel, callback_data.id)
    if panel is None:
        await cb_section(call, app, session)
        return
    host, _ = monitor.extract_host(panel.base_url)
    if not host:
        await call.answer(t.NO_HOST, show_alert=True)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.CHECKING)
    rep = await monitor.check(app, panel.base_url)
    subtitle = PANEL_TYPE_LABEL.get(panel.type, panel.type)
    card = await _card(panel.name, subtitle, rep)
    await render(call, app, report_caption(panel.name, rep), result(panel.id), photo=card)


@router.callback_query(MonCB.filter(F.action == "all"))
async def cb_all(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    panels = await _panels(session)
    if not panels:
        await render(call, app, t.SECTION_EMPTY, section(panels))
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.CHECKING_ALL)
    lines = []
    for panel in panels[:12]:
        rep = await monitor.check(app, panel.base_url)
        dot = "🟢" if rep.up else "🔴"
        uptime = f"{rep.uptime:.0f}%" if rep.uptime is not None else t.NONE
        lines.append(t.ALL_ROW.format(dot=dot, name=esc(panel.name), iran=_ms(rep.iran_avg),
                                      uptime=uptime, reached=rep.reached, total=rep.total))
    await render(call, app, t.ALL_HEAD + ("".join(lines) or t.ALL_EMPTY), all_result())
