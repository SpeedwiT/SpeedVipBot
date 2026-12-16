"""Full live VPN Panel Management («مدیریت کل پنل»).

Gives admins complete control over any registered panel (Marzban, Pasarguard, 3x-ui/Sanaei,
Nova-X, HMPanel) directly from Telegram:
- Live CPU / RAM / Disk / Uptime / Core / Traffic / Online users status
- Full Inbound CRUD (list, add, edit remark/port/status, delete)
- Full Panel User CRUD (list, search, add, enable/disable, renew, reset traffic, delete)
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Panel
from app.filters import IsAdmin, IsPrivate
from app.keyboards.admin_vpn import AvPanelCB
from app.services import panels
from app.services.panels.base import NotSupported, PanelError, VpnUserSpec
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

router = Router(name="admin.panel_manage")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

GIB = 1024**3
USERS_PAGE = 10


class PmCB(CallbackData, prefix="pm"):
    action: str
    panel_id: int
    arg: str = ""
    page: int = 0


class PmUserPickCB(CallbackData, prefix="pmu"):
    action: str  # view | enable | disable | renew30 | renew_custom | reset | del | del_ok
    panel_id: int
    uref: str


_USER_REF_CACHE: dict[str, str] = {}


def _uref(username: str) -> str:
    import hashlib

    key = hashlib.sha1(username.encode("utf-8")).hexdigest()[:10]
    _USER_REF_CACHE[key] = username
    if len(_USER_REF_CACHE) > 5000:
        _USER_REF_CACHE.clear()
        _USER_REF_CACHE[key] = username
    return key


def _resolve_uref(uref: str) -> str:
    return _USER_REF_CACHE.get(uref, uref)


async def _uref_save_many(app: App, usernames: list[str]) -> dict[str, str]:
    mapping = {u: _uref(u) for u in usernames}
    if mapping and getattr(app, "redis", None) is not None:
        with contextlib.suppress(Exception):
            for uname, key in mapping.items():
                await app.redis.set(f"pm:uref:{key}", uname, ex=7 * 86400)
    return mapping


async def _resolve_uref_async(app: App, uref: str) -> str:
    cached = _USER_REF_CACHE.get(uref)
    if cached:
        return cached
    if getattr(app, "redis", None) is not None:
        with contextlib.suppress(Exception):
            raw = await app.redis.get(f"pm:uref:{uref}")
            if raw:
                val = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                _USER_REF_CACHE[uref] = val
                return val
    return uref


class PmInboundForm(StatesGroup):
    protocol = State()
    network = State()
    security = State()
    port = State()
    remark = State()
    edit_remark = State()
    edit_port = State()


class PmUserForm(StatesGroup):
    search = State()
    add_proto = State()
    add_username = State()
    add_gb = State()
    add_days = State()
    renew_custom = State()


def _fmt_bytes(val: int | None) -> str:
    if val is None:
        return "—"
    if val >= GIB:
        return f"{val / GIB:.2f} GB"
    return f"{val / (1024**2):.1f} MB"


def _fmt_uptime(secs: int | None) -> str:
    if not secs or secs <= 0:
        return "—"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h"
    return f"{hours}h {mins}m"


async def show_panel_manage(
    event: CallbackQuery | Message, app: App, session: AsyncSession, panel_id: int, note: str = ""
) -> None:
    panel = await session.get(Panel, panel_id)
    if panel is None:
        if isinstance(event, CallbackQuery):
            await event.answer("پنل یافت نشد.", show_alert=True)
        return

    status_block = ""
    try:
        client = panels.get_client(panel, app)
        st = await client.system_status()
        cpu = f"{st.cpu_percent:.1f}%" if st.cpu_percent is not None else "—"
        if st.cpu_cores:
            cpu = f"{cpu} ({st.cpu_cores} Core)"
        ram = f"{_fmt_bytes(st.mem_used)} / {_fmt_bytes(st.mem_total)}" if st.mem_total else "—"
        disk = f"{_fmt_bytes(st.disk_used)} / {_fmt_bytes(st.disk_total)}" if st.disk_total else "—"
        core = "✅ فعال" if st.core_running else ("❌ متوقف" if st.core_running is False else "—")
        users_line = f"کل: {st.users_total or 0} · فعال: {st.users_active or 0}"
        if st.users_online is not None:
            users_line += f" · آنلاین: {st.users_online}"
        traffic_line = f"⬆️ {_fmt_bytes(st.traffic_up)} · ⬇️ {_fmt_bytes(st.traffic_down)}"
        status_block = (
            "<table>"
            f"<tr><th>🧩 نسخه هسته</th><td>{esc(st.version or '—')} ({core})</td></tr>"
            f"<tr><th>🖥 پردازنده (CPU)</th><td>{esc(cpu)}</td></tr>"
            f"<tr><th>🧠 حافظه (RAM)</th><td>{esc(ram)}</td></tr>"
            f"<tr><th>💾 دیسک و آپتایم</th><td>{esc(disk)} · {_fmt_uptime(st.uptime_seconds)}</td></tr>"
            f"<tr><th>👥 کاربران پنل</th><td>{esc(users_line)}</td></tr>"
            f"<tr><th>📡 ترافیک کل</th><td>{traffic_line}</td></tr>"
            "</table>"
        )
    except PanelError as exc:
        status_block = f"⚠️ <i>خطا در دریافت وضعیت زنده پنل:</i> <code>{esc(fit(str(exc), 180))}</code>"

    text = (
        f"🎛 <b>مدیریت کل پنل: {esc(panel.name)}</b> (<code>{esc(panel.type)}</code>)\n\n"
        f"{status_block}"
    )
    if note:
        text = f"{note}\n\n{text}"

    kb = (
        Kb()
        .row(
            blue("👥 کاربران پنل", PmCB(action="users", panel_id=panel_id, page=0)),
            green("➕ افزودن کاربر", PmCB(action="u_add", panel_id=panel_id)),
        )
        .row(
            blue("🔌 مدیریت اینباندها", PmCB(action="inbounds", panel_id=panel_id)),
            green("➕ افزودن اینباند", PmCB(action="i_add", panel_id=panel_id)),
        )
        .row(
            blue("🔍 جستجوی کاربر", PmCB(action="u_search", panel_id=panel_id)),
            blue("🔄 بروزرسانی", PmCB(action="home", panel_id=panel_id)),
        )
        .back(AvPanelCB(action="view", id=panel_id), "بازگشت به پنل 🔙")
        .markup()
    )
    await render(event, app, text, kb)


@router.callback_query(PmCB.filter(F.action == "home"))
async def cb_pm_home(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await show_panel_manage(call, app, session, callback_data.panel_id)


# ================================================================ Inbounds


async def _show_inbounds(
    event: CallbackQuery | Message, app: App, session: AsyncSession, panel_id: int, note: str = ""
) -> None:
    panel = await session.get(Panel, panel_id)
    if panel is None:
        return
    kb = Kb()
    try:
        client = panels.get_client(panel, app)
        try:
            inbounds = await client.list_inbounds(include_all=True)
        except TypeError:
            inbounds = await client.list_inbounds()
    except PanelError as exc:
        kb.back(PmCB(action="home", panel_id=panel_id))
        await render(event, app, f"❗️ خطا در دریافت اینباندها:\n<code>{esc(fit(str(exc), 200))}</code>", kb.markup())
        return

    if inbounds:
        lines = [f"🔌 <b>مدیریت اینباندهای پنل {esc(panel.name)}</b> ({len(inbounds)} مورد)\n"]
        for inb in inbounds[:20]:
            proto = (inb.protocol or "—").upper()
            port = f":{inb.port}" if inb.port else ""
            lines.append(f"• <b>#{esc(inb.id)}</b> [{proto}{port}] — {esc(inb.name)}")
            kb.row(
                blue(
                    fit(f"{inb.name} ({proto}{port})", 28),
                    PmCB(action="i_view", panel_id=panel_id, arg=inb.id),
                )
            )
        text = "\n".join(lines)
    else:
        text = f"🔌 <b>اینباندهای پنل {esc(panel.name)}</b>\n\nهیچ اینباندی ثبت نشده است."
    if note:
        text = f"{note}\n\n{text}"
    kb.row(green("➕ افزودن اینباند", PmCB(action="i_add", panel_id=panel_id)), blue("🔄 بروزرسانی", PmCB(action="inbounds", panel_id=panel_id)))
    kb.back(PmCB(action="home", panel_id=panel_id))
    await render(event, app, text, kb.markup())


@router.callback_query(PmCB.filter(F.action == "inbounds"))
async def cb_pm_inbounds(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await _show_inbounds(call, app, session, callback_data.panel_id)


@router.callback_query(PmCB.filter(F.action == "i_view"))
async def cb_pm_inbound_view(
    call: CallbackQuery, callback_data: PmCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    try:
        client = panels.get_client(panel, app)
        try:
            inbounds = await client.list_inbounds(include_all=True)
        except TypeError:
            inbounds = await client.list_inbounds()
        inb = next((x for x in inbounds if x.id == callback_data.arg), None)
    except PanelError as exc:
        await call.answer(fit(str(exc), 150), show_alert=True)
        return
    if inb is None:
        await _show_inbounds(call, app, session, callback_data.panel_id, "❗️ اینباند یافت نشد.")
        return
    text = (
        f"🔌 <b>جزئیات اینباند #{esc(inb.id)}</b>\n\n"
        f"• نام (Remark): <b>{esc(inb.name)}</b>\n"
        f"• پروتکل: <b>{esc((inb.protocol or '—').upper())}</b>\n"
        f"• پورت: <b>{inb.port or '—'}</b>"
    )
    kb = (
        Kb()
        .row(
            blue("✏️ تغییر نام", PmCB(action="i_edit_name", panel_id=panel.id, arg=inb.id)),
            blue("🔌 تغییر پورت", PmCB(action="i_edit_port", panel_id=panel.id, arg=inb.id)),
        )
        .row(
            green("✅ فعال‌سازی", PmCB(action="i_enable", panel_id=panel.id, arg=inb.id)),
            red("⏸ غیرفعال‌سازی", PmCB(action="i_disable", panel_id=panel.id, arg=inb.id)),
        )
        .row(red("🗑 حذف اینباند", PmCB(action="i_del", panel_id=panel.id, arg=inb.id)))
        .back(PmCB(action="inbounds", panel_id=panel.id))
        .markup()
    )
    await render(call, app, text, kb)


@router.callback_query(PmCB.filter(F.action.in_({"i_enable", "i_disable"})))
async def cb_pm_inbound_toggle(
    call: CallbackQuery, callback_data: PmCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    enable = callback_data.action == "i_enable"
    try:
        client = panels.get_client(panel, app)
        await client.update_inbound(callback_data.arg, enable=enable)
    except NotSupported as exc:
        await call.answer(fit(str(exc), 150), show_alert=True)
        return
    except PanelError as exc:
        await call.answer(f"خطا: {fit(str(exc), 150)}", show_alert=True)
        return
    await _show_inbounds(call, app, session, panel.id, "✅ وضعیت اینباند بروزرسانی شد.")


@router.callback_query(PmCB.filter(F.action == "i_edit_name"))
async def cb_pm_inbound_edit_name(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App
) -> None:
    await state.set_state(PmInboundForm.edit_remark)
    await state.update_data(panel_id=callback_data.panel_id, inbound_id=callback_data.arg)
    await render(
        call,
        app,
        "✏️ نام جدید (Remark) اینباند را ارسال کنید:",
        Kb().cancel(PmCB(action="i_view", panel_id=callback_data.panel_id, arg=callback_data.arg)).markup(),
    )


@router.message(PmInboundForm.edit_remark, F.text)
async def msg_pm_inbound_edit_name(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    iid = str(data["inbound_id"])
    remark = (message.text or "").strip()[:64]
    if not remark:
        await render(message, app, "❗️ نام معتبر ارسال کنید.")
        return
    await state.clear()
    panel = await session.get(Panel, pid)
    if panel is None:
        return
    try:
        await panels.get_client(panel, app).update_inbound(iid, remark=remark)
    except PanelError as exc:
        await _show_inbounds(message, app, session, pid, f"❗️ خطا: {esc(str(exc))}")
        return
    await _show_inbounds(message, app, session, pid, f"✅ نام اینباند به <b>{esc(remark)}</b> تغییر یافت.")


@router.callback_query(PmCB.filter(F.action == "i_edit_port"))
async def cb_pm_inbound_edit_port(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App
) -> None:
    await state.set_state(PmInboundForm.edit_port)
    await state.update_data(panel_id=callback_data.panel_id, inbound_id=callback_data.arg)
    await render(
        call,
        app,
        "🔌 شماره پورت جدید (۱ تا ۶۵۵۳۵) را ارسال کنید:",
        Kb().cancel(PmCB(action="i_view", panel_id=callback_data.panel_id, arg=callback_data.arg)).markup(),
    )


@router.message(PmInboundForm.edit_port, F.text)
async def msg_pm_inbound_edit_port(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    iid = str(data["inbound_id"])
    try:
        port = int((message.text or "").strip())
        if not (1 <= port <= 65535):
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.")
        return
    await state.clear()
    panel = await session.get(Panel, pid)
    if panel is None:
        return
    try:
        await panels.get_client(panel, app).update_inbound(iid, port=port)
    except PanelError as exc:
        await _show_inbounds(message, app, session, pid, f"❗️ خطا: {esc(str(exc))}")
        return
    await _show_inbounds(message, app, session, pid, f"✅ پورت اینباند به <b>{port}</b> تغییر یافت.")


@router.callback_query(PmCB.filter(F.action == "i_del"))
async def cb_pm_inbound_del_ask(call: CallbackQuery, callback_data: PmCB, app: App) -> None:
    kb = (
        Kb()
        .row(
            red("🗑 بله، حذف شود", PmCB(action="i_del_ok", panel_id=callback_data.panel_id, arg=callback_data.arg)),
            blue("انصراف", PmCB(action="i_view", panel_id=callback_data.panel_id, arg=callback_data.arg)),
        )
        .markup()
    )
    await render(call, app, "⚠️ آیا از حذف این اینباند از پنل مطمئن هستید؟", kb)


@router.callback_query(PmCB.filter(F.action == "i_del_ok"))
async def cb_pm_inbound_del_ok(
    call: CallbackQuery, callback_data: PmCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    try:
        await panels.get_client(panel, app).delete_inbound(callback_data.arg)
    except PanelError as exc:
        await _show_inbounds(call, app, session, panel.id, f"❗️ خطا در حذف اینباند: {esc(str(exc))}")
        return
    await _show_inbounds(call, app, session, panel.id, "🗑 اینباند با موفقیت حذف شد.")


@router.callback_query(PmCB.filter(F.action == "i_add"))
async def cb_pm_inbound_add_start(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App
) -> None:
    await state.set_state(PmInboundForm.protocol)
    await state.update_data(panel_id=callback_data.panel_id)
    kb = (
        Kb()
        .row(
            blue("VLESS", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="vless")),
            blue("VMess", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="vmess")),
        )
        .row(
            blue("Trojan", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="trojan")),
            blue("Shadowsocks", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="shadowsocks")),
        )
        .row(
            blue("WireGuard", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="wireguard")),
            blue("OpenVPN", PmCB(action="i_proto", panel_id=callback_data.panel_id, arg="openvpn")),
        )
        .cancel(PmCB(action="inbounds", panel_id=callback_data.panel_id))
        .markup()
    )
    await render(call, app, "➕ <b>افزودن اینباند جدید (مرحله ۱ از ۴)</b>\n\nپروتکل را انتخاب کنید:", kb)


@router.callback_query(PmInboundForm.protocol, PmCB.filter(F.action == "i_proto"))
async def cb_pm_inbound_proto(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App
) -> None:
    await state.update_data(protocol=callback_data.arg)
    await state.set_state(PmInboundForm.network)
    kb = (
        Kb()
        .row(
            blue("TCP", PmCB(action="i_net", panel_id=callback_data.panel_id, arg="tcp")),
            blue("WebSocket (WS)", PmCB(action="i_net", panel_id=callback_data.panel_id, arg="ws")),
            blue("gRPC", PmCB(action="i_net", panel_id=callback_data.panel_id, arg="grpc")),
        )
        .cancel(PmCB(action="inbounds", panel_id=callback_data.panel_id))
        .markup()
    )
    await render(call, app, "➕ <b>افزودن اینباند جدید (مرحله ۲ از ۴)</b>\n\nنوع انتقال (Network) را انتخاب کنید:", kb)


@router.callback_query(PmInboundForm.network, PmCB.filter(F.action == "i_net"))
async def cb_pm_inbound_net(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App
) -> None:
    await state.update_data(network=callback_data.arg)
    await state.set_state(PmInboundForm.port)
    await render(
        call,
        app,
        "➕ <b>افزودن اینباند جدید (مرحله ۳ از ۴)</b>\n\nشماره پورت (مثال: <code>443</code> یا <code>8443</code>) را بفرستید:",
        Kb().cancel(PmCB(action="inbounds", panel_id=callback_data.panel_id)).markup(),
    )


@router.message(PmInboundForm.port, F.text)
async def msg_pm_inbound_port(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    try:
        port = int((message.text or "").strip())
        if not (1 <= port <= 65535):
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.")
        return
    await state.update_data(port=port)
    await state.set_state(PmInboundForm.remark)
    await render(
        message,
        app,
        "➕ <b>افزودن اینباند جدید (مرحله ۴ از ۴)</b>\n\nیک نام (Remark) برای اینباند بفرستید (مثال: <code>VLESS-VIP</code>):",
        Kb().cancel(PmCB(action="inbounds", panel_id=pid)).markup(),
    )


@router.message(PmInboundForm.remark, F.text)
async def msg_pm_inbound_remark(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    remark = (message.text or "").strip()[:64]
    if not remark:
        await render(message, app, "❗️ نام معتبر وارد کنید.")
        return
    await state.clear()
    panel = await session.get(Panel, pid)
    if panel is None:
        return
    try:
        inb = await panels.get_client(panel, app).create_inbound(
            protocol=str(data["protocol"]),
            port=int(data["port"]),
            remark=remark,
            network=str(data["network"]),
            security="none",
        )
    except PanelError as exc:
        await _show_inbounds(message, app, session, pid, f"❗️ خطا در ساخت اینباند:\n<code>{esc(str(exc))}</code>")
        return
    await _show_inbounds(
        message,
        app,
        session,
        pid,
        f"✅ اینباند <b>{esc(inb.name)}</b> روی پورت <b>{inb.port}</b> ساخته شد.",
    )


# ================================================================ Panel Users


async def _show_panel_users(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    panel_id: int,
    *,
    page: int = 0,
    search: str = "",
    note: str = "",
) -> None:
    panel = await session.get(Panel, panel_id)
    if panel is None:
        return
    kb = Kb()
    offset = max(0, page) * USERS_PAGE
    try:
        client = panels.get_client(panel, app)
        users, total = await client.list_users(offset=offset, limit=USERS_PAGE, search=search)
    except Exception as exc:
        logger.warning("Panel #%s list_users failed: %s", panel_id, exc)
        kb.back(PmCB(action="home", panel_id=panel_id))
        await render(event, app, f"❗️ خطا در دریافت کاربران پنل:\n<code>{esc(fit(str(exc), 200))}</code>", kb.markup())
        return

    if users:
        uref_map = await _uref_save_many(app, [u.username for u in users])
        q_note = f" · جستجو: <code>{esc(search)}</code>" if search else ""
        status_lbl = {"active": "✅ فعال", "disabled": "⏸ غیرفعال", "expired": "⌛️ منقضی", "limited": "🚫 تمام‌شده"}
        rows_html = [
            f"👥 <b>کاربران پنل {esc(panel.name)}</b> (مجموع: {total:,}{q_note})\n",
            "<table>",
            "<tr><th>کاربر</th><th>وضعیت</th><th>مصرف / حجم</th></tr>",
        ]
        user_btns = []
        for u in users:
            em = {"active": "✅", "disabled": "⏸", "expired": "⌛️", "limited": "🚫"}.get(u.status, "•")
            st = status_lbl.get(u.status, esc(u.status))
            used_gb = u.used_bytes / GIB
            lim = f"{u.data_limit_bytes / GIB:.1f}G" if u.data_limit_bytes else "∞"
            rows_html.append(
                f"<tr><td><code>{esc(fit(u.username, 18))}</code></td>"
                f"<td>{st}</td>"
                f"<td>{used_gb:.2f} / {lim}</td></tr>"
            )
            user_btns.append(
                blue(
                    fit(f"{em} {u.username}", 20),
                    PmUserPickCB(action="view", panel_id=panel_id, uref=uref_map[u.username]),
                )
            )
        rows_html.append("</table>")
        kb.rows(user_btns, width=2)
        text = "\n".join(rows_html)
    else:
        text = f"👥 <b>کاربران پنل {esc(panel.name)}</b>\n\nکاربری یافت نشد."

    if note:
        text = f"{note}\n\n{text}"

    safe_search = search.replace(":", " ")[:30]
    nav = []
    if page > 0:
        nav.append(blue("⬅️ قبلی", PmCB(action="users", panel_id=panel_id, arg=safe_search, page=page - 1)))
    if offset + len(users) < total:
        nav.append(blue("بعدی ➡️", PmCB(action="users", panel_id=panel_id, arg=safe_search, page=page + 1)))
    if nav:
        kb.row(*nav)
    kb.row(
        green("➕ افزودن کاربر", PmCB(action="u_add", panel_id=panel_id)),
        blue("🔍 جستجو", PmCB(action="u_search", panel_id=panel_id)),
    )
    kb.back(PmCB(action="home", panel_id=panel_id))
    await render(event, app, text, kb.markup())


@router.callback_query(PmCB.filter(F.action == "users"))
async def cb_pm_users(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await _show_panel_users(call, app, session, callback_data.panel_id, page=callback_data.page, search=callback_data.arg)


@router.callback_query(PmCB.filter(F.action == "u_search"))
async def cb_pm_user_search(call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App) -> None:
    await state.set_state(PmUserForm.search)
    await state.update_data(panel_id=callback_data.panel_id)
    await render(
        call,
        app,
        "🔍 نام کاربری (یا بخشی از آن) را ارسال کنید:",
        Kb().cancel(PmCB(action="users", panel_id=callback_data.panel_id)).markup(),
    )


@router.message(PmUserForm.search, F.text)
async def msg_pm_user_search(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    query = (message.text or "").strip()[:40]
    await state.clear()
    await _show_panel_users(message, app, session, pid, page=0, search=query)


async def _show_panel_user_detail(
    event: CallbackQuery | Message, app: App, session: AsyncSession, panel_id: int, username: str, note: str = ""
) -> None:
    panel = await session.get(Panel, panel_id)
    if panel is None:
        return
    try:
        u = await panels.get_client(panel, app).get_user(username)
    except PanelError as exc:
        await _show_panel_users(event, app, session, panel_id, note=f"❗️ خطا: {esc(str(exc))}")
        return

    lim = f"{u.data_limit_bytes / GIB:.2f} GB" if u.data_limit_bytes else "نامحدود"
    exp = jdatetime_str(u.expire_at, app.config.tz) if u.expire_at else "نامحدود"
    st_lbl = {
        "active": "✅ فعال",
        "disabled": "⏸ غیرفعال",
        "expired": "⌛️ منقضی",
        "limited": "🚫 تمام‌شده",
    }.get(u.status, esc(u.status))
    sub_cell = f"<code>{esc(fit(u.sub_url, 48))}</code>" if u.sub_url else "—"
    text = (
        f"👤 <b>کاربر پنل: <code>{esc(u.username)}</code></b>\n\n"
        "<table>"
        f"<tr><th>📊 وضعیت</th><td>{st_lbl}</td></tr>"
        f"<tr><th>📦 مصرف</th><td>{u.used_bytes / GIB:.2f} GB / {lim}</td></tr>"
        f"<tr><th>⏳ انقضا</th><td>{exp}</td></tr>"
        f"<tr><th>🔗 اشتراک</th><td>{sub_cell}</td></tr>"
        "</table>"
    )
    if note:
        text = f"{note}\n\n{text}"

    kb = Kb()
    if u.sub_url:
        kb.row(blue("📋 کپی لینک اشتراک", copy_text=u.sub_url))
    uref_map = await _uref_save_many(app, [username])
    uref = uref_map[username]
    is_active = u.status == "active"
    kb.row(
        red("⏸ غیرفعال‌سازی", PmUserPickCB(action="disable", panel_id=panel_id, uref=uref))
        if is_active
        else green("✅ فعال‌سازی", PmUserPickCB(action="enable", panel_id=panel_id, uref=uref)),
        green("🔄 تمدید ۳۰ روز", PmUserPickCB(action="renew30", panel_id=panel_id, uref=uref)),
    )
    kb.row(
        blue("✏️ تمدید دلخواه", PmUserPickCB(action="renew_custom", panel_id=panel_id, uref=uref)),
        blue("🧹 ریست ترافیک", PmUserPickCB(action="reset", panel_id=panel_id, uref=uref)),
    )
    kb.row(red("🗑 حذف کاربر", PmUserPickCB(action="del", panel_id=panel_id, uref=uref)))
    kb.back(PmCB(action="users", panel_id=panel_id))
    await render(event, app, text, kb.markup())


@router.callback_query(PmUserPickCB.filter(F.action == "view"))
async def cb_pm_user_view(
    call: CallbackQuery, callback_data: PmUserPickCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    uname = await _resolve_uref_async(app, callback_data.uref)
    await _show_panel_user_detail(call, app, session, callback_data.panel_id, uname)


@router.callback_query(PmUserPickCB.filter(F.action.in_({"enable", "disable"})))
async def cb_pm_user_toggle(
    call: CallbackQuery, callback_data: PmUserPickCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    uname = await _resolve_uref_async(app, callback_data.uref)
    enable = callback_data.action == "enable"
    try:
        await panels.get_client(panel, app).set_user_enabled(uname, enable)
    except PanelError as exc:
        await call.answer(fit(str(exc), 150), show_alert=True)
        return
    await _show_panel_user_detail(
        call, app, session, callback_data.panel_id, uname, "✅ کاربر فعال شد." if enable else "⏸ کاربر غیرفعال شد."
    )


@router.callback_query(PmUserPickCB.filter(F.action == "reset"))
async def cb_pm_user_reset(
    call: CallbackQuery, callback_data: PmUserPickCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    uname = await _resolve_uref_async(app, callback_data.uref)
    try:
        await panels.get_client(panel, app).reset_user_traffic(uname)
    except PanelError as exc:
        await call.answer(fit(str(exc), 150), show_alert=True)
        return
    await _show_panel_user_detail(call, app, session, callback_data.panel_id, uname, "🧹 ترافیک کاربر ریست شد.")


@router.callback_query(PmUserPickCB.filter(F.action == "renew30"))
async def cb_pm_user_renew30(
    call: CallbackQuery, callback_data: PmUserPickCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    uname = await _resolve_uref_async(app, callback_data.uref)
    try:
        client = panels.get_client(panel, app)
        cur = await client.get_user(uname)
        now_dt = datetime.now(timezone.utc)
        base = cur.expire_at if (cur.expire_at and cur.expire_at > now_dt) else now_dt
        await client.renew_user(
            uname,
            data_limit_bytes=cur.data_limit_bytes,
            expire_at=base + timedelta(days=30),
            reset_usage=False,
        )
    except PanelError as exc:
        await call.answer(fit(str(exc), 150), show_alert=True)
        return
    await _show_panel_user_detail(call, app, session, callback_data.panel_id, uname, "✅ ۳۰ روز تمدید شد.")


@router.callback_query(PmUserPickCB.filter(F.action == "renew_custom"))
async def cb_pm_user_renew_custom(
    call: CallbackQuery, callback_data: PmUserPickCB, state: FSMContext, app: App
) -> None:
    uname = await _resolve_uref_async(app, callback_data.uref)
    await state.set_state(PmUserForm.renew_custom)
    await state.update_data(panel_id=callback_data.panel_id, username=uname)
    await render(
        call,
        app,
        "✏️ تعداد روز و حجم (GB) را با فاصله بفرستید (مثال: <code>30 50</code> یا فقط <code>30</code>):",
        Kb().cancel(PmUserPickCB(action="view", panel_id=callback_data.panel_id, uref=callback_data.uref)).markup(),
    )


@router.message(PmUserForm.renew_custom, F.text)
async def msg_pm_user_renew_custom(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    username = str(data["username"])
    parts = (message.text or "").strip().split()
    try:
        days = int(parts[0])
        gb = int(parts[1]) if len(parts) > 1 else None
        if days <= 0 or days > 3650 or (gb is not None and gb < 0):
            raise ValueError
    except (ValueError, IndexError):
        await render(message, app, "❗️ فرمت نامعتبر است. مثال: <code>30 50</code>")
        return
    await state.clear()
    panel = await session.get(Panel, pid)
    if panel is None:
        return
    try:
        client = panels.get_client(panel, app)
        cur = await client.get_user(username)
        now_dt = datetime.now(timezone.utc)
        base = cur.expire_at if (cur.expire_at and cur.expire_at > now_dt) else now_dt
        lim = (gb * GIB if gb > 0 else None) if gb is not None else cur.data_limit_bytes
        await client.renew_user(username, data_limit_bytes=lim, expire_at=base + timedelta(days=days), reset_usage=False)
    except PanelError as exc:
        await _show_panel_user_detail(message, app, session, pid, username, f"❗️ خطا: {esc(str(exc))}")
        return
    await _show_panel_user_detail(message, app, session, pid, username, f"✅ {days} روز تمدید شد.")


@router.callback_query(PmUserPickCB.filter(F.action == "del"))
async def cb_pm_user_del_ask(call: CallbackQuery, callback_data: PmUserPickCB, app: App) -> None:
    uname = await _resolve_uref_async(app, callback_data.uref)
    kb = (
        Kb()
        .row(
            red("🗑 بله، حذف شود", PmUserPickCB(action="del_ok", panel_id=callback_data.panel_id, uref=callback_data.uref)),
            blue("انصراف", PmUserPickCB(action="view", panel_id=callback_data.panel_id, uref=callback_data.uref)),
        )
        .markup()
    )
    await render(call, app, f"⚠️ آیا کاربر <code>{esc(uname)}</code> از پنل حذف شود؟", kb)


@router.callback_query(PmUserPickCB.filter(F.action == "del_ok"))
async def cb_pm_user_del_ok(
    call: CallbackQuery, callback_data: PmUserPickCB, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    uname = await _resolve_uref_async(app, callback_data.uref)
    try:
        await panels.get_client(panel, app).delete_user(uname)
    except PanelError as exc:
        await _show_panel_user_detail(call, app, session, panel.id, uname, f"❗️ خطا: {esc(str(exc))}")
        return
    await _show_panel_users(call, app, session, panel.id, note=f"🗑 کاربر <code>{esc(uname)}</code> حذف شد.")


@router.callback_query(PmCB.filter(F.action == "u_add"))
async def cb_pm_user_add_start(
    call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    panel = await session.get(Panel, callback_data.panel_id)
    if panel is None:
        return
    await state.set_state(PmUserForm.add_proto)
    await state.update_data(panel_id=callback_data.panel_id)
    if panel.type == "nova":
        kb = (
            Kb()
            .row(
                green("V2Ray / Xray", PmCB(action="u_proto", panel_id=panel.id, arg="xray")),
                blue("OpenVPN", PmCB(action="u_proto", panel_id=panel.id, arg="openvpn")),
            )
            .row(blue("WireGuard", PmCB(action="u_proto", panel_id=panel.id, arg="wireguard")))
            .cancel(PmCB(action="home", panel_id=panel.id))
            .markup()
        )
    else:
        kb = (
            Kb()
            .row(
                green("همه پروتکل‌ها", PmCB(action="u_proto", panel_id=panel.id, arg="all")),
                blue("VLESS / V2Ray", PmCB(action="u_proto", panel_id=panel.id, arg="vless")),
            )
            .row(
                blue("VMess", PmCB(action="u_proto", panel_id=panel.id, arg="vmess")),
                blue("Trojan", PmCB(action="u_proto", panel_id=panel.id, arg="trojan")),
            )
            .cancel(PmCB(action="home", panel_id=panel.id))
            .markup()
        )
    await render(call, app, "➕ <b>افزودن کاربر جدید (مرحله ۱ از ۴)</b>\n\nپروتکل کاربر را انتخاب کنید:", kb)


@router.callback_query(PmUserForm.add_proto, PmCB.filter(F.action == "u_proto"))
async def cb_pm_user_add_proto(call: CallbackQuery, callback_data: PmCB, state: FSMContext, app: App) -> None:
    await state.update_data(proto=callback_data.arg)
    await state.set_state(PmUserForm.add_username)
    await render(
        call,
        app,
        "➕ <b>افزودن کاربر جدید (مرحله ۲ از ۴)</b>\n\nنام کاربری را بفرستید (حروف انگلیسی و اعداد):",
        Kb().cancel(PmCB(action="home", panel_id=callback_data.panel_id)).markup(),
    )


@router.message(PmUserForm.add_username, F.text)
async def msg_pm_user_add_username(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    uname = (message.text or "").strip()
    if not uname or len(uname) > 48 or " " in uname:
        await render(message, app, "❗️ نام کاربری معتبر (بدون فاصله، حداکثر ۴۸ کاراکتر) بفرستید.")
        return
    await state.update_data(username=uname)
    await state.set_state(PmUserForm.add_gb)
    await render(
        message,
        app,
        "➕ <b>افزودن کاربر جدید (مرحله ۲ از ۳)</b>\n\nحجم به گیگابایت را بفرستید (<code>0</code> = نامحدود):",
        Kb().cancel(PmCB(action="home", panel_id=pid)).markup(),
    )


@router.message(PmUserForm.add_gb, F.text)
async def msg_pm_user_add_gb(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    try:
        gb = int((message.text or "").strip())
        if gb < 0 or gb > 100000:
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ یک عدد معتبر (۰ یا بیشتر) ارسال کنید.")
        return
    await state.update_data(gb=gb)
    await state.set_state(PmUserForm.add_days)
    await render(
        message,
        app,
        "➕ <b>افزودن کاربر جدید (مرحله ۳ از ۳)</b>\n\nمدت اعتبار به روز را بفرستید (<code>0</code> = نامحدود):",
        Kb().cancel(PmCB(action="home", panel_id=pid)).markup(),
    )


@router.message(PmUserForm.add_days, F.text)
async def msg_pm_user_add_days(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    pid = int(data["panel_id"])
    try:
        days = int((message.text or "").strip())
        if days < 0 or days > 3650:
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ یک عدد معتبر (۰ تا ۳۶۵۰) ارسال کنید.")
        return
    await state.clear()
    panel = await session.get(Panel, pid)
    if panel is None:
        return
    gb = int(data["gb"])
    username = str(data["username"])
    exp = datetime.now(timezone.utc) + timedelta(days=days) if days > 0 else None
    proto = str(data.get("proto") or "all")
    extras = {"nova_delivery": proto} if panel.type == "nova" and proto in ("xray", "openvpn", "wireguard") else {}
    spec = VpnUserSpec(username=username, data_limit_bytes=gb * GIB if gb > 0 else None, expire_at=exp, extras=extras)
    try:
        info = await panels.get_client(panel, app).create_user(spec)
    except PanelError as exc:
        await _show_panel_users(message, app, session, pid, note=f"❗️ خطا در ساخت کاربر:\n<code>{esc(str(exc))}</code>")
        return
    await _show_panel_user_detail(
        message, app, session, pid, info.username, f"✅ کاربر <code>{esc(info.username)}</code> ساخته شد."
    )
