"""Admin user services management («مدیریت سرویس‌ها» inside «مدیریت کاربران»).

Lets an admin inspect, activate, disable, expire, renew, reset traffic, or delete any VPN service
owned by a user directly on the target panel (Marzban, Pasarguard, 3x-ui/Sanaei, Nova-X, HMPanel).
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Panel, Service, User, VpnAccount
from app.filters import IsAdmin, IsPrivate
from app.keyboards.admin import UserCB
from app.keyboards.common import AdminListCB
from app.services import panels
from app.services.panels.base import PanelError
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

router = Router(name="admin.user_services")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

GIB = 1024**3


class UserSvcCB(CallbackData, prefix="usvc"):
    action: str  # list | view | enable | disable | expire | renew | renew_custom | reset | delete | delete_ok
    user_id: int
    service_id: int = 0
    arg: str = ""


class UserSvcRenewForm(StatesGroup):
    input = State()


def _status_emoji(status: str) -> str:
    return {
        ServiceStatus.ACTIVE.value: "✅",
        ServiceStatus.SUSPENDED.value: "⏸",
        ServiceStatus.EXPIRED.value: "⌛️",
        ServiceStatus.CANCELLED.value: "🗑",
        ServiceStatus.PENDING.value: "⏳",
        ServiceStatus.FAILED.value: "❌",
    }.get(status, "•")


def _status_label(status: str) -> str:
    return {
        ServiceStatus.ACTIVE.value: "فعال ✅",
        ServiceStatus.SUSPENDED.value: "غیرفعال ⏸",
        ServiceStatus.EXPIRED.value: "منقضی‌شده ⌛️",
        ServiceStatus.CANCELLED.value: "حذف‌شده 🗑",
        ServiceStatus.PENDING.value: "در انتظار ⏳",
        ServiceStatus.FAILED.value: "ناموفق ❌",
    }.get(status, status)


def _fmt_gb(num_bytes: int | None) -> str:
    if num_bytes is None or num_bytes <= 0:
        return "نامحدود"
    return f"{num_bytes / GIB:.2f} GB"


async def _load_service(
    session: AsyncSession, user_id: int, service_id: int
) -> tuple[Service, VpnAccount, Panel | None] | None:
    svc = await session.get(Service, service_id)
    if svc is None or svc.user_id != user_id or svc.kind != ProductKind.VPN.value:
        return None
    acc = await session.get(VpnAccount, service_id)
    if acc is None:
        return None
    panel = await session.get(Panel, acc.panel_id) if acc.panel_id else None
    return svc, acc, panel


async def show_user_services(
    event: CallbackQuery | Message, app: App, session: AsyncSession, user_id: int, note: str = ""
) -> None:
    target = await session.get(User, user_id)
    if target is None:
        if isinstance(event, CallbackQuery):
            await event.answer("کاربر یافت نشد.", show_alert=True)
        return
    rows = (
        await session.execute(
            select(Service, VpnAccount)
            .join(VpnAccount, VpnAccount.service_id == Service.id)
            .where(Service.user_id == user_id, Service.kind == ProductKind.VPN.value)
            .order_by(Service.id.desc())
            .limit(20)
        )
    ).all()

    kb = Kb()
    if rows:
        lines = [f"🛠 <b>مدیریت سرویس‌های کاربر</b> <code>{user_id}</code> ({esc(target.full_name or '—')})\n"]
        for svc, acc in rows:
            em = _status_emoji(svc.status)
            lines.append(f"{em} <b>#{svc.id}</b> · <code>{esc(acc.username)}</code> — {esc(fit(svc.title, 32))}")
            kb.row(
                blue(
                    fit(f"{em} {acc.username}", 28),
                    UserSvcCB(action="view", user_id=user_id, service_id=svc.id),
                )
            )
        text = "\n".join(lines)
    else:
        text = (
            f"🛠 <b>مدیریت سرویس‌های کاربر</b> <code>{user_id}</code>\n\n"
            "این کاربر هنوز هیچ سرویس VPN خریداری‌شده‌ای ندارد."
        )
    if note:
        text = f"{note}\n\n{text}"
    kb.back(AdminListCB(what="user", id=user_id), "بازگشت به کاربر 🔙")
    await render(event, app, text, kb.markup())


async def show_service_detail(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    user_id: int,
    service_id: int,
    note: str = "",
) -> None:
    loaded = await _load_service(session, user_id, service_id)
    if loaded is None:
        await show_user_services(event, app, session, user_id, "❗️ سرویس یافت نشد.")
        return
    svc, acc, panel = loaded
    live_note = ""
    used_bytes = acc.used_bytes
    limit_bytes = acc.data_limit_gb * GIB if acc.data_limit_gb > 0 else None
    expire_at = svc.expires_at
    sub_url = acc.sub_url or ""

    if panel is not None and svc.status != ServiceStatus.CANCELLED.value:
        try:
            client = panels.get_client(panel, app)
            info = await client.get_user(acc.username, panel_ref=acc.panel_ref)
            used_bytes = info.used_bytes
            limit_bytes = info.data_limit_bytes
            expire_at = info.expire_at or expire_at
            if info.sub_url:
                sub_url = info.sub_url
            acc.used_bytes = used_bytes
            acc.last_synced_at = datetime.now(timezone.utc)
            if info.status == "active":
                svc.status = ServiceStatus.ACTIVE.value
            elif info.status == "disabled":
                svc.status = ServiceStatus.SUSPENDED.value
            elif info.status == "expired":
                svc.status = ServiceStatus.EXPIRED.value
            await session.flush()
        except PanelError as exc:
            live_note = f"\n⚠️ <i>وضعیت زنده از پنل دریافت نشد: {esc(fit(str(exc), 120))}</i>"

    exp_str = jdatetime_str(expire_at, app.config.tz) if expire_at else "نامحدود"
    panel_str = f"{esc(panel.name)} ({esc(panel.type)})" if panel else "نامشخص"
    text = (
        f"🛠 <b>مدیریت سرویس #{svc.id}</b>\n\n"
        f"• نام کاربری پنل: <code>{esc(acc.username)}</code>\n"
        f"• پنل: <b>{panel_str}</b>\n"
        f"• وضعیت: <b>{_status_label(svc.status)}</b>\n"
        f"• مصرف‌شده: <b>{used_bytes / GIB:.2f} GB</b> / <b>{_fmt_gb(limit_bytes)}</b>\n"
        f"• تاریخ انقضا: <b>{exp_str}</b>\n"
        f"• لینک اشتراک: <code>{esc(sub_url or '—')}</code>"
        f"{live_note}"
    )
    if note:
        text = f"{note}\n\n{text}"

    is_active = svc.status == ServiceStatus.ACTIVE.value
    kb = Kb()
    if svc.status != ServiceStatus.CANCELLED.value:
        kb.row(
            red("⏸ غیرفعال‌سازی", UserSvcCB(action="disable", user_id=user_id, service_id=service_id))
            if is_active
            else green("✅ فعال‌سازی", UserSvcCB(action="enable", user_id=user_id, service_id=service_id)),
            red("⌛️ منقضی کردن", UserSvcCB(action="expire", user_id=user_id, service_id=service_id)),
        )
        kb.row(
            green("🔄 تمدید ۳۰ روز", UserSvcCB(action="renew", user_id=user_id, service_id=service_id, arg="30")),
            blue("✏️ تمدید دلخواه", UserSvcCB(action="renew_custom", user_id=user_id, service_id=service_id)),
        )
        kb.row(
            blue("🧹 ریست ترافیک", UserSvcCB(action="reset", user_id=user_id, service_id=service_id)),
            red("🗑 حذف سرویس", UserSvcCB(action="delete", user_id=user_id, service_id=service_id)),
        )
    kb.row(blue("🔄 بروزرسانی", UserSvcCB(action="view", user_id=user_id, service_id=service_id)))
    kb.back(UserSvcCB(action="list", user_id=user_id), "بازگشت به سرویس‌ها 🔙")
    await render(event, app, text, kb.markup())


@router.callback_query(UserCB.filter(F.action == "services"))
@router.callback_query(UserSvcCB.filter(F.action == "list"))
async def cb_user_services_list(
    call: CallbackQuery, callback_data: UserCB | UserSvcCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    uid = callback_data.user_id if isinstance(callback_data, UserSvcCB) else callback_data.id
    await show_user_services(call, app, session, uid)


@router.callback_query(UserSvcCB.filter(F.action == "view"))
async def cb_user_service_view(
    call: CallbackQuery, callback_data: UserSvcCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await show_service_detail(call, app, session, callback_data.user_id, callback_data.service_id)


@router.callback_query(UserSvcCB.filter(F.action.in_({"enable", "disable"})))
async def cb_user_service_toggle(
    call: CallbackQuery, callback_data: UserSvcCB, app: App, session: AsyncSession
) -> None:
    loaded = await _load_service(session, callback_data.user_id, callback_data.service_id)
    if loaded is None:
        await call.answer("سرویس یافت نشد.", show_alert=True)
        return
    svc, acc, panel = loaded
    enabled = callback_data.action == "enable"
    if panel is not None:
        try:
            client = panels.get_client(panel, app)
            await client.set_user_enabled(acc.username, enabled, panel_ref=acc.panel_ref)
        except PanelError as exc:
            await call.answer(f"خطای پنل: {fit(str(exc), 150)}", show_alert=True)
            return
    svc.status = ServiceStatus.ACTIVE.value if enabled else ServiceStatus.SUSPENDED.value
    await session.flush()
    note = "✅ سرویس در پنل و ربات فعال شد." if enabled else "⏸ سرویس در پنل و ربات غیرفعال شد."
    await show_service_detail(call, app, session, callback_data.user_id, callback_data.service_id, note)


@router.callback_query(UserSvcCB.filter(F.action == "expire"))
async def cb_user_service_expire(
    call: CallbackQuery, callback_data: UserSvcCB, app: App, session: AsyncSession
) -> None:
    loaded = await _load_service(session, callback_data.user_id, callback_data.service_id)
    if loaded is None:
        await call.answer("سرویس یافت نشد.", show_alert=True)
        return
    svc, acc, panel = loaded
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    if panel is not None:
        try:
            client = panels.get_client(panel, app)
            limit_bytes = acc.data_limit_gb * GIB if acc.data_limit_gb > 0 else None
            await client.renew_user(
                acc.username,
                data_limit_bytes=limit_bytes,
                expire_at=past,
                reset_usage=False,
                panel_ref=acc.panel_ref,
            )
            with contextlib.suppress(PanelError):
                await client.set_user_enabled(acc.username, False, panel_ref=acc.panel_ref)
        except PanelError as exc:
            await call.answer(f"خطای پنل: {fit(str(exc), 150)}", show_alert=True)
            return
    svc.status = ServiceStatus.EXPIRED.value
    svc.expires_at = past
    await session.flush()
    await show_service_detail(call, app, session, callback_data.user_id, callback_data.service_id, "⌛️ سرویس منقضی شد.")


async def _apply_renew(
    app: App,
    session: AsyncSession,
    svc: Service,
    acc: VpnAccount,
    panel: Panel | None,
    *,
    days: int,
    gb: int | None,
) -> str | None:
    now_dt = datetime.now(timezone.utc)
    base_dt = svc.expires_at if (svc.expires_at and svc.expires_at > now_dt) else now_dt
    new_exp = base_dt + timedelta(days=days) if days > 0 else svc.expires_at
    new_gb = gb if gb is not None else acc.data_limit_gb
    limit_bytes = new_gb * GIB if new_gb > 0 else None
    if panel is not None:
        try:
            client = panels.get_client(panel, app)
            await client.renew_user(
                acc.username,
                data_limit_bytes=limit_bytes,
                expire_at=new_exp,
                reset_usage=False,
                panel_ref=acc.panel_ref,
            )
        except PanelError as exc:
            return str(exc)
    if new_gb != acc.data_limit_gb:
        acc.data_limit_gb = new_gb
    svc.expires_at = new_exp
    svc.status = ServiceStatus.ACTIVE.value
    await session.flush()
    return None


@router.callback_query(UserSvcCB.filter(F.action == "renew"))
async def cb_user_service_renew_quick(
    call: CallbackQuery, callback_data: UserSvcCB, app: App, session: AsyncSession
) -> None:
    loaded = await _load_service(session, callback_data.user_id, callback_data.service_id)
    if loaded is None:
        await call.answer("سرویس یافت نشد.", show_alert=True)
        return
    svc, acc, panel = loaded
    days = int(callback_data.arg or 30)
    err = await _apply_renew(app, session, svc, acc, panel, days=days, gb=None)
    if err:
        await call.answer(f"خطای پنل: {fit(err, 150)}", show_alert=True)
        return
    await show_service_detail(
        call, app, session, callback_data.user_id, callback_data.service_id, f"✅ سرویس به مدت {days} روز تمدید شد."
    )


@router.callback_query(UserSvcCB.filter(F.action == "renew_custom"))
async def cb_user_service_renew_custom(
    call: CallbackQuery, callback_data: UserSvcCB, state: FSMContext, app: App
) -> None:
    await state.set_state(UserSvcRenewForm.input)
    await state.update_data(user_id=callback_data.user_id, service_id=callback_data.service_id)
    kb = Kb().cancel(UserSvcCB(action="view", user_id=callback_data.user_id, service_id=callback_data.service_id)).markup()
    await render(
        call,
        app,
        "✏️ <b>تمدید دلخواه سرویس</b>\n\n"
        "تعداد روز را بفرستید (مثال: <code>30</code>)\n"
        "یا تعداد روز و حجم کل جدید به گیگابایت را با فاصله بفرستید (مثال: <code>30 50</code> برای ۳۰ روز و ۵۰ گیگ):",
        kb,
    )


@router.message(UserSvcRenewForm.input, F.text)
async def msg_user_service_renew_custom(
    message: Message, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    uid = int(data.get("user_id") or 0)
    sid = int(data.get("service_id") or 0)
    parts = (message.text or "").strip().split()
    try:
        days = int(parts[0])
        gb = int(parts[1]) if len(parts) > 1 else None
        if days <= 0 or days > 3650 or (gb is not None and (gb < 0 or gb > 100000)):
            raise ValueError
    except (ValueError, IndexError):
        await render(message, app, "❗️ فرمت نامعتبر است. مثال صحیح: <code>30</code> یا <code>30 50</code>")
        return
    await state.clear()
    loaded = await _load_service(session, uid, sid)
    if loaded is None:
        await show_user_services(message, app, session, uid, "❗️ سرویس یافت نشد.")
        return
    svc, acc, panel = loaded
    err = await _apply_renew(app, session, svc, acc, panel, days=days, gb=gb)
    if err:
        await show_service_detail(message, app, session, uid, sid, f"❗️ خطای پنل: {esc(err)}")
        return
    await show_service_detail(message, app, session, uid, sid, f"✅ سرویس با موفقیت {days} روز تمدید شد.")


@router.callback_query(UserSvcCB.filter(F.action == "reset"))
async def cb_user_service_reset(
    call: CallbackQuery, callback_data: UserSvcCB, app: App, session: AsyncSession
) -> None:
    loaded = await _load_service(session, callback_data.user_id, callback_data.service_id)
    if loaded is None:
        await call.answer("سرویس یافت نشد.", show_alert=True)
        return
    svc, acc, panel = loaded
    if panel is not None:
        try:
            client = panels.get_client(panel, app)
            await client.reset_user_traffic(acc.username, panel_ref=acc.panel_ref)
        except PanelError as exc:
            await call.answer(f"خطای پنل: {fit(str(exc), 150)}", show_alert=True)
            return
    acc.used_bytes = 0
    await session.flush()
    await show_service_detail(call, app, session, callback_data.user_id, callback_data.service_id, "🧹 ترافیک سرویس ریست شد.")


@router.callback_query(UserSvcCB.filter(F.action == "delete"))
async def cb_user_service_delete_ask(
    call: CallbackQuery, callback_data: UserSvcCB, app: App
) -> None:
    kb = (
        Kb()
        .row(
            red("🗑 بله، حذف شود", UserSvcCB(action="delete_ok", user_id=callback_data.user_id, service_id=callback_data.service_id)),
            blue("انصراف", UserSvcCB(action="view", user_id=callback_data.user_id, service_id=callback_data.service_id)),
        )
        .markup()
    )
    await render(
        call,
        app,
        "⚠️ <b>تایید حذف سرویس</b>\n\nآیا مطمئن هستید این سرویس از پنل و ربات حذف شود؟ این عمل قابل بازگشت نیست.",
        kb,
    )


@router.callback_query(UserSvcCB.filter(F.action == "delete_ok"))
async def cb_user_service_delete_ok(
    call: CallbackQuery, callback_data: UserSvcCB, app: App, session: AsyncSession
) -> None:
    loaded = await _load_service(session, callback_data.user_id, callback_data.service_id)
    if loaded is None:
        await call.answer("سرویس یافت نشد.", show_alert=True)
        return
    svc, acc, panel = loaded
    if panel is not None:
        with contextlib.suppress(PanelError):
            client = panels.get_client(panel, app)
            await client.delete_user(acc.username, panel_ref=acc.panel_ref)
    svc.status = ServiceStatus.CANCELLED.value
    await session.flush()
    await show_user_services(call, app, session, callback_data.user_id, "🗑 سرویس با موفقیت حذف شد.")
