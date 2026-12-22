"""Admins (section='admins'): super admins (from .env, not removable) and extra admins (`Admin` table).
Only super admins can add (FSM: id or forwarded message -> confirm) or remove (confirm) admins.

Owner: feature F.
"""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Admin, User
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.home import claim_once, display_name, find_user, new_token, parse_user_ref
from app.keyboards import admin as kb
from app.keyboards.admin import AdminsCB
from app.keyboards.common import AdminCB
from app.services import admin_perms, transfer
from app.services.notify import safe_send
from app.services.settings import K
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc, fit

router = Router(name="admin.admins")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())


def is_super(app: App, user_id: int) -> bool:
    return app.config.is_super_admin(user_id)


async def _name(session: AsyncSession, user_id: int, fallback: str | None = None) -> str:
    user = await session.get(User, user_id)
    if user is None:
        return esc(fallback) if fallback else "—"
    return display_name(user)


async def show_admins(event: Message | CallbackQuery, app: App, session: AsyncSession, viewer_id: int) -> None:
    supers = sorted(app.config.admin_ids)
    extra = (await session.execute(select(Admin).order_by(Admin.created_at))).scalars().all()
    extra = [a for a in extra if a.user_id not in app.config.admin_ids]
    super_lines = "\n".join([t.SUPER_LINE.format(name=await _name(session, uid), id=uid) for uid in supers])
    admin_lines = "\n".join([t.ADMIN_LINE.format(name=await _name(session, a.user_id), id=a.user_id) for a in extra])
    can_manage = is_super(app, viewer_id)
    text = t.ADMINS_HOME.format(
        supers=super_lines or "—",
        admins=admin_lines or t.ADMINS_EMPTY,
        note=t.ADMINS_NOTE_SUPER if can_manage else t.ADMINS_NOTE_REGULAR,
    )
    markup = Kb()
    if can_manage:
        for item in extra:
            user = await session.get(User, item.user_id)
            name = (user.full_name or (f"@{user.username}" if user.username else "")) if user else ""
            short = fit(name or str(item.user_id), 14)
            allowed = await admin_perms.allowed_sections(app, item.user_id)
            badge = "🔓" if allowed is None else f"🔒({len(allowed)})"
            markup.row(
                blue(f"🔐 دسترسی {short} {badge}", AdminsCB(action="perms", id=item.user_id)),
                red(f"🗑 حذف", AdminsCB(action="del", id=item.user_id)),
            )
        markup.row(green(t.BTN_ADMIN_ADD, AdminsCB(action="add")))
    if await transfer.is_owner(app, viewer_id):
        from app.handlers.transfer import TransferCB

        markup.row(blue(t.BTN_TRANSFER_OWNER, TransferCB(action="start")))
    markup.back(AdminCB(section="home"))
    await render(event, app, text, markup.markup())


@router.callback_query(AdminCB.filter(F.section == "admins"))
@router.callback_query(AdminsCB.filter(F.action == "list"))
async def admins_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_admins(call, app, session, call.from_user.id)


