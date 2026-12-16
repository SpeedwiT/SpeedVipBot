"""Interactive Linux-only live VPN panel auto-installer handler.

Guides the admin step-by-step (panel choice -> domain/IP -> port -> DB type -> SSL -> credentials),
streams live terminal progress inside Telegram, diagnoses errors with one-tap retry/fallback, and
registers the newly installed panel in the bot automatically.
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
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Panel
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.panel_manage import show_panel_manage
from app.keyboards.admin_vpn import AvPanelCB
from app.services import panel_installer as pi
from app.services import panels, updater
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

router = Router(name="admin.panel_install")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())


class PiCB(CallbackData, prefix="pi"):
    action: str  # start | type | db | ssl | run | poll | retry_ss | auto_add
    arg: str = ""


class PiForm(StatesGroup):
    host = State()
    port = State()
    admin_user = State()
    admin_pass = State()


def _spec_from_data(data: dict[str, Any]) -> pi.PanelInstallSpec:
    return pi.PanelInstallSpec(
        panel_type=str(data.get("panel_type") or "marzban"),
        host=str(data.get("host") or ""),
        port=int(data.get("port") or 8000),
        db_type=str(data.get("db_type") or "sqlite"),
        ssl_mode=str(data.get("ssl_mode") or "selfsigned"),
        admin_user=str(data.get("admin_user") or "admin"),
        admin_pass=str(data.get("admin_pass") or pi.generate_password()),
    )


async def _detect_public_ip(app: App) -> str:
    try:
        async with app.http.get("https://api.ipify.org", timeout=4) as resp:
            if resp.status == 200:
                ip = (await resp.text()).strip()
                if ip and len(ip) <= 45:
                    return ip
    except Exception:
        pass
    return ""


@router.callback_query(PiCB.filter(F.action == "start"))
async def cb_pi_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    if not pi.is_supported_env(app):
        await render(
            call,
            app,
            "⛔️ <b>نصب خودکار پنل فقط روی سرور لینوکس قابل اجراست</b>\n\n"
            "ربات شما در حال حاضر روی هاست اشتراکی اجرا می‌شود و امکان اجرای دستورات روت/داکر روی هاست وجود ندارد.\n"
            "برای نصب خودکار پنل، ربات باید روی سرور مجازی لینوکس (VPS) نصب باشد؛ یا پنل را روی سرور لینوکس نصب کرده و از بخش «افزودن پنل» متصل کنید.",
            Kb().back(AvPanelCB(action="list")).markup(),
        )
        return
    if not updater.agent_installed(app):
        await render(
            call,
            app,
            "⚠️ <b>سرویس ایجنت لینوکس (SpeediT) فعال نیست</b>\n\n"
            "برای نصب خودکار پنل روی سرور، یک‌بار در ترمینال سرور دستور زیر را اجرا کنید:\n"
            "<code>sudo SpeediT agent setup</code>",
            Kb().back(AvPanelCB(action="list")).markup(),
        )
        return

    kb = (
        Kb()
        .row(
            blue("🛡 مرزبان (Marzban)", PiCB(action="type", arg="marzban")),
            blue("🚀 پاسارگاد (Pasarguard)", PiCB(action="type", arg="pasarguard")),
        )
        .row(
            blue("⚡️ ثنایی (3x-ui)", PiCB(action="type", arg="xui")),
            blue("🌟 نوا (Nova-X)", PiCB(action="type", arg="nova")),
        )
        .back(AvPanelCB(action="list"))
        .markup()
    )
    await render(
        call,
        app,
        "🚀 <b>نصب خودکار پنل VPN روی سرور لینوکس</b>\n\n"
        "پنل مورد نظر برای نصب را انتخاب کنید تا کل مراحل به‌صورت خودکار و لایو انجام شود:",
        kb,
    )


@router.callback_query(PiCB.filter(F.action == "type"))
async def cb_pi_type(call: CallbackQuery, callback_data: PiCB, state: FSMContext, app: App) -> None:
    ptype = callback_data.arg
    if ptype not in pi.SUPPORTED_PANELS:
        return
    await state.set_state(PiForm.host)
    await state.update_data(panel_type=ptype, default_port=pi.DEFAULT_PORTS[ptype])
    ip = await _detect_public_ip(app)
    kb = Kb()
    if ip:
        kb.row(green(f"استفاده از آی‌پی سرور ({ip})", PiCB(action="use_host", arg=ip)))
    kb.cancel(PiCB(action="start"))
    await render(
        call,
        app,
        f"🌐 <b>نصب {esc(pi.PANEL_TITLES[ptype])} — مرحله ۱: دامنه یا آی‌پی</b>\n\n"
        "دامنه (مثال: <code>panel.example.com</code>) یا آی‌پی سرور را بفرستید"
        + (f" یا از دکمه زیر آی‌پی فعلی سرور (<code>{ip}</code>) را انتخاب کنید:" if ip else ":"),
        kb.markup(),
    )


@router.callback_query(PiForm.host, PiCB.filter(F.action == "use_host"))
async def cb_pi_use_host(call: CallbackQuery, callback_data: PiCB, state: FSMContext, app: App) -> None:
    await _ask_port(call, state, app, callback_data.arg)


@router.message(PiForm.host, F.text)
async def msg_pi_host(message: Message, state: FSMContext, app: App) -> None:
    host = (message.text or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0].split(":")[0]
    if not host or " " in host or len(host) > 120:
        await render(message, app, "❗️ دامنه یا آی‌پی معتبر ارسال کنید.")
        return
    await _ask_port(message, state, app, host)


async def _ask_port(event: CallbackQuery | Message, state: FSMContext, app: App, host: str) -> None:
    data = await state.get_data()
    default_port = int(data.get("default_port") or 8000)
    await state.update_data(host=host)
    await state.set_state(PiForm.port)
    kb = (
        Kb()
        .row(green(f"پورت پیش‌فرض ({default_port})", PiCB(action="use_port", arg=str(default_port))))
        .cancel(PiCB(action="start"))
        .markup()
    )
    await render(
        event,
        app,
        f"🔌 <b>مرحله ۲: پورت پنل</b>\n\n"
        f"آدرس انتخاب‌شده: <code>{esc(host)}</code>\n"
        f"شماره پورت دلخواه (۱ تا ۶۵۵۳۵) را بفرستید یا پورت پیش‌فرض <code>{default_port}</code> را انتخاب کنید:",
        kb,
    )


@router.callback_query(PiForm.port, PiCB.filter(F.action == "use_port"))
async def cb_pi_use_port(call: CallbackQuery, callback_data: PiCB, state: FSMContext, app: App) -> None:
    await _after_port(call, state, app, int(callback_data.arg))


@router.message(PiForm.port, F.text)
async def msg_pi_port(message: Message, state: FSMContext, app: App) -> None:
    try:
        port = int((message.text or "").strip())
        if not (1 <= port <= 65535):
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.")
        return
    await _after_port(message, state, app, port)


async def _after_port(event: CallbackQuery | Message, state: FSMContext, app: App, port: int) -> None:
    await state.update_data(port=port)
    data = await state.get_data()
    ptype = str(data.get("panel_type") or "marzban")
    if ptype in ("marzban", "pasarguard"):
        kb = (
            Kb()
            .row(
                green("SQLite (سریع و سبک)", PiCB(action="db", arg="sqlite")),
                blue("MySQL / MariaDB", PiCB(action="db", arg="mysql")),
            )
            .row(blue("PostgreSQL", PiCB(action="db", arg="postgres")))
            .cancel(PiCB(action="start"))
            .markup()
        )
        await render(
            event,
            app,
            "🗄 <b>مرحله ۳: انتخاب نوع دیتابیس</b>\n\nنوع دیتابیس پنل را انتخاب کنید:",
            kb,
        )
    else:
        await state.update_data(db_type="sqlite")
        await _ask_ssl(event, state, app)


@router.callback_query(PiCB.filter(F.action == "db"))
async def cb_pi_db(call: CallbackQuery, callback_data: PiCB, state: FSMContext, app: App) -> None:
    await state.update_data(db_type=callback_data.arg)
    await _ask_ssl(call, state, app)


async def _ask_ssl(event: CallbackQuery | Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    host = str(data.get("host") or "")
    is_ip = all(c.isdigit() or c == "." for c in host)
    kb = Kb()
    if not is_ip:
        kb.row(green("🔒 گواهی Let's Encrypt", PiCB(action="ssl", arg="letsencrypt")))
    kb.row(
        blue("🛡 گواهی Self-Signed", PiCB(action="ssl", arg="selfsigned")),
        red("🌐 بدون SSL (HTTP)", PiCB(action="ssl", arg="none")),
    )
    kb.cancel(PiCB(action="start"))
    await render(
        event,
        app,
        "🔐 <b>انتخاب گواهی امنیتی (SSL)</b>\n\n"
        + ("<i>برای دامنه می‌توانید گواهی رایگان Let's Encrypt یا Self-Signed انتخاب کنید:</i>" if not is_ip else "<i>برای آی‌پی، گواهی Self-Signed یا HTTP قابل استفاده است:</i>"),
        kb.markup(),
    )


@router.callback_query(PiCB.filter(F.action == "ssl"))
async def cb_pi_ssl(call: CallbackQuery, callback_data: PiCB, state: FSMContext, app: App) -> None:
    await state.update_data(ssl_mode=callback_data.arg)
    await state.set_state(PiForm.admin_user)
    kb = (
        Kb()
        .row(green("تولید خودکار نام کاربری و رمز ✅", PiCB(action="auto_creds")))
        .cancel(PiCB(action="start"))
        .markup()
    )
    await render(
        call,
        app,
        "👤 <b>اطلاعات ورود ادمین پنل</b>\n\n"
        "نام کاربری ادمین پنل را بفرستید (مثال: <code>admin</code>) یا دکمه تولید خودکار را بزنید:",
        kb,
    )


@router.callback_query(PiForm.admin_user, PiCB.filter(F.action == "auto_creds"))
async def cb_pi_auto_creds(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.update_data(admin_user="admin", admin_pass=pi.generate_password())
    await _show_install_summary(call, state, app)


@router.message(PiForm.admin_user, F.text)
async def msg_pi_admin_user(message: Message, state: FSMContext, app: App) -> None:
    uname = (message.text or "").strip()
    if not uname or " " in uname or len(uname) > 32:
        await render(message, app, "❗️ نام کاربری معتبر (بدون فاصله) بفرستید.")
        return
    await state.update_data(admin_user=uname)
    await state.set_state(PiForm.admin_pass)
    await render(
        message,
        app,
        "🔑 رمز عبور ادمین پنل را بفرستید (حداقل ۶ کاراکتر):",
        Kb().cancel(PiCB(action="start")).markup(),
    )


@router.message(PiForm.admin_pass, F.text)
async def msg_pi_admin_pass(message: Message, state: FSMContext, app: App) -> None:
    pwd = (message.text or "").strip()
    if len(pwd) < 6 or len(pwd) > 64:
        await render(message, app, "❗️ رمز عبور باید بین ۶ تا ۶۴ کاراکتر باشد.")
        return
    await state.update_data(admin_pass=pwd)
    await _show_install_summary(message, state, app)


async def _show_install_summary(event: CallbackQuery | Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    spec = _spec_from_data(data)
    text = (
        f"📋 <b>تایید مشخصات نصب پنل</b>\n\n"
        f"• پنل: <b>{esc(pi.PANEL_TITLES[spec.panel_type])}</b>\n"
        f"• دامنه / آی‌پی: <code>{esc(spec.host)}</code>\n"
        f"• پورت: <code>{spec.port}</code>\n"
        f"• دیتابیس: <b>{esc(spec.db_type)}</b>\n"
        f"• گواهی SSL: <b>{esc(spec.ssl_mode)}</b>\n"
        f"• نام کاربری: <code>{esc(spec.admin_user)}</code>\n"
        f"• رمز عبور: <code>{esc(spec.admin_pass)}</code>\n\n"
        "برای شروع نصب خودکار و مشاهده خروجی زنده روی ربات، دکمه زیر را بزنید 👇"
    )
    kb = Kb().row(green("🚀 شروع نصب لایو", PiCB(action="run"))).cancel(PiCB(action="start")).markup()
    await render(event, app, text, kb)


async def _stream_install_progress(call: CallbackQuery, app: App) -> None:
    msg = call.message
    if msg is None:
        return
    last_text = ""
    for _ in range(120):  # up to ~6 minutes
        st = pi.read_status(app)
        if st.state == "done":
            text = (
                f"✅ <b>نصب {esc(pi.PANEL_TITLES.get(st.panel_type, st.panel_type))} با موفقیت انجام شد!</b>\n\n"
                f"🌐 آدرس پنل: <code>{esc(st.url)}</code>\n"
                f"👤 نام کاربری: <code>{esc(st.username)}</code>\n"
                f"🔑 رمز عبور: <code>{esc(st.password)}</code>\n\n"
                "می‌توانید همین الان با یک کلیک این پنل را به ربات متصل و مدیریت کنید 👇"
            )
            kb = (
                Kb()
                .row(green("➕ افزودن خودکار به پنل‌های ربات", PiCB(action="auto_add")))
                .back(AvPanelCB(action="list"))
                .markup()
            )
            with contextlib.suppress(TelegramBadRequest):
                await msg.edit_text(text, reply_markup=kb)
            return

        if st.state == "failed":
            diag = pi.diagnose_error(st.error, st.log_tail)
            log_block = f"\n\n<pre>{esc(fit(st.log_tail, 900))}</pre>" if st.log_tail else ""
            text = (
                f"❌ <b>نصب پنل با خطا متوقف شد</b>\n\n"
                f"🩺 <b>تشخیص هوشمند:</b>\n{esc(diag)}"
                f"{log_block}"
            )
            kb = (
                Kb()
                .row(green("🔄 تلاش مجدد", PiCB(action="run")), blue("🛡 نصب با Self-Signed", PiCB(action="retry_ss")))
                .back(AvPanelCB(action="list"))
                .markup()
            )
            with contextlib.suppress(TelegramBadRequest):
                await msg.edit_text(text, reply_markup=kb)
            return

        log_preview = esc(fit(st.log_tail or "در حال آماده‌سازی...", 1200))
        live_text = (
            f"⏳ <b>در حال نصب لایو {esc(pi.PANEL_TITLES.get(st.panel_type, st.panel_type))}...</b>\n"
            f"📌 مرحله: <b>{esc(st.step or '...')}</b>\n\n"
            f"<pre>{log_preview}</pre>"
        )
        if live_text != last_text:
            last_text = live_text
            with contextlib.suppress(TelegramBadRequest):
                await msg.edit_text(
                    live_text,
                    reply_markup=Kb().row(blue("🔄 بروزرسانی لاگ", PiCB(action="poll"))).markup(),
                )
        await asyncio.sleep(3)


@router.callback_query(PiCB.filter(F.action == "run"))
async def cb_pi_run(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if not data.get("host"):
        await call.answer("اطلاعات نصب منقضی شده؛ دوباره شروع کنید.", show_alert=True)
        return
    spec = _spec_from_data(data)
    await state.update_data(last_spec=data)
    pi.start_install(app, spec)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("🚀 نصب شروع شد...")
    await _stream_install_progress(call, app)


@router.callback_query(PiCB.filter(F.action == "retry_ss"))
async def cb_pi_retry_ss(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    last = dict(data.get("last_spec") or data)
    if not last.get("host"):
        await call.answer("اطلاعات نصب یافت نشد.", show_alert=True)
        return
    last["ssl_mode"] = "selfsigned"
    await state.update_data(**last, last_spec=last)
    pi.start_install(app, _spec_from_data(last))
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("🛡 تلاش مجدد با گواهی Self-Signed...")
    await _stream_install_progress(call, app)


@router.callback_query(PiCB.filter(F.action == "poll"))
async def cb_pi_poll(call: CallbackQuery, app: App) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("🔄 بروزرسانی...")
    await _stream_install_progress(call, app)


@router.callback_query(PiCB.filter(F.action == "auto_add"))
async def cb_pi_auto_add(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    st = pi.read_status(app)
    if st.state != "done" or not st.url:
        await call.answer("اطلاعات پنل نصب‌شده یافت نشد.", show_alert=True)
        return
    panel = Panel(
        name=pi.PANEL_TITLES.get(st.panel_type, st.panel_type),
        type=st.panel_type,
        base_url=st.url.rstrip("/"),
        username=st.username,
        password_enc=app.cipher.encrypt(st.password),
        options={"verify_ssl": False},
        is_active=True,
    )
    session.add(panel)
    await session.flush()
    note = "✅ پنل جدید با موفقیت به ربات اضافه شد."
    try:
        await panels.get_client(panel, app).test_connection()
    except Exception as exc:
        note = f"✅ پنل ثبت شد اما تست اتصال اولیه خطا داد: {esc(fit(str(exc), 120))}"
    await show_panel_manage(call, app, session, panel.id, note=note)
