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

PANEL_TYPE_LABEL = {"xui": "3x-ui", "marzban": "مرزبان", "pasarguard": "پاسارگارد",
                    "hmpanel": "HmPanel", "nova": "Nova-X Panel"}


async def _panels(session: AsyncSession) -> list[Panel]:
    return list((await session.execute(select(Panel).order_by(Panel.id))).scalars().all())


def _ms(v) -> str:
    return f"{v:.0f}ms" if v is not None else t.NONE


_INTL = {"good": "عالی 🟢", "degraded": "متوسط 🟡", "poor": "ضعیف 🔴", "unknown": t.NONE}


def panel_caption(name: str, reports: list, intl) -> str:
    up = sum(1 for r in reports if r.up)
    best = min((r.iran_avg for r in reports if r.iran_avg is not None), default=None)
    return t.RESULT.format(
        name=esc(name), online=up, servers=len(reports),
        intl=_INTL.get(intl.status, t.NONE), intl_ms=_ms(intl.avg_ms),
        best=_ms(best),
    )


async def _brand(app: App) -> str:
    """The brand printed on the card — the admin's configured bot/shop name."""
    from app.services.settings import K
    return str(await app.settings.get(K.QR_BRAND_NAME) or await app.settings.get(K.SHOP_NAME) or "SpeedVipBot")


async def _card(app: App, name: str, subtitle: str, reports: list, intl) -> bytes | None:
    try:
        from app.utils.monitorcards import render
        brand = await _brand(app)
        return await asyncio.to_thread(render, name, subtitle, reports, intl, brand=brand)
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
    targets = await monitor.panel_targets(app, session, panel)
    if not targets:
        await call.answer(t.NO_HOST, show_alert=True)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    notice = None  # visible "please wait" — the live check takes a few seconds
    with contextlib.suppress(Exception):
        notice = await call.message.answer(t.PANEL_WAIT)
    intl = await monitor.check_international(app)
    reports = await monitor.check_many(app, targets)
    subtitle = PANEL_TYPE_LABEL.get(panel.type, panel.type)
    card = await _card(app, panel.name, subtitle, reports, intl)
    if notice is not None:
        with contextlib.suppress(Exception):
            await notice.delete()
    await render(call, app, panel_caption(panel.name, reports, intl), result(panel.id), photo=card)


@router.callback_query(MonCB.filter(F.action == "all"))
async def cb_all(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    panels = await _panels(session)
    if not panels:
        await render(call, app, t.SECTION_EMPTY, section(panels))
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.CHECKING_ALL)
    intl = await monitor.check_international(app)
    lines = [t.INTL_ROW.format(status=_INTL.get(intl.status, t.NONE), ms=_ms(intl.avg_ms))]
    for panel in panels[:12]:
        targets = await monitor.panel_targets(app, session, panel)
        reports = await monitor.check_many(app, targets) if targets else []
        up = sum(1 for r in reports if r.up)
        dot = "🟢" if up and up == len(reports) else ("🟡" if up else "🔴")
        best = min((r.iran_avg for r in reports if r.iran_avg is not None), default=None)
        lines.append(t.ALL_ROW.format(dot=dot, name=esc(panel.name), iran=_ms(best),
                                      reached=up, total=len(reports)))
    await render(call, app, t.ALL_HEAD + "".join(lines), all_result())