@router.callback_query(AdminsCB.filter(F.action == "cancel"))
async def admins_cancel(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    await show_admins(call, app, session, call.from_user.id)


async def _require_super(call: CallbackQuery, app: App) -> bool:
    if not is_super(app, call.from_user.id):
        await call.answer(t.ONLY_SUPER, show_alert=True)
        return False
    return True


# ================================================================ permissions


async def show_perms(call: CallbackQuery, app: App, session: AsyncSession, target_id: int, note: str = "") -> None:
    name = await _name(session, target_id)
    allowed = await admin_perms.allowed_sections(app, target_id)
    status_txt = "🔓 <b>دسترسی کامل (بدون محدودیت)</b>" if allowed is None else f"🔒 <b>محدود به {len(allowed)} بخش</b>"
    text = f"🔐 <b>مدیریت دسترسی ادمین:</b> {name} (<code>{target_id}</code>)\n\nوضعیت فعلی: {status_txt}"
    if note:
        text = f"{note}\n\n{text}"

    kb_b = Kb()
    kb_b.row(
        green("✅ دسترسی کامل", AdminsCB(action="perms_all", id=target_id)),
        red("🔒 بستن همه", AdminsCB(action="perms_none", id=target_id)),
    )
    sec_btns = []
    for key, label in admin_perms.SECTIONS:
        is_on = allowed is None or key in allowed
        mark = "✅" if is_on else "⛔️"
        sec_btns.append((green if is_on else red)(fit(f"{mark} {label}", 20), AdminsCB(action="perm_toggle", id=target_id, arg=key)))
    kb_b.rows(sec_btns, width=2)
    kb_b.back(AdminsCB(action="list"))
    await render(call, app, text, kb_b.markup())


@router.callback_query(AdminsCB.filter(F.action == "perms"))
async def cb_perms(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession) -> None:
    if not await _require_super(call, app):
        return
    await show_perms(call, app, session, callback_data.id)


@router.callback_query(AdminsCB.filter(F.action == "perm_toggle"))
async def cb_perm_toggle(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession) -> None:
    if not await _require_super(call, app):
        return
    if callback_data.arg not in admin_perms.SECTION_KEYS:
        await call.answer()
        return
    enabled, _ = await admin_perms.toggle_section(app, callback_data.id, callback_data.arg)
    label = admin_perms.SECTION_LABELS.get(callback_data.arg, callback_data.arg)
    await call.answer(f"{'✅ دسترسی داده شد' if enabled else '⛔️ دسترسی بسته شد'}: {label}")
    await show_perms(call, app, session, callback_data.id)


@router.callback_query(AdminsCB.filter(F.action == "perms_all"))
async def cb_perms_all(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession) -> None:
    if not await _require_super(call, app):
        return
    await admin_perms.set_full_access(app, callback_data.id)
    await call.answer("✅ دسترسی کامل فعال شد")
    await show_perms(call, app, session, callback_data.id)


@router.callback_query(AdminsCB.filter(F.action == "perms_none"))
async def cb_perms_none(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession) -> None:
    if not await _require_super(call, app):
        return
    await admin_perms.set_empty_access(app, callback_data.id)
    await call.answer("🔒 تمام بخش‌ها برای این ادمین بسته شد")
    await show_perms(call, app, session, callback_data.id)


# ================================================================ add (FSM)


@router.callback_query(AdminsCB.filter(F.action == "add"))
async def admin_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if not await _require_super(call, app):
        return
    await state.set_state(AdminShell.AddAdmin.user)
    await render(call, app, t.ADMIN_ASK, kb.cancel_kb(AdminsCB(action="cancel")))


@router.message(AdminShell.AddAdmin.user)
async def admin_add_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    if not is_super(app, message.from_user.id):
        await state.clear()
        await render(message, app, t.ONLY_SUPER, kb.back_only(AdminCB(section="admins")))
        return
    ref = parse_user_ref(message)
    target_id: int | None = None
    error = None
    if ref.kind == "hidden":
        error = t.USER_HIDDEN_FORWARD
    elif ref.kind == "id":
        target_id = ref.user_id
    elif ref.kind == "username":
        found = await find_user(session, ref)
        target_id = found.id if found else None
        if target_id is None:
            error = t.USER_NOT_FOUND
    else:
        error = t.ADMIN_INVALID
    if target_id is not None:
        if message.forward_origin is not None and getattr(message.forward_origin, "sender_user", None) and message.forward_origin.sender_user.is_bot:
            error = t.ADMIN_IS_BOT
        elif is_super(app, target_id):
            error = t.ADMIN_IS_SUPER
        elif await session.get(Admin, target_id) is not None:
            error = t.ADMIN_ALREADY
    if error or target_id is None:
        await render(message, app, f"{error}\n\n{t.ADMIN_ASK}", kb.cancel_kb(AdminsCB(action="cancel")))
        return
    user = await session.get(User, target_id)
    await state.update_data(uid=target_id, token=new_token())
    await state.set_state(AdminShell.AddAdmin.confirm)
    text = t.ADMIN_CONFIRM.format(
        name=display_name(user) if user else esc(ref.name or "—"),
        id=target_id,
        warn="" if user else t.ADMIN_NOT_STARTED,
    )
    await render(message, app, text, kb.confirm_cancel(AdminsCB(action="ok", id=target_id), AdminsCB(action="cancel")))


@router.callback_query(AdminsCB.filter(F.action == "ok"))
async def admin_add_save(
    call: CallbackQuery, callback_data: AdminsCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    if not await _require_super(call, app):
        await state.clear()
        return
    data = await state.get_data()
    if await state.get_state() != AdminShell.AddAdmin.confirm.state or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    uid = int(data["uid"])
    await session.execute(
        pg_insert(Admin).values(user_id=uid, added_by=call.from_user.id).on_conflict_do_nothing(index_elements=[Admin.user_id])
    )
    await session.commit()
    app.invalidate_admins()
    await safe_send(bot, uid, t.ADMIN_WELCOME.format(shop=esc(await app.settings.get(K.SHOP_NAME))))
    await call.answer(t.ADMIN_ADDED, show_alert=True)
    await show_admins(call, app, session, call.from_user.id)


# ================================================================ remove


@router.callback_query(AdminsCB.filter(F.action == "del"))
async def admin_remove_ask(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession) -> None:
    if not await _require_super(call, app):
        return
    if is_super(app, callback_data.id):
        await call.answer(t.ADMIN_IS_SUPER, show_alert=True)
        return
    if await session.get(Admin, callback_data.id) is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        await show_admins(call, app, session, call.from_user.id)
        return
    text = t.ADMIN_REMOVE_CONFIRM.format(name=await _name(session, callback_data.id), id=callback_data.id)
    markup = kb.danger_confirm(AdminsCB(action="del_ok", id=callback_data.id), AdminsCB(action="list"), t.BTN_DELETE_CONFIRM)
    await render(call, app, text, markup)


@router.callback_query(AdminsCB.filter(F.action == "del_ok"))
async def admin_remove(call: CallbackQuery, callback_data: AdminsCB, app: App, session: AsyncSession, bot: Bot) -> None:
    if not await _require_super(call, app):
        return
    row = await session.get(Admin, callback_data.id)
    if row is None or is_super(app, callback_data.id):
        await call.answer(t.ALREADY_DONE)
    else:
        await session.delete(row)
        await session.commit()
        app.invalidate_admins()
        await safe_send(bot, callback_data.id, t.ADMIN_REMOVED_NOTICE.format(shop=esc(await app.settings.get(K.SHOP_NAME))))
        await call.answer(t.ADMIN_REMOVED, show_alert=True)
    await show_admins(call, app, session, call.from_user.id)
