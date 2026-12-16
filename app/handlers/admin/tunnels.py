"""Admin Iran <-> Kharej Tunnel Management & Live Installer («تانل بک‌پک»).

Provides a complete terminal-free workflow inside Telegram:
- Smart role ordering (e.g. BackPack Reverse: Iran server first -> Kharej server automatically)
- Interactive step-by-step wizard for Iran SSH, transport, tunnel port, forwarded ports, and token
- Live log streaming, TCP ping & status monitoring, port editing, restart, toggle, and deletion
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.core.context import App
from app.keyboards.admin_vpn import AvPanelCB
from app.filters import IsAdmin, IsPrivate
from app.services import tunnel_manager as tm
from app.services import updater
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

router = Router(name="admin.tunnels")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())


class TnCB(CallbackData, prefix="tn"):
    action: str  # home | view | add | transport | run | edit_ports | restart | stop | start | ping | del | del_ok | poll
    arg: str = ""


class TnForm(StatesGroup):
    name = State()
    iran_host = State()
    iran_ssh_port = State()
    iran_user = State()
    iran_pass = State()
    tunnel_port = State()
    forward_ports = State()
    token = State()
    edit_ports = State()


def _require_linux(app: App) -> str | None:
    if not tm.is_supported_env(app):
        return (
            "⛔️ <b>راه‌اندازی خودکار تانل فقط روی سرور لینوکس قابل اجراست</b>\n\n"
            "برای نصب و مدیریت مستقیم تانل روی سرور ایران ⇄ خارج، ربات باید روی سرور لینوکس اجرا شود."
        )
    if not updater.agent_installed(app):
        return (
            "⚠️ <b>سرویس ایجنت لینوکس (SpeediT) فعال نیست</b>\n\n"
            "یک‌بار در ترمینال سرور دستور زیر را اجرا کنید:\n<code>sudo SpeediT agent setup</code>"
        )
    return None


async def show_tunnels_home(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    tunnels = await tm.get_tunnels(app)
    kb = Kb()
    if tunnels:
        lines = ["🚇 <b>مدیریت تانل‌های سرور (ایران ⇄ خارج)</b>\n"]
        for item in tunnels:
            name = str(item.get("name") or "")
            host = str(item.get("iran_host") or "")
            tport = int(item.get("tunnel_port") or 7070)
            ping = await tm.measure_tcp_ping(host, tport, timeout=1.5) if host else None
            ping_str = f"{ping} ms" if ping is not None else "عدم پاسخ"
            em = "🟢" if ping is not None else "🟡"
            lines.append(
                f"{em} <b>{esc(name)}</b> · <code>{esc(host)}:{tport}</code> · "
                f"پینگ: <b>{ping_str}</b>"
            )
            kb.row(blue(fit(f"{em} {name} ({host})", 28), TnCB(action="view", arg=name)))
        text = "\n".join(lines)
    else:
        text = (
            "🚇 <b>مدیریت تانل‌های سرور (ایران ⇄ خارج)</b>\n\n"
            "هنوز هیچ تانلی ثبت نشده است.\n"
            "با زدن دکمه <b>«➕ نصب تانل»</b> می‌توانید تانل مورد نظر خود را انتخاب و به‌صورت کاملاً لایو راه‌اندازی کنید 👇"
        )
    if note:
        text = f"{note}\n\n{text}"

    kb.row(
        green("➕ نصب تانل", TnCB(action="catalog")),
        blue("🔄 بروزرسانی", TnCB(action="home")),
    )
    kb.back(AvPanelCB(action="list"), "بازگشت به پنل‌ها 🔙")
    await render(event, app, text, kb.markup())


@router.callback_query(TnCB.filter(F.action == "catalog"))
async def cb_tn_catalog(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    kb = Kb()
    for idx, (key, meta) in enumerate(tm.TUNNEL_CATALOG.items(), 1):
        kb.row(green(f"{idx}. {meta['title']}", TnCB(action="add", arg=key)))
    kb.back(TnCB(action="home"))
    await render(
        call,
        app,
        "➕ <b>نصب تانل</b>\n\n"
        "هسته تانل مورد نظر را به ترتیب انتخاب کنید تا ربات مراحل را به‌صورت خودکار و لایو انجام دهد:",
        kb.markup(),
    )


@router.callback_query(TnCB.filter(F.action == "home"))
async def cb_tn_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_tunnels_home(call, app)


async def show_tunnel_detail(event: CallbackQuery | Message, app: App, name: str, note: str = "") -> None:
    item = await tm.get_tunnel(app, name)
    if item is None:
        await show_tunnels_home(event, app, "❗️ تانل مورد نظر یافت نشد.")
        return
    host = str(item.get("iran_host") or "")
    tport = int(item.get("tunnel_port") or 7070)
    fports = ", ".join(str(p) for p in (item.get("forward_ports") or []))
    ping = await tm.measure_tcp_ping(host, tport, timeout=2.0) if host else None
    ping_str = f"🟢 {ping} ms" if ping is not None else "🔴 عدم پاسخ"
    iran_st = str(item.get("iran_status") or "نامشخص")
    kharej_st = str(item.get("kharej_status") or "نامشخص")
    ttype = str(item.get("tunnel_type") or "backpack")
    core_label = tm.TUNNEL_CATALOG.get(ttype, {}).get("title", ttype)
    extra_line = f"• جهت/پروفایل: <code>{esc(str(item.get('mode') or 'reverse'))} · {esc(str(item.get('profile') or 'ultraspeed'))}</code>\n" if ttype == "kariz" else ""

    text = (
        f"🚇 <b>مدیریت تانل: {esc(name)}</b>\n\n"
        f"• هسته: <b>{esc(core_label)}</b>\n"
        f"{extra_line}"
        f"• سرور ایران: <code>{esc(host)}:{tport}</code>\n"
        f"• ترنسپورت: <code>{esc(str(item.get('transport') or 'tcpmux'))}</code>\n"
        f"• پورت‌های فوروارد: <code>{esc(fports or '—')}</code>\n"
        f"• توکن محرمانه: <code>{esc(str(item.get('token') or '—')[:12])}…</code>\n"
        f"• وضعیت ایران: <b>{esc(iran_st)}</b> · وضعیت خارج: <b>{esc(kharej_st)}</b>\n"
        f"• پینگ زنده به پورت تانل: <b>{ping_str}</b>"
    )
    if note:
        text = f"{note}\n\n{text}"

    kb = (
        Kb()
        .row(
            blue("✏️ ویرایش پورت‌ها", TnCB(action="edit_ports", arg=name)),
            blue("📡 تست پینگ زنده", TnCB(action="ping", arg=name)),
        )
        .row(
            green("🧪 تست همه ترنسپورت‌ها", TnCB(action="test_all", arg=name)),
            blue("🔄 آپدیت از گیتهاب", TnCB(action="update_bp", arg=name)),
        )
        .row(
            green("🔄 ری‌استارت تانل", TnCB(action="restart", arg=name)),
            blue("🟢 روشن کردن", TnCB(action="start", arg=name)),
        )
        .row(
            red("⏸ متوقف کردن", TnCB(action="stop", arg=name)),
            red("🗑 حذف تانل", TnCB(action="del", arg=name)),
        )
        .back(TnCB(action="home"))
        .markup()
    )
    await render(event, app, text, kb)


@router.callback_query(TnCB.filter(F.action == "view"))
async def cb_tn_view(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_tunnel_detail(call, app, callback_data.arg)


@router.callback_query(TnCB.filter(F.action == "ping"))
async def cb_tn_ping(call: CallbackQuery, callback_data: TnCB, app: App) -> None:
    item = await tm.get_tunnel(app, callback_data.arg)
    if item is None:
        return
    ping = await tm.measure_tcp_ping(str(item.get("iran_host") or ""), int(item.get("tunnel_port") or 7070), timeout=3.0)
    msg = f"📡 پینگ زنده: {ping} ms" if ping is not None else "🔴 پورت تانل در دسترس نیست (Timeout)"
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(msg, show_alert=True)
    await show_tunnel_detail(call, app, callback_data.arg, msg)


# ================================================================ BackPack Install Wizard


@router.callback_query(TnCB.filter(F.action == "add"))
async def cb_tn_add(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    err = _require_linux(app)
    if err:
        await render(call, app, err, Kb().back(TnCB(action="home")).markup())
        return
    ttype = callback_data.arg or "backpack"
    meta = tm.TUNNEL_CATALOG[ttype]
    existing = await tm.get_tunnels(app)
    suggested = f"iran{len(existing) + 1}"
    await state.set_state(TnForm.name)
    await state.update_data(tunnel_type=ttype, order=meta["order"])
    kb = Kb().row(green(f"نام پیشنهادی ({suggested})", TnCB(action="use_name", arg=suggested))).cancel(TnCB(action="home")).markup()
    icon = meta.get("icon") or ("🌊" if ttype == "kariz" else "🎒")
    await render(
        call,
        app,
        f"{icon} <b>راه‌اندازی {esc(meta['title'])} — مرحله ۱ از ۸</b>\n\n"
        "<i>این تانل به‌صورت معکوس (Reverse) کار می‌کند؛ یعنی ربات ابتدا به‌صورت خودکار روی <b>سرور ایران</b> نصب و راه‌اندازی می‌کند و سپس روی <b>سرور خارج</b> متصل می‌شود.</i>\n\n"
        "یک نام انگلیسی برای تانل بفرستید (مثال: <code>iran1</code>):",
        kb,
    )


@router.callback_query(TnForm.name, TnCB.filter(F.action == "use_name"))
async def cb_tn_use_name(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await _after_name(call, state, app, callback_data.arg)


@router.message(TnForm.name, F.text)
async def msg_tn_name(message: Message, state: FSMContext, app: App) -> None:
    name = tm.valid_tunnel_name(message.text or "")
    if not name:
        await render(message, app, "❗️ نام تانل فقط باید شامل حروف انگلیسی، اعداد، `-` یا `_` باشد (۲ تا ۲۴ کاراکتر).")
        return
    await _after_name(message, state, app, name)


async def _after_name(event: CallbackQuery | Message, state: FSMContext, app: App, name: str) -> None:
    await state.update_data(name=name)
    await state.set_state(TnForm.iran_host)
    await render(
        event,
        app,
        "🇮🇷 <b>مرحله ۲ از ۸: آی‌پی یا دامنه سرور ایران</b>\n\n"
        "آی‌پی (IPv4) یا دامنه <b>سرور ایران</b> را بفرستید (مثال: <code>5.160.10.20</code>):",
        Kb().cancel(TnCB(action="home")).markup(),
    )


@router.message(TnForm.iran_host, F.text)
async def msg_tn_iran_host(message: Message, state: FSMContext, app: App) -> None:
    host = (message.text or "").strip().split(":")[0]
    if not host or " " in host or len(host) > 100:
        await render(message, app, "❗️ آی‌پی یا دامنه معتبر وارد کنید.")
        return
    await state.update_data(iran_host=host)
    await state.set_state(TnForm.iran_ssh_port)
    kb = Kb().row(green("پورت پیش‌فرض (22)", TnCB(action="use_ssh_port", arg="22"))).cancel(TnCB(action="home")).markup()
    await render(
        message,
        app,
        "🔌 <b>مرحله ۳ از ۸: پورت SSH سرور ایران</b>\n\n"
        "پورت SSH سرور ایران را بفرستید یا پیش‌فرض <code>22</code> را انتخاب کنید:",
        kb,
    )


@router.callback_query(TnForm.iran_ssh_port, TnCB.filter(F.action == "use_ssh_port"))
async def cb_tn_ssh_port(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await _after_ssh_port(call, state, app, int(callback_data.arg))


@router.message(TnForm.iran_ssh_port, F.text)
async def msg_tn_ssh_port(message: Message, state: FSMContext, app: App) -> None:
    try:
        p = int((message.text or "").strip())
        if not (1 <= p <= 65535):
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ پورت باید بین ۱ تا ۶۵۵۳۵ باشد.")
        return
    await _after_ssh_port(message, state, app, p)


async def _after_ssh_port(event: CallbackQuery | Message, state: FSMContext, app: App, port: int) -> None:
    await state.update_data(iran_ssh_port=port)
    await state.set_state(TnForm.iran_user)
    kb = Kb().row(green("کاربر پیش‌فرض (root)", TnCB(action="use_ssh_user", arg="root"))).cancel(TnCB(action="home")).markup()
    await render(
        event,
        app,
        "👤 <b>مرحله ۴ از ۸: نام کاربری SSH سرور ایران</b>\n\n"
        "نام کاربری SSH سرور ایران را بفرستید (معمولاً <code>root</code>):",
        kb,
    )


@router.callback_query(TnForm.iran_user, TnCB.filter(F.action == "use_ssh_user"))
async def cb_tn_ssh_user(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await _after_ssh_user(call, state, app, callback_data.arg)


@router.message(TnForm.iran_user, F.text)
async def msg_tn_ssh_user(message: Message, state: FSMContext, app: App) -> None:
    u = (message.text or "").strip()
    if not u or " " in u or len(u) > 32:
        await render(message, app, "❗️ نام کاربری معتبر وارد کنید.")
        return
    await _after_ssh_user(message, state, app, u)


async def _after_ssh_user(event: CallbackQuery | Message, state: FSMContext, app: App, user: str) -> None:
    await state.update_data(iran_user=user)
    await state.set_state(TnForm.iran_pass)
    await render(
        event,
        app,
        "🔑 <b>مرحله ۵ از ۸: رمز عبور SSH سرور ایران</b>\n\n"
        "رمز عبور SSH سرور ایران را بفرستید:\n"
        "<i>🔒 پیام شما بلافاصله پس از دریافت از چت حذف و رمز عبور به‌صورت رمزنگاری‌شده ذخیره می‌شود.</i>",
        Kb().cancel(TnCB(action="home")).markup(),
    )


@router.message(TnForm.iran_pass, F.text)
async def msg_tn_ssh_pass(message: Message, state: FSMContext, app: App) -> None:
    pwd = (message.text or "").strip()
    if not pwd:
        await render(message, app, "❗️ رمز عبور خالی نباشد.", delete_user_message=True)
        return
    await state.update_data(iran_pass=pwd)
    data = await state.get_data()
    ttype = str(data.get("tunnel_type") or "backpack")
    if ttype == "kariz":
        kb = (
            Kb()
            .row(
                green("tcpmux (توصیه‌شده)", TnCB(action="transport", arg="tcpmux")),
                blue("tcp", TnCB(action="transport", arg="tcp")),
                blue("ws", TnCB(action="transport", arg="ws")),
            )
            .row(
                blue("wss", TnCB(action="transport", arg="wss")),
                blue("quic", TnCB(action="transport", arg="quic")),
                blue("kcp", TnCB(action="transport", arg="kcp")),
            )
            .cancel(TnCB(action="home"))
            .markup()
        )
        desc = (
            "🚄 <b>مرحله ۶ از ۸: انتخاب ترنسپورت کاریز (Kariz)</b>\n\n"
            "• <code>tcpmux</code>: پایدار و سریع (پیشنهادی)\n"
            "• <code>ws / wss</code>: مناسب CDN و عبور از فیلتر HTTPS\n"
            "• <code>quic / kcp</code>: مناسب مسیرهای پراتلاف روی UDP\n"
            "• <code>tcp</code>: مستقیم بدون مالتی‌پلکس"
        )
    else:
        kb = (
            Kb()
            .row(
                green("tcpmux (توصیه‌شده)", TnCB(action="transport", arg="tcpmux")),
                blue("tcp", TnCB(action="transport", arg="tcp")),
            )
            .row(
                blue("wsmux", TnCB(action="transport", arg="wsmux")),
                blue("wssmux", TnCB(action="transport", arg="wssmux")),
                blue("udp", TnCB(action="transport", arg="udp")),
            )
            .cancel(TnCB(action="home"))
            .markup()
        )
        desc = (
            "🚄 <b>مرحله ۶ از ۸: انتخاب ترنسپورت (Transport)</b>\n\n"
            "• <code>tcpmux</code>: پرسرعت و پایدار برای اکثر شبکه‌ها (پیشنهادی)\n"
            "• <code>wsmux / wssmux</code>: مناسب مسیرهای حساس با WebSocket\n"
            "• <code>tcp / udp</code>: تانل مستقیم بدون مالتی‌پلکس"
        )
    await render(message, app, desc, kb, delete_user_message=True)


@router.callback_query(TnCB.filter(F.action == "transport"))
async def cb_tn_transport(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await state.update_data(transport=callback_data.arg)
    await state.set_state(TnForm.tunnel_port)
    kb = Kb().row(green("پورت پیش‌فرض (7070)", TnCB(action="use_tport", arg="7070"))).cancel(TnCB(action="home")).markup()
    await render(
        call,
        app,
        "🚪 <b>مرحله ۷ از ۸: پورت ارتباطی تانل</b>\n\n"
        "پورتی که سرور خارج به سرور ایران روی آن متصل می‌شود را بفرستید (مثال: <code>7070</code>):",
        kb,
    )


@router.callback_query(TnForm.tunnel_port, TnCB.filter(F.action == "use_tport"))
async def cb_tn_use_tport(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await _after_tport(call, state, app, int(callback_data.arg))


@router.message(TnForm.tunnel_port, F.text)
async def msg_tn_tport(message: Message, state: FSMContext, app: App) -> None:
    try:
        p = int((message.text or "").strip())
        if not (1 <= p <= 65535):
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.")
        return
    await _after_tport(message, state, app, p)


async def _after_tport(event: CallbackQuery | Message, state: FSMContext, app: App, tport: int) -> None:
    await state.update_data(tunnel_port=tport)
    await state.set_state(TnForm.forward_ports)
    kb = Kb().row(green("پورت‌های پیشنهادی (443, 8443)", TnCB(action="use_fports", arg="443,8443"))).cancel(TnCB(action="home")).markup()
    await render(
        event,
        app,
        "🔀 <b>مرحله ۸ از ۸: پورت‌های فوروارد (پورت‌های کانفیگ)</b>\n\n"
        "پورت‌هایی که کاربران به آن‌ها متصل می‌شوند را با کاما یا فاصله بفرستید\n"
        "(مثال: <code>443, 8443, 2053</code> یا نگاشت <code>8080=127.0.0.1:80</code>):",
        kb,
    )


@router.callback_query(TnForm.forward_ports, TnCB.filter(F.action == "use_fports"))
async def cb_tn_use_fports(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    await _show_tn_confirm(call, state, app, tm.parse_forward_ports(callback_data.arg))


@router.message(TnForm.forward_ports, F.text)
async def msg_tn_fports(message: Message, state: FSMContext, app: App) -> None:
    ports = tm.parse_forward_ports(message.text or "")
    if not ports:
        await render(message, app, "❗️ حداقل یک پورت معتبر وارد کنید (مثال: <code>443, 8443</code>).")
        return
    await _show_tn_confirm(message, state, app, ports)


async def _show_tn_confirm(event: CallbackQuery | Message, state: FSMContext, app: App, fports: list[str]) -> None:
    token = tm.generate_token()
    await state.update_data(forward_ports=fports, token=token)
    data = await state.get_data()
    ttype = str(data.get("tunnel_type") or "backpack")
    title = tm.TUNNEL_CATALOG.get(ttype, {}).get("title", ttype)
    text = (
        f"📋 <b>تایید راه‌اندازی تانل {esc(title)}</b>\n\n"
        f"• نام تانل: <code>{esc(str(data['name']))}</code>\n"
        f"• ترتیب هوشمند: <b>ایران ← سپس خارج</b>\n"
        f"• سرور ایران: <code>{esc(str(data['iran_user']))}@{esc(str(data['iran_host']))}:{data['iran_ssh_port']}</code>\n"
        f"• ترنسپورت: <code>{esc(str(data['transport']))}</code>\n"
        f"• پورت تانل: <code>{data['tunnel_port']}</code>\n"
        f"• پورت‌های فوروارد: <code>{esc(', '.join(fports))}</code>\n"
        f"• توکن اختصاصی: <code>{token[:12]}…</code> (تولید خودکار)\n\n"
        f"با زدن دکمه زیر، ربات به‌صورت خودکار به سرور ایران متصل شده، پیش‌نیازها و <b>{esc(title)}</b> را نصب می‌کند و سپس سرور خارج را به آن متصل می‌سازد 👇"
    )
    kb = Kb().row(green("🚀 شروع نصب لایو تانل", TnCB(action="run"))).cancel(TnCB(action="home")).markup()
    await render(event, app, text, kb)


async def _stream_tunnel_progress(call: CallbackQuery, app: App, tunnel_entry: dict[str, Any] | None = None) -> None:
    msg = call.message
    if msg is None:
        return
    last_text = ""
    for _ in range(100):
        st = tm.read_tunnel_op_status(app)
        if st.state == "done":
            if tunnel_entry is not None:
                tunnel_entry["iran_status"] = st.iran_status or "فعال ✅"
                tunnel_entry["kharej_status"] = st.kharej_status or "فعال ✅"
                if st.op == "delete":
                    await tm.delete_tunnel_record(app, str(tunnel_entry.get("name") or ""))
                    await show_tunnels_home(call, app, f"🗑 تانل <code>{esc(st.name)}</code> از ایران، خارج و ربات حذف شد.")
                    return
                await tm.upsert_tunnel(app, tunnel_entry)
            await show_tunnel_detail(
                call,
                app,
                st.name,
                f"✅ <b>عملیات ({esc(st.op)}) روی تانل <code>{esc(st.name)}</code> با موفقیت انجام شد!</b>",
            )
            return

        if st.state == "failed":
            diag = tm.diagnose_tunnel_error(st.error, st.log_tail)
            log_block = f"\n\n<pre>{esc(fit(st.log_tail, 900))}</pre>" if st.log_tail else ""
            text = (
                f"❌ <b>عملیات تانل با خطا متوقف شد</b>\n\n"
                f"🩺 <b>تشخیص هوشمند:</b>\n{esc(diag)}"
                f"{log_block}"
            )
            kb = Kb().row(green("🔄 تلاش مجدد", TnCB(action="run"))).back(TnCB(action="home")).markup()
            with contextlib.suppress(TelegramBadRequest):
                await msg.edit_text(text, reply_markup=kb)
            return

        live_text = (
            f"⏳ <b>در حال اجرای لایو تانل <code>{esc(st.name)}</code>...</b>\n"
            f"📌 مرحله: <b>{esc(st.step or '...')}</b>\n\n"
            f"<pre>{esc(fit(st.log_tail or 'در حال اتصال...', 1200))}</pre>"
        )
        if live_text != last_text:
            last_text = live_text
            with contextlib.suppress(TelegramBadRequest):
                await msg.edit_text(live_text, reply_markup=Kb().row(blue("🔄 بروزرسانی لاگ", TnCB(action="poll"))).markup())
        await asyncio.sleep(3)


@router.callback_query(TnCB.filter(F.action == "run"))
async def cb_tn_run(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if not data.get("iran_host"):
        await call.answer("اطلاعات تانل منقضی شده؛ دوباره شروع کنید.", show_alert=True)
        return
    entry = {
        "name": str(data["name"]),
        "tunnel_type": str(data.get("tunnel_type") or "backpack"),
        "order": str(data.get("order") or "iran_first"),
        "iran_host": str(data["iran_host"]),
        "iran_ssh_port": int(data.get("iran_ssh_port") or 22),
        "iran_user": str(data.get("iran_user") or "root"),
        "iran_pass": str(data["iran_pass"]),
        "tunnel_port": int(data.get("tunnel_port") or 7070),
        "forward_ports": list(data["forward_ports"]),
        "transport": str(data.get("transport") or "tcpmux"),
        "token": str(data["token"]),
    }
    tm.start_tunnel_op(app, "install", entry)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("🚀 نصب تانل شروع شد...")
    await _stream_tunnel_progress(call, app, entry)


@router.callback_query(TnCB.filter(F.action == "poll"))
async def cb_tn_poll(call: CallbackQuery, app: App) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("🔄 بروزرسانی...")
    await _stream_tunnel_progress(call, app)


# ================================================================ Manage existing tunnel


@router.callback_query(TnCB.filter(F.action.in_({"restart", "stop", "start", "test_all", "update_bp"})))
async def cb_tn_ctrl(call: CallbackQuery, callback_data: TnCB, app: App) -> None:
    err = _require_linux(app)
    if err:
        await call.answer("فقط روی لینوکس قابل اجراست.", show_alert=True)
        return
    item = await tm.get_tunnel(app, callback_data.arg)
    if item is None:
        await call.answer("تانل یافت نشد.", show_alert=True)
        return
    tm.start_tunnel_op(app, callback_data.action, item)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("⏳ در حال اجرا...")
    if callback_data.action in ("test_all", "update_bp"):
        await _stream_tunnel_progress(call, app, None)
        return
    await _stream_tunnel_progress(call, app, item)


@router.callback_query(TnCB.filter(F.action == "edit_ports"))
async def cb_tn_edit_ports(call: CallbackQuery, callback_data: TnCB, state: FSMContext, app: App) -> None:
    item = await tm.get_tunnel(app, callback_data.arg)
    if item is None:
        return
    await state.set_state(TnForm.edit_ports)
    await state.update_data(edit_name=callback_data.arg)
    cur = ", ".join(str(p) for p in (item.get("forward_ports") or []))
    await render(
        call,
        app,
        f"✏️ <b>ویرایش پورت‌های فوروارد تانل <code>{esc(callback_data.arg)}</code></b>\n\n"
        f"پورت‌های فعلی: <code>{esc(cur)}</code>\n\n"
        "لیست جدید پورت‌ها را بفرستید (مثال: <code>443, 8443, 2053</code>):",
        Kb().cancel(TnCB(action="view", arg=callback_data.arg)).markup(),
    )


@router.message(TnForm.edit_ports, F.text)
async def msg_tn_edit_ports(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    name = str(data.get("edit_name") or "")
    ports = tm.parse_forward_ports(message.text or "")
    if not ports:
        await render(message, app, "❗️ حداقل یک پورت معتبر وارد کنید (مثال: <code>443, 8443</code>).")
        return
    await state.clear()
    item = await tm.get_tunnel(app, name)
    if item is None:
        return
    item["forward_ports"] = ports
    await tm.upsert_tunnel(app, item)
    tm.start_tunnel_op(app, "edit_ports", item)
    await show_tunnel_detail(
        message,
        app,
        name,
        f"⏳ در حال اعمال پورت‌های جدید (<code>{esc(', '.join(ports))}</code>) و ری‌استارت سرویس تانل...",
    )


@router.callback_query(TnCB.filter(F.action == "del"))
async def cb_tn_del_ask(call: CallbackQuery, callback_data: TnCB, app: App) -> None:
    kb = (
        Kb()
        .row(
            red("🗑 بله، حذف شود", TnCB(action="del_ok", arg=callback_data.arg)),
            blue("انصراف", TnCB(action="view", arg=callback_data.arg)),
        )
        .markup()
    )
    await render(call, app, f"⚠️ آیا تانل <code>{esc(callback_data.arg)}</code> از هر دو سرور ایران و خارج حذف شود؟", kb)


@router.callback_query(TnCB.filter(F.action == "del_ok"))
async def cb_tn_del_ok(call: CallbackQuery, callback_data: TnCB, app: App) -> None:
    item = await tm.get_tunnel(app, callback_data.arg)
    if item is None:
        await show_tunnels_home(call, app)
        return
    if tm.is_supported_env(app) and updater.agent_installed(app):
        tm.start_tunnel_op(app, "delete", item)
        with contextlib.suppress(TelegramBadRequest):
            await call.answer("🗑 در حال حذف تانل...")
        await _stream_tunnel_progress(call, app, item)
        return
    await tm.delete_tunnel_record(app, callback_data.arg)
    await show_tunnels_home(call, app, "🗑 رکورد تانل از ربات حذف شد.")
