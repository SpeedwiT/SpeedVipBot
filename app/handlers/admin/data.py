"""Data center admin (section='data'): all orders of every kind, global search, Excel/CSV exports.

Owner: feature H. Handles AdminListCB(what="orders" | "order"); users (F) and invoices/ledger (A) are
only linked to.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import re
import secrets
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jdatetime
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, Message
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, RequestStatus, ServiceStatus
from app.db.models import DomainOrder, Invoice, Panel, Product, Service, User, VpnAccount, VpsRequest, VpsServer
from app.filters import IsAdmin, IsPrivate
from app.keyboards import data as kb
from app.keyboards.common import AdminCB, AdminListCB
from app.keyboards.data import DataCB
from app.services import vps as vps_svc
from app.services import export as exporter
from app.services.expiry import reset_reminders
from app.services.panels import base as panels_base
from app.states.data import DataStates
from app.texts import common
from app.texts import data as t
from app.ui.buttons import blue
from app.ui.screen import remember_screen, render
from app.utils.codes import normalize_txn
from app.utils.jalali import jdatetime_str, remaining_days, to_jalali
from app.utils.text import bytes_to_gb, esc, fit, gb, gb_to_bytes, money, num, to_en_digits

logger = logging.getLogger(__name__)

router = Router(name="admin.data")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

SEARCH_LIMIT = 12
PANEL_TIMEOUT = 30
EXPORT_LOCK_KEY = "vipbot:data:export:{admin_id}"
_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_USERNAME_RE = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{2,31})$")
_WORD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{1,63}$")


def panel_client(panel: Panel, app: App) -> panels_base.PanelClient:
    """Module attribute so tests can replace the panel client with a fake."""
    return panels_base.get_client(panel, app)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _kind_icon(kind: str) -> str:
    return common.SERVICE_KIND.get(kind, "•")


def _status_short(status: str) -> str:
    return t.STATUS_SHORT.get(status, status)


def _user_name(user: User | None, fallback: object = "—") -> str:
    if user is None:
        return esc(fallback)
    name = esc(user.full_name or "—")
    return f"{name} (@{esc(user.username)})" if user.username else name


# ================================================================ home


def _day_start(app: App, now: datetime) -> datetime:
    return now.astimezone(app.config.tz).replace(hour=0, minute=0, second=0, microsecond=0)


def _month_start(app: App, now: datetime) -> tuple[datetime, str]:
    j = to_jalali(now, app.config.tz)
    first = jdatetime.date(j.year, j.month, 1).togregorian()
    start = datetime(first.year, first.month, first.day, tzinfo=app.config.tz)
    return start, f"{j.strftime('%Y/%m')}"


async def home_text(app: App, session: AsyncSession) -> str:
    now = utcnow()
    today = _day_start(app, now)
    month, month_label = _month_start(app, now)
    users, users_today = (
        await session.execute(select(func.count(User.id), func.count(User.id).filter(User.created_at >= today)))
    ).one()
    by_status = dict((await session.execute(select(Service.status, func.count(Service.id)).group_by(Service.status))).all())
    lines = [
        t.SERVICE_LINE.format(label=common.SERVICE_STATUS.get(s.value, s.value), count=num(by_status[s.value]))
        for s in ServiceStatus
        if by_status.get(s.value)
    ]
    paid = Invoice.status == InvoiceStatus.PAID.value
    sale = Invoice.kind.in_((InvoiceKind.PURCHASE.value, InvoiceKind.RENEWAL.value))
    row = (
        await session.execute(
            select(
                func.count(Invoice.id).filter(paid, Invoice.paid_at >= today),
                func.coalesce(func.sum(Invoice.amount).filter(paid, Invoice.paid_at >= today), 0),
                func.coalesce(func.sum(Invoice.amount).filter(paid, sale, Invoice.paid_at >= today), 0),
                func.coalesce(func.sum(Invoice.amount).filter(paid, sale, Invoice.paid_at >= month), 0),
                func.count(Invoice.id).filter(Invoice.status == InvoiceStatus.REVIEW.value),
            )
        )
    ).one()
    return t.HOME.format(
        users=num(users),
        users_today=num(users_today),
        services=num(sum(by_status.values())),
        service_lines="\n".join(lines) or t.NO_SERVICES,
        paid_today=num(row[0]),
        paid_today_sum=money(int(row[1])),
        sales_today=money(int(row[2])),
        month=month_label,
        sales_month=money(int(row[3])),
        review=num(row[4]),
        now=jdatetime_str(now, app.config.tz),
    )


@router.callback_query(AdminCB.filter(F.section == "data"))
async def cb_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await render(call, app, await home_text(app, session), kb.home())


@router.callback_query(DataCB.filter(F.action == "refresh"))
async def cb_refresh(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await cb_home(call, state, app, session)


# ================================================================ orders list


def _filters(kind: str, status: str, uid: int, *, skip: str = "") -> list[Any]:
    conditions: list[Any] = []
    if uid:
        conditions.append(Service.user_id == uid)
    if skip != "kind" and kb.KIND_TOKENS.get(kind):
        conditions.append(Service.kind == kb.KIND_TOKENS[kind])
    if skip != "status" and kb.STATUS_TOKENS.get(status):
        conditions.append(Service.status == kb.STATUS_TOKENS[status])
    return conditions


async def _counts(session: AsyncSession, column: Any, tokens: dict[str, str | None], conditions: list[Any]) -> dict[str, int]:
    rows = dict((await session.execute(select(column, func.count(Service.id)).where(*conditions).group_by(column))).all())
    return {token: (sum(rows.values()) if value is None else rows.get(value, 0)) for token, value in tokens.items()}


@router.callback_query(AdminListCB.filter(F.what == "orders"))
async def cb_orders(call: CallbackQuery, callback_data: AdminListCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    kind, status = kb.parse_filter(callback_data.f)
    uid = max(0, callback_data.id)
    conditions = _filters(kind, status, uid)
    total = (await session.execute(select(func.count(Service.id)).where(*conditions))).scalar_one()
    pages = max(1, (total + kb.ORDERS_PAGE - 1) // kb.ORDERS_PAGE)
    page = min(max(0, callback_data.page), pages - 1)
    services = (
        await session.execute(
            select(Service).where(*conditions).order_by(Service.id.desc()).offset(page * kb.ORDERS_PAGE).limit(kb.ORDERS_PAGE)
        )
    ).scalars().all()
    kind_counts = await _counts(session, Service.kind, {k: v for k, v in kb.KIND_TOKENS.items()}, _filters(kind, status, uid, skip="kind"))
    status_counts = await _counts(session, Service.status, kb.STATUS_TOKENS, _filters(kind, status, uid, skip="status"))
    lines = [
        t.ORDER_LINE.format(
            id=s.id,
            icon=_kind_icon(s.kind),
            kind=t.KIND_NAMES.get(s.kind, esc(s.kind)),
            title=esc(fit(s.title, 40)),
            status=_status_short(s.status),
            price=money(s.price),
            date=jdatetime_str(s.created_at, app.config.tz),
            user_id=s.user_id,
        )
        for s in services
    ]
    items = [
        (t.ORDER_BUTTON.format(id=s.id, kind=t.KIND_NAMES.get(s.kind, s.kind), status=_status_short(s.status)), s.id)
        for s in services
    ]
    user_line = ""
    if uid:
        user = await session.get(User, uid)
        user_line = t.ORDERS_USER.format(name=_user_name(user, uid), user_id=uid)
    text = t.ORDERS.format(
        user=user_line,
        kind=t.FILTER_ALL if kind == "all" else t.KIND_NAMES[kb.KIND_TOKENS[kind]],
        status=t.FILTER_ALL if status == "all" else t.STATUS_SHORT[kb.STATUS_TOKENS[status]],
        count=num(total),
        page=page + 1,
        pages=pages,
        lines="\n".join(lines) if lines else t.ORDERS_EMPTY,
    )
    markup = kb.orders(
        items, uid=uid, kind=kind, status=status, page=page, pages=pages, kind_counts=kind_counts, status_counts=status_counts
    )
    await render(call, app, text, markup)


# ================================================================ order card


def _expires_text(service: Service, app: App) -> str:
    if service.expires_at is None:
        return t.UNLIMITED
    days = remaining_days(service.expires_at)
    left = t.DAYS_LEFT.format(days=days) if days else t.EXPIRED_AGO
    return t.EXPIRES.format(date=jdatetime_str(service.expires_at, app.config.tz), days=left)


def _reminders_text(values: list[int] | None) -> str:
    if not values:
        return t.NONE
    return "، ".join(t.REMINDER_EXPIRED if v == 0 else t.REMINDER_DAYS.format(days=v) for v in values)


async def _panel_name(session: AsyncSession, panel_id: int | None) -> str:
    if not panel_id:
        return t.NONE
    panel = await session.get(Panel, panel_id)
    return f"{esc(panel.name)} (#{panel.id})" if panel else f"#{panel_id}"


async def _details(app: App, session: AsyncSession, service: Service) -> str:
    if service.kind == "vpn":
        acc = service.vpn
        if acc is None:
            return t.DETAILS_MISSING
        return t.VPN_DETAILS.format(
            panel=await _panel_name(session, acc.panel_id),
            username=esc(acc.username),
            used=gb(bytes_to_gb(acc.used_bytes)) if acc.used_bytes else "0",
            limit=gb(acc.data_limit_gb),
            days=f"{acc.days} روز" if acc.days else t.UNLIMITED,
            users=acc.user_limit or t.UNLIMITED,
            test=t.VPN_TEST if acc.is_test else "",
            synced=jdatetime_str(acc.last_synced_at, app.config.tz),
            sub=f"<code>{esc(acc.sub_url)}</code>" if acc.sub_url else t.NONE,
        )
    if service.kind == "vps":
        vps = service.vps
        host = service.host
        if vps is None and host is None:
            return t.DETAILS_MISSING
        open_requests = (
            await session.execute(
                select(func.count(VpsRequest.id)).where(
                    VpsRequest.service_id == service.id,
                    VpsRequest.status.in_((RequestStatus.PENDING.value, RequestStatus.IN_PROGRESS.value)),
                )
            )
        ).scalar_one()
        if host is not None and vps is None:
            specs = "، ".join(f"{esc(k)}: {esc(v)}" for k, v in (host.specs or {}).items()) or t.NONE
            return (
                f"🌐 هاست: <code>{esc(host.domain or '—')}</code>\n"
                f"🧰 پنل: <code>{esc(host.panel_url or '—')}</code>\n"
                f"👤 یوزرنیم: <code>{esc(host.username or '—')}</code>\n"
                f"⚙️ مشخصات: {fit(specs, 400)}\n"
                f"🛠 درخواست‌های باز: {open_requests}"
            )
        specs = "، ".join(f"{esc(k)}: {esc(v)}" for k, v in (vps.specs or {}).items()) or t.NONE
        return t.VPS_DETAILS.format(
            ip=esc(vps.ip_address or "—"), port=vps.ssh_port, user=esc(vps.username), os=esc(vps_svc.os_display(None, vps.os_version)),
            specs=fit(specs, 400), requests=open_requests,
        )
    if service.kind == "domain":
        dom = service.domain
        if dom is None:
            return t.DETAILS_MISSING
        return t.DOMAIN_DETAILS.format(
            domain=esc(dom.domain), years=dom.years, status=t.DOMAIN_STATUS.get(dom.status, esc(dom.status)),
            ns=esc(", ".join(dom.nameservers or [])) or t.NONE,
            requested=esc(", ".join(dom.requested_nameservers or [])) or t.NONE,
        )
    if service.kind == "reseller":
        res = service.reseller
        if res is None:
            return t.DETAILS_MISSING
        return t.RESELLER_DETAILS.format(
            panel=await _panel_name(session, res.panel_id), url=esc(res.panel_url or "—"),
            username=esc(res.username or "—"), mode=t.AUTO if res.auto else t.MANUAL,
            delivered=jdatetime_str(res.delivered_at, app.config.tz),
        )
    if service.kind == "botlicense":
        from app.services import botlicense as bl

        codes = await bl.service_codes(session, service.id)
        first = bl.service_bot(codes)
        bot = t.NONE
        if first is not None:
            bot = (f"@{esc(first.bound_username)} " if first.bound_username else "") + f"<code>{first.bound_bot_id}</code>"
        return t.BOTLICENSE_DETAILS.format(
            codes=", ".join(f"#{c.id}" for c in codes) or t.NONE, bot=bot,
            activated=jdatetime_str(first.bound_at, app.config.tz) if first and first.bound_at else t.NONE,
            check=jdatetime_str(first.last_check_at, app.config.tz) if first and first.last_check_at else t.NONE,
        )
    if service.kind == "virtual":
        order = service.virtual
        if order is None:
            return t.DETAILS_MISSING
        return t.VIRTUAL_DETAILS.format(
            input=f"<code>{esc(fit(order.customer_input, 300))}</code>" if order.customer_input else t.NONE,
            delivery=esc(fit(order.delivery_text, 600)) if order.delivery_text else t.NONE,
            delivered=jdatetime_str(order.delivered_at, app.config.tz),
        )
    return ""


async def order_screen(app: App, session: AsyncSession, service: Service, state: str, page: int) -> tuple[str, Any]:
    user = await session.get(User, service.user_id)
    product = await session.get(Product, service.product_id) if service.product_id else None
    invoices = (
        await session.execute(select(Invoice).where(Invoice.service_id == service.id).order_by(Invoice.id))
    ).scalars().all()
    invoice_lines = [
        t.INVOICE_LINE.format(
            code=esc(inv.code), kind=t.INVOICE_KIND.get(inv.kind, esc(inv.kind)), amount=money(inv.amount),
            status=t.INVOICE_STATUS.get(inv.status, esc(inv.status)), date=jdatetime_str(inv.created_at, app.config.tz),
        )
        for inv in invoices[-10:]
    ]
    text = t.ORDER.format(
        id=service.id,
        owner=_user_name(user, service.user_id),
        user_id=service.user_id,
        icon=_kind_icon(service.kind),
        kind=t.KIND_FULL.get(service.kind, esc(service.kind)),
        title=esc(service.title),
        product=f"{esc(product.title)} (#{product.id})" if product else t.NONE,
        price=money(service.price),
        status=common.SERVICE_STATUS.get(service.status, esc(service.status)),
        created=jdatetime_str(service.created_at, app.config.tz),
        expires=_expires_text(service, app),
        reminders=_reminders_text(service.reminders_sent),
        note=esc(fit(service.admin_note, 600)) if service.admin_note else t.NONE,
        details=await _details(app, session, service),
        invoices="\n".join(invoice_lines) or t.NO_INVOICES,
    )
    buttons = [
        (fit(t.INVOICE_BUTTON.format(code=inv.code, status=t.INVOICE_STATUS.get(inv.status, inv.status).split(" ", 1)[-1]), 32), inv.id)
        for inv in reversed(invoices)
    ]
    return text, kb.order(service.id, service.user_id, state, page, buttons)


async def _load_service(session: AsyncSession, service_id: int, *, lock: bool = False) -> Service | None:
    query = select(Service).where(Service.id == service_id)
    if lock:
        query = query.with_for_update()
    return (await session.execute(query)).scalar_one_or_none()


async def show_order(event: Message | CallbackQuery, app: App, session: AsyncSession, service_id: int, state: str, page: int, note: str = "") -> bool:
    service = await _load_service(session, service_id)
    if service is None:
        if isinstance(event, CallbackQuery):
            await event.answer(t.ORDER_NOT_FOUND, show_alert=True)
        else:
            await render(event, app, t.ORDER_NOT_FOUND, kb.back_to_home())
        return False
    await session.refresh(service)
    text, markup = await order_screen(app, session, service, state, page)
    await render(event, app, (note + "\n\n" if note else "") + text, markup)
    return True


@router.callback_query(AdminListCB.filter(F.what == "order"))
async def cb_order(call: CallbackQuery, callback_data: AdminListCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_order(call, app, session, callback_data.id, callback_data.f or "all.all.0", callback_data.page)


# ================================================================ manual extension


def _new_expiry(service: Service, days: int, now: datetime) -> datetime:
    base = service.expires_at if service.expires_at and service.expires_at > now else now
    return base + timedelta(days=days)


@router.callback_query(DataCB.filter(F.action == "ext"))
async def cb_extend(call: CallbackQuery, callback_data: DataCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    service = await _load_service(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    await state.set_state(DataStates.extend_days)
    await state.update_data(dc_sid=service.id, dc_state=callback_data.arg, dc_page=callback_data.page)
    await render(
        call, app, t.ASK_DAYS.format(id=service.id, expires=_expires_text(service, app)),
        kb.cancel_to_card(service.id, callback_data.arg, callback_data.page),
    )


@router.message(DataStates.extend_days)
async def msg_extend_days(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    sid, ret, page = int(data["dc_sid"]), str(data.get("dc_state", "")), int(data.get("dc_page", 0))
    from app.utils.text import parse_int

    days = parse_int(message.text)
    if days is None or not 1 <= days <= 3650:
        await render(message, app, t.BAD_DAYS if message.text else common.SEND_TEXT, kb.cancel_to_card(sid, ret, page))
        return
    service = await _load_service(session, sid)
    if service is None:
        await state.clear()
        await render(message, app, t.ORDER_NOT_FOUND, kb.back_to_home())
        return
    new = _new_expiry(service, days, utcnow())
    token = secrets.token_hex(6)
    await state.set_state(DataStates.confirm)
    await state.update_data(dc_op="extend", dc_days=days, dc_token=token)
    on_panel = service.kind == "vpn" and service.vpn is not None and service.vpn.panel_id is not None
    text = t.CONFIRM_EXTEND.format(
        id=service.id, title=esc(service.title), days=days,
        old=jdatetime_str(service.expires_at, app.config.tz) if service.expires_at else t.UNLIMITED,
        new=jdatetime_str(new, app.config.tz), panel_note=t.PANEL_NOTE if on_panel else "",
    )
    await render(message, app, text, kb.confirm(sid, token, ret, page))


async def _apply_extend(app: App, session: AsyncSession, service: Service, days: int) -> str | None:
    """Extend the service; VPN accounts are extended on their panel first. Returns an error text or None."""
    now = utcnow()
    new = _new_expiry(service, days, now)
    account: VpnAccount | None = service.vpn if service.kind == "vpn" else None
    if account is not None and account.panel_id is not None:
        panel = await session.get(Panel, account.panel_id)
        if panel is None:
            return t.EXTEND_PANEL_FAILED.format(error="panel not found")
        try:
            client = panel_client(panel, app)
            await asyncio.wait_for(
                client.renew_user(
                    account.username,
                    data_limit_bytes=gb_to_bytes(account.data_limit_gb) if account.data_limit_gb else None,
                    expire_at=new,
                    reset_usage=False,
                    panel_ref=account.panel_ref,
                ),
                PANEL_TIMEOUT,
            )
        except Exception as exc:  # panel down, user missing, timeout
            logger.warning("Manual extension on panel failed for service %s: %s", service.id, exc)
            return t.EXTEND_PANEL_FAILED.format(error=esc(str(exc) or type(exc).__name__)[:300])
    service.expires_at = new
    if service.status == ServiceStatus.EXPIRED.value:
        service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    return None


# ================================================================ status / note


@router.callback_query(DataCB.filter(F.action == "st"))
async def cb_status(call: CallbackQuery, callback_data: DataCB, app: App, session: AsyncSession) -> None:
    service = await _load_service(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    text = t.STATUS_SCREEN.format(id=service.id, status=common.SERVICE_STATUS.get(service.status, esc(service.status)))
    await render(call, app, text, kb.statuses(service.id, service.status, callback_data.arg, callback_data.page))


@router.callback_query(DataCB.filter(F.action == "sts"))
async def cb_status_set(call: CallbackQuery, callback_data: DataCB, app: App, session: AsyncSession) -> None:
    new_status, _, ret = callback_data.arg.partition("~")
    if new_status not in {s.value for s in ServiceStatus}:
        await call.answer(common.ERROR, show_alert=True)
        return
    service = await _load_service(session, callback_data.id, lock=True)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    if service.status == new_status:
        await call.answer(t.STATUS_SAME)
        return
    service.status = new_status
    await session.flush()
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.STATUS_CHANGED.format(status=_status_short(new_status)))
    await show_order(call, app, session, service.id, ret, callback_data.page)


# ================================================================ delete an order


async def _panel_account(session: AsyncSession, service: Service) -> tuple[VpnAccount, Panel] | None:
    """The live panel account behind a VPN order, if it still has one."""
    if service.kind != "vpn":
        return None
    account = await session.get(VpnAccount, service.id)
    if account is None or not account.panel_id:
        return None
    panel = await session.get(Panel, account.panel_id)
    return (account, panel) if panel is not None else None


@router.callback_query(DataCB.filter(F.action == "del"))
async def cb_delete(call: CallbackQuery, callback_data: DataCB, app: App, session: AsyncSession) -> None:
    service = await _load_service(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    on_panel = await _panel_account(session, service)
    panel_note = ""
    if on_panel is not None:
        account, panel = on_panel
        panel_note = t.DELETE_PANEL_NOTE.format(panel=esc(panel.name), username=esc(account.username))
    text = t.DELETE_SCREEN.format(
        id=service.id,
        title=esc(service.title),
        user_id=service.user_id,
        status=common.SERVICE_STATUS.get(service.status, esc(service.status)),
        panel_note=panel_note,
    )
    await render(call, app, text, kb.delete_order(service.id, callback_data.arg, callback_data.page, on_panel=on_panel is not None))


@router.callback_query(DataCB.filter(F.action == "delok"))
async def cb_delete_confirm(
    call: CallbackQuery, callback_data: DataCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    scope, _, ret = callback_data.arg.partition("~")
    service = await _load_service(session, callback_data.id, lock=True)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    service_id = service.id
    panel_error = ""
    if scope == "panel":
        found = await _panel_account(session, service)
        if found is not None:
            account, panel = found
            try:
                client = panel_client(panel, app)
                await client.delete_user(account.username, account.panel_ref)
            except Exception as exc:  # panel down, user already gone, timeout
                logger.warning("Deleting order %s from panel %s failed: %s", service_id, panel.id, exc)
                panel_error = esc(str(exc) or type(exc).__name__)[:300]
    # Issue the delete as a statement rather than session.delete(): the cascade lives in the
    # database (ON DELETE CASCADE for the per-kind rows, SET NULL for invoices), and the ORM, which
    # has no cascade configured on these relationships, would instead try to blank out the child
    # rows' primary keys and fail. Invoices keep their history and only lose the link, so the
    # user's payments still add up.
    session.expunge(service)
    await session.execute(sa_delete(Service).where(Service.id == service_id))
    await session.commit()
    if panel_error:
        note = t.DELETE_PANEL_FAILED.format(id=service_id, error=panel_error)
    elif scope == "panel":
        note = t.DELETED_WITH_PANEL.format(id=service_id)
    else:
        note = t.DELETED.format(id=service_id)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.DELETED.format(id=service_id))
    # The order's own card is gone, so go back to the list the admin opened it from and show the
    # result there. `ret` is the card's return state ("kind.status.uid").
    await render(call, app, note, kb.back_to_list(ret, callback_data.page))


@router.callback_query(DataCB.filter(F.action == "note"))
async def cb_note(call: CallbackQuery, callback_data: DataCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    service = await _load_service(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    await state.set_state(DataStates.note)
    await state.update_data(dc_sid=service.id, dc_state=callback_data.arg, dc_page=callback_data.page)
    await render(
        call, app, t.ASK_NOTE.format(id=service.id, note=esc(service.admin_note) if service.admin_note else t.NONE),
        kb.cancel_to_card(service.id, callback_data.arg, callback_data.page, delete_note=bool(service.admin_note)),
    )


@router.message(DataStates.note)
async def msg_note(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    sid, ret, page = int(data["dc_sid"]), str(data.get("dc_state", "")), int(data.get("dc_page", 0))
    text = (message.text or "").strip()
    if not text:
        await render(message, app, common.SEND_TEXT, kb.cancel_to_card(sid, ret, page))
        return
    if len(text) > 1000:
        await render(message, app, t.NOTE_TOO_LONG, kb.cancel_to_card(sid, ret, page))
        return
    token = secrets.token_hex(6)
    await state.set_state(DataStates.confirm)
    await state.update_data(dc_op="note", dc_note=text, dc_token=token)
    await render(message, app, t.CONFIRM_NOTE.format(id=sid, note=esc(text)), kb.confirm(sid, token, ret, page))


@router.callback_query(DataCB.filter(F.action == "notedel"))
async def cb_note_delete(call: CallbackQuery, callback_data: DataCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    service = await _load_service(session, callback_data.id, lock=True)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    service.admin_note = None
    await session.flush()
    await show_order(call, app, session, service.id, callback_data.arg, callback_data.page, t.NOTE_DELETED)


@router.message(DataStates.confirm)
async def msg_while_confirming(message: Message) -> None:
    await message.answer(common.UNKNOWN_INPUT)


@router.callback_query(DataCB.filter(F.action == "ok"))
async def cb_confirm(call: CallbackQuery, callback_data: DataCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    if (
        await state.get_state() != DataStates.confirm.state
        or data.get("dc_token") != callback_data.arg
        or int(data.get("dc_sid", 0)) != callback_data.id
    ):
        await call.answer(common.EXPIRED_BUTTON, show_alert=True)
        return
    await state.clear()  # one click only
    ret, page = str(data.get("dc_state", "")), int(data.get("dc_page", 0))
    service = await _load_service(session, callback_data.id, lock=True)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    if data.get("dc_op") == "extend":
        error = await _apply_extend(app, session, service, int(data["dc_days"]))
        if error:
            await session.rollback()
            await render(call, app, error, kb.back_to_card(callback_data.id, ret, page))
            return
        await session.flush()
        note = t.EXTENDED.format(id=service.id, date=jdatetime_str(service.expires_at, app.config.tz))
    else:
        service.admin_note = str(data.get("dc_note", ""))[:1000]
        await session.flush()
        note = t.NOTE_SAVED
    await show_order(call, app, session, service.id, ret, page, note)


# ================================================================ global search


@dataclass
class SearchHit:
    line: str
    button: InlineKeyboardButton


def _order_hit(service: Service) -> SearchHit:
    status = _status_short(service.status)
    return SearchHit(
        t.RESULT_ORDER.format(icon=_kind_icon(service.kind), id=service.id, title=esc(fit(service.title, 40)), status=status),
        blue(t.BTN_RESULT_ORDER.format(id=service.id, kind=t.KIND_NAMES.get(service.kind, service.kind), status=status),
             AdminListCB(what="order", id=service.id)),
    )


def _user_hit(user: User) -> list[SearchHit]:
    name = user.full_name or (f"@{user.username}" if user.username else str(user.id))
    return [
        SearchHit(
            t.RESULT_USER.format(name=_user_name(user), user_id=f"<code>{user.id}</code>"),
            blue(t.BTN_RESULT_USER.format(name=fit(name, 26)), AdminListCB(what="user", id=user.id)),
        ),
        SearchHit("", blue(fit(f"{t.BTN_USER_ORDERS} · {user.id}", 32), AdminListCB(what="orders", id=user.id))),
    ]


async def search(session: AsyncSession, raw: str) -> list[SearchHit]:
    """Detect what the admin typed and collect matching invoices, users and orders."""
    query = to_en_digits(raw.strip())
    lowered = query.lower()
    hits: list[SearchHit] = []
    seen_users: set[int] = set()
    seen_services: set[int] = set()

    def add_services(services: Any) -> None:
        for service in services:
            if service.id not in seen_services:
                seen_services.add(service.id)
                hits.append(_order_hit(service))

    def add_user(user: User | None) -> None:
        if user is not None and user.id not in seen_users:
            seen_users.add(user.id)
            hits.extend(_user_hit(user))

    # TXN code (also a bare 10-hex code)
    code = normalize_txn(query) if (lowered.startswith("txn") or re.fullmatch(r"[0-9a-f]{10}", lowered)) else None
    if code:
        invoice = (await session.execute(select(Invoice).where(Invoice.code == code))).scalar_one_or_none()
        if invoice is not None:
            status = t.INVOICE_STATUS.get(invoice.status, invoice.status)
            hits.append(
                SearchHit(
                    t.RESULT_INVOICE.format(code=f"<code>{esc(invoice.code)}</code>", amount=money(invoice.amount), status=status),
                    blue(t.BTN_RESULT_INVOICE.format(code=invoice.code), AdminListCB(what="invoice", id=invoice.id)),
                )
            )
            add_user(await session.get(User, invoice.user_id))
            if invoice.service_id:
                add_services([s for s in [await session.get(Service, invoice.service_id)] if s])

    # numeric: user id and/or order number
    number = query.lstrip("#")
    if number.isdigit() and len(number) <= 18:
        value = int(number)
        if not query.startswith("#"):
            add_user(await session.get(User, value))
        service = await session.get(Service, value)
        if service is not None:
            add_services([service])

    # IP address -> VPS
    with contextlib.suppress(ValueError):
        ip = ipaddress.ip_address(query.strip("[]"))
        add_services(
            (
                await session.execute(
                    select(Service).join(VpsServer, VpsServer.service_id == Service.id)
                    .where(func.lower(VpsServer.ip_address) == str(ip).lower())
                    .order_by(Service.id.desc()).limit(SEARCH_LIMIT)
                )
            ).scalars().all()
        )

    # domain name -> domain orders
    domain = lowered.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/.")
    if _DOMAIN_RE.match(domain):
        add_services(
            (
                await session.execute(
                    select(Service).join(DomainOrder, DomainOrder.service_id == Service.id)
                    .where(func.lower(DomainOrder.domain) == domain)
                    .order_by(Service.id.desc()).limit(SEARCH_LIMIT)
                )
            ).scalars().all()
        )

    # @username -> user; a bare word may be a Telegram username or a VPN username
    match = _USERNAME_RE.match(query)
    if match:
        add_user(
            (
                await session.execute(select(User).where(func.lower(User.username) == match.group(1).lower()).limit(1))
            ).scalar_one_or_none()
        )
    if not query.startswith("@") and _WORD_RE.match(query) and not number.isdigit():
        vpn = (
            await session.execute(
                select(Service).join(VpnAccount, VpnAccount.service_id == Service.id)
                .where(func.lower(VpnAccount.username) == lowered)
                .order_by(Service.id.desc()).limit(SEARCH_LIMIT)
            )
        ).scalars().all()
        if not vpn and len(lowered) >= 3:
            pattern = "%" + lowered.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            vpn = (
                await session.execute(
                    select(Service).join(VpnAccount, VpnAccount.service_id == Service.id)
                    .where(func.lower(VpnAccount.username).like(pattern, escape="\\"))
                    .order_by(Service.id.desc()).limit(SEARCH_LIMIT)
                )
            ).scalars().all()
        add_services(vpn)

    # free text (e.g. a Persian name) -> users by name
    if not hits and len(query) >= 3 and not number.isdigit():
        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        users = (
            await session.execute(
                select(User).where(or_(User.full_name.ilike(pattern, escape="\\"), User.username.ilike(pattern, escape="\\")))
                .order_by(User.id).limit(5)
            )
        ).scalars().all()
        for user in users:
            add_user(user)
    return hits


@router.callback_query(DataCB.filter(F.action == "search"))
async def cb_search(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(DataStates.search)
    await render(call, app, t.ASK_SEARCH, kb.search_cancel())


@router.message(DataStates.search)
async def msg_search(message: Message, app: App, session: AsyncSession) -> None:
    if not message.text:
        await render(message, app, common.SEND_TEXT, kb.search_cancel())
        return
    query = message.text.strip()
    if len(query) > 100:
        await render(message, app, t.SEARCH_TOO_LONG, kb.search_cancel())
        return
    hits = await search(session, query)
    if not hits:
        await render(message, app, t.SEARCH_NONE.format(query=esc(query)), kb.search_cancel())
        return
    shown = hits[: SEARCH_LIMIT * 2]
    lines = "\n".join(h.line for h in shown if h.line) + (t.RESULTS_MORE if len(hits) > len(shown) else "")
    await render(message, app, t.SEARCH_RESULTS.format(query=esc(query), lines=lines), kb.search_results([h.button for h in shown]))


# ================================================================ exports


@router.callback_query(DataCB.filter(F.action == "exp"))
async def cb_export(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await render(call, app, t.EXPORT, kb.export_datasets())


@router.callback_query(DataCB.filter(F.action == "expd"))
async def cb_export_dataset(call: CallbackQuery, callback_data: DataCB, app: App) -> None:
    if callback_data.arg not in exporter.DATASETS:
        await call.answer(common.ERROR, show_alert=True)
        return
    await render(call, app, t.EXPORT_PERIOD.format(dataset=t.DATASET_NAMES[callback_data.arg]), kb.export_periods(callback_data.arg))


@router.callback_query(DataCB.filter(F.action == "expp"))
async def cb_export_run(call: CallbackQuery, callback_data: DataCB, app: App, bot: Bot, session: AsyncSession) -> None:
    dataset, _, period = callback_data.arg.partition(".")
    if dataset not in exporter.DATASETS or period not in exporter.PERIODS:
        await call.answer(common.ERROR, show_alert=True)
        return
    admin_id = call.from_user.id
    lock = EXPORT_LOCK_KEY.format(admin_id=admin_id)
    try:
        locked = bool(await app.redis.set(lock, 1, nx=True, ex=600))
    except Exception:
        locked = True
    if not locked:
        await call.answer(t.EXPORT_BUSY, show_alert=True)
        return
    await session.commit()
    name, period_name = t.DATASET_NAMES[dataset], t.PERIOD_NAMES[period]
    progress = await render(call, app, t.EXPORT_PROGRESS, kb.back_to_home())
    folder = Path(tempfile.mkdtemp(prefix="vipbot-export-"))
    try:
        try:
            result = await exporter.export_csv(app, dataset, period, folder)
        except Exception:
            logger.exception("Export %s/%s failed", dataset, period)
            await render(call, app, t.EXPORT_FAILED, kb.back_to_home())
            return
        if not result.files:
            await render(call, app, t.EXPORT_EMPTY.format(dataset=name), kb.export_periods(dataset))
            return
        with contextlib.suppress(TelegramAPIError):
            await bot.delete_message(admin_id, progress.message_id)
        total = len(result.files)
        failed = False
        for index, file in enumerate(result.files, start=1):
            if file.path.stat().st_size > 50 * 1024 * 1024 and not app.config.telegram_api_url:
                failed = True
                continue
            caption = t.EXPORT_CAPTION.format(
                dataset=name, period=period_name, rows=num(file.rows),
                part=t.EXPORT_PART.format(n=index, total=total) if total > 1 else "",
            )
            try:
                await bot.send_document(admin_id, FSInputFile(file.path, filename=file.path.name), caption=caption, request_timeout=600)
            except TelegramAPIError as exc:
                logger.warning("Could not send export file: %s", exc)
                failed = True
        text = t.EXPORT_DONE.format(dataset=name, period=period_name, rows=num(result.rows), files=total)
        if failed:
            text += "\n\n" + t.EXPORT_TOO_BIG
        message = await bot.send_message(admin_id, text, reply_markup=kb.export_datasets())
        await remember_screen(app, admin_id, message.message_id)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        with contextlib.suppress(Exception):
            await app.redis.delete(lock)
