"""Users (section='users'): search by id/username/forward, the full users list with filters and the
complete user card (shared `AdminListCB(what="users")` / `AdminListCB(what="user", id=...)` so every
feature can link to them), balance +/- (FSM), ban/unban, reset test account and sending a message.
The card links to the user's orders (feature H), invoices and wallet ledger (feature A).

Owner: feature F.
"""

from __future__ import annotations

import contextlib
import logging
import math
from datetime import datetime, timedelta
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, TicketStatus
from app.db.models import Invoice, Product, Service, Ticket, User
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.emoji import premium_entity
from app.handlers.admin.home import claim_once, display_name, find_user, local_day_start, new_token, parse_user_ref
from app.keyboards import admin as kb
from app.keyboards.admin import UserCB, UserMsgBtnCB
from app.keyboards.common import AdminCB, AdminListCB
from app.services import deeplink, gift, kyc, wallet
from app.services import vpn as vpn_service
from app.services.notify import safe_send
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui import glass_buttons as gb
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit, money, parse_int

logger = logging.getLogger(__name__)

router = Router(name="admin.users")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

PAGE_SIZE = 10
MAX_AMOUNT = 1_000_000_000
REASON_MAX = 200
CAPTION_LIMIT = 1024
CAPTION_MEDIA = ("photo", "video", "document", "animation", "audio", "voice")
BUYER_INVOICE_KINDS = (InvoiceKind.TOPUP.value, InvoiceKind.PURCHASE.value, InvoiceKind.RENEWAL.value)
SPENT_KINDS = (InvoiceKind.PURCHASE.value, InvoiceKind.RENEWAL.value)


# ================================================================ users home / search / list


@router.callback_query(AdminCB.filter(F.section == "users"))
@router.callback_query(UserCB.filter(F.action == "home"))
async def users_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    today = local_day_start(app)
    total, new_today, banned = (
        await session.execute(
            select(
                func.count(User.id),
                func.count(User.id).filter(User.created_at >= today),
                func.count(User.id).filter(User.is_banned.is_(True)),
            )
        )
    ).one()
    text = t.USERS_HOME.format(total=f"{total:,}", today=f"{new_today:,}", banned=f"{banned:,}")
    await render(call, app, text, kb.users_home())


@router.callback_query(UserCB.filter(F.action == "search"))
async def search_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.UserSearch.query)
    await render(call, app, t.USER_SEARCH_ASK, kb.cancel_kb(UserCB(action="cancel")))


@router.message(AdminShell.UserSearch.query)
async def search_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    ref = parse_user_ref(message)
    error = None
    target = None
    if ref.kind == "hidden":
        error = t.USER_HIDDEN_FORWARD
    elif ref.kind == "invalid":
        error = t.USER_REF_INVALID
    else:
        target = await find_user(session, ref)
        if target is None:
            error = t.USER_NOT_FOUND
    if error or target is None:
        await render(message, app, f"{error}\n\n{t.USER_SEARCH_ASK}", kb.cancel_kb(UserCB(action="cancel")))
        return
    await state.clear()
    await show_card(message, app, session, target)


# ================================================================ users list (shared AdminListCB what="users")


def week_start(app: App, now: datetime | None = None) -> datetime:
    """Local midnight of the current Persian week's Saturday."""
    today = local_day_start(app, now)
    return today - timedelta(days=(today.weekday() - 5) % 7)


def _buyer_condition():  # noqa: ANN202
    paid = (
        select(Invoice.id)
        .where(
            Invoice.user_id == User.id,
            Invoice.status == InvoiceStatus.PAID.value,
            Invoice.kind.in_(BUYER_INVOICE_KINDS),
        )
        .exists()
    )
    owns = select(Service.id).where(Service.user_id == User.id).exists()
    return or_(paid, owns)


def user_filters(app: App) -> dict[str, Any]:
    """Filter token -> SQL condition on User (None = all users)."""
    return {
        "": None,
        "buyers": _buyer_condition(),
        "balance": User.balance > 0,
        "banned": User.is_banned.is_(True),
        "today": User.created_at >= local_day_start(app),
        "week": User.created_at >= week_start(app),
    }


async def show_users(event: Message | CallbackQuery, app: App, session: AsyncSession, f: str = "", page: int = 0) -> None:
    filters = user_filters(app)
    if f not in filters:
        f = ""
    columns = [
        func.count(User.id).filter(cond) if cond is not None else func.count(User.id) for cond in filters.values()
    ]
    counts = dict(zip(filters, (int(v) for v in (await session.execute(select(*columns))).one()), strict=True))
    count = counts[f]
    pages = max(1, math.ceil(count / PAGE_SIZE))
    page = min(max(0, page), pages - 1)
    query = select(User).order_by(User.created_at.desc(), User.id.desc())
    if filters[f] is not None:
        query = query.where(filters[f])
    users = (await session.execute(query.offset(page * PAGE_SIZE).limit(PAGE_SIZE))).scalars().all()

    markup = Kb()
    markup.rows(kb.users_filters(f), width=3)
    for item in users:
        name = item.full_name or (f"@{item.username}" if item.username else "—")
        flags = " ⛔️" if item.is_banned else (" 💰" if item.balance > 0 else "")
        label = t.USER_ITEM.format(name=fit(name, 16), id=item.id, flags=flags)
        markup.row(blue(label, AdminListCB(what="user", id=item.id, f=f, page=page)))
    markup.row(
        blue(common.BTN_PREV, AdminListCB(what="users", f=f, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AdminListCB(what="users", f=f, page=page + 1)) if page + 1 < pages else None,
    )
    markup.row(blue(t.BTN_USER_SEARCH, UserCB(action="search")))
    markup.back(AdminCB(section="users"))
    body = t.USERS_LIST_PAGE.format(page=page + 1, pages=pages, count=f"{count:,}") if users else t.USERS_LIST_EMPTY
    text = t.USERS_LIST.format(
        title=t.USER_FILTER_TITLES[f],
        all=f"{counts['']:,}",
        buyers=f"{counts['buyers']:,}",
        balance=f"{counts['balance']:,}",
        banned=f"{counts['banned']:,}",
        today=f"{counts['today']:,}",
        week=f"{counts['week']:,}",
        body=body,
    )
    await render(event, app, text, markup.markup())


@router.callback_query(AdminListCB.filter(F.what == "users"))
async def users_list(
    call: CallbackQuery, callback_data: AdminListCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await show_users(call, app, session, callback_data.f, callback_data.page)


# ================================================================ user card (shared AdminListCB what="user")


async def show_card(
    event: Message | CallbackQuery, app: App, session: AsyncSession, target: User, *, f: str = "", page: int = 0
) -> None:
    await session.refresh(target)
    uid = target.id
    invited = (await session.execute(select(func.count(User.id)).where(User.referred_by == uid))).scalar_one()
    paid = (Invoice.user_id == uid, Invoice.status == InvoiceStatus.PAID.value)
    topup_count, topup_sum, spent_count, spent_sum = (
        await session.execute(
            select(
                func.count(Invoice.id).filter(Invoice.kind == InvoiceKind.TOPUP.value),
                func.coalesce(func.sum(Invoice.amount).filter(Invoice.kind == InvoiceKind.TOPUP.value), 0),
                func.count(Invoice.id).filter(Invoice.kind.in_(SPENT_KINDS)),
                func.coalesce(func.sum(Invoice.amount).filter(Invoice.kind.in_(SPENT_KINDS)), 0),
            ).where(*paid)
        )
    ).one()
    by_status = dict(
        (
            await session.execute(
                select(Service.status, func.count(Service.id)).where(Service.user_id == uid).group_by(Service.status)
            )
        ).all()
    )
    tickets = (
        await session.execute(
            select(func.count(Ticket.id)).where(Ticket.user_id == uid, Ticket.status != TicketStatus.CLOSED.value)
        )
    ).scalar_one()
    inviter = "—"
    if target.referred_by:
        ref_user = await session.get(User, target.referred_by)
        inviter = f"{display_name(ref_user, target.referred_by)} (<code>{target.referred_by}</code>)"
    if app.config.is_super_admin(uid):
        role = t.USER_ROLE_SUPER
    elif await app.is_admin(uid):
        role = t.USER_ROLE_ADMIN
    else:
        role = t.USER_ROLE_USER
    order = list(common.SERVICE_STATUS)
    services = "\n".join(
        t.USER_SERVICES_LINE.format(status=common.SERVICE_STATUS.get(status, esc(status)), count=count)
        for status, count in sorted(by_status.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
    )
    text = t.USER_CARD.format(
        id=uid,
        name=esc(target.full_name or "—"),
        username=f"@{esc(target.username)}" if target.username else "—",
        role=role,
        status=t.USER_STATUS_BANNED if target.is_banned else t.USER_STATUS_ACTIVE,
        joined=jdatetime_str(target.created_at, app.config.tz),
        seen=jdatetime_str(target.last_seen_at, app.config.tz),
        balance=money(target.balance),
        topups=money(int(topup_sum)),
        topup_count=topup_count,
        spent=money(int(spent_sum)),
        spent_count=spent_count,
        inviter=inviter,
        invited=invited,
        earned=money(target.referral_earned),
        services_total=sum(by_status.values()),
        services=services or t.USER_NO_SERVICES,
        test=t.TEST_USED if target.test_used else t.TEST_NOT_USED_YET,
        tickets=tickets,
        bank_card=await kyc.card_summary(app, session, uid),
    )
    from app.services import phone_verify
    from app.services import rules as rules_svc
    from app.services import downloader as dl_svc

    phone = await phone_verify.get_phone(app, uid)
    text += f"\n📱 <b>شماره تماس تاییدشده:</b> <code>{esc(phone)}</code>" if phone else "\n📱 <b>شماره تماس تاییدشده:</b> ثبت نشده"
    rules_ok = await rules_svc.has_accepted(app, uid)
    text += "\n📜 <b>قوانین ربات:</b> ✅ تایید کرده" if rules_ok else "\n📜 <b>قوانین ربات:</b> ⛔️ تایید نکرده"
    dl_q = await dl_svc.get_user_quota(app, uid)
    text += f"\n📥 <b>حجم دانلودر:</b> <b>{dl_svc.fmt_mb(dl_q['remaining_mb'])}</b> باقیمانده (از {dl_svc.fmt_mb(dl_q['limit_mb'])})"
    cards = len(await kyc.user_cards(session, uid))
    await render(event, app, text, kb.user_card(uid, banned=target.is_banned, f=f, page=page, cards=cards))


async def _target(call: CallbackQuery, session: AsyncSession, user_id: int) -> User | None:
    target = await session.get(User, user_id) if user_id else None
    if target is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
    return target


@router.callback_query(AdminListCB.filter(F.what == "user"))
async def cb_card(
    call: CallbackQuery, callback_data: AdminListCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    target = await _target(call, session, callback_data.id)
    if target is not None:
        await show_card(call, app, session, target, f=callback_data.f, page=callback_data.page)


@router.callback_query(UserCB.filter(F.action == "reset_dl"))
async def cb_reset_dl(
    call: CallbackQuery, callback_data: UserCB, app: App, session: AsyncSession
) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    from app.services import downloader as dl_svc

    await dl_svc.reset_user_quota(app, target.id)
    await call.answer("✅ حجم دانلودر کاربر ریست شد.", show_alert=True)
    await show_card(call, app, session, target)


@router.callback_query(UserCB.filter(F.action == "cancel"))
async def cb_cancel(call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    target = await session.get(User, callback_data.id) if callback_data.id else None
    if target is None:
        await users_home(call, state, app, session)
        return
    await show_card(call, app, session, target)


# ================================================================ balance +/- (FSM)


def _cancel(user_id: int) -> UserCB:
    return UserCB(action="cancel", id=user_id)


def _amount_prompt(direction: str, target: User) -> str:
    return t.BALANCE_ASK_AMOUNT.format(
        icon="➕" if direction == "add" else "➖",
        title=t.BALANCE_TITLES[direction],
        name=display_name(target),
        id=target.id,
        balance=money(target.balance),
    )


@router.callback_query(UserCB.filter(F.action.in_({"add", "sub"})))
async def balance_start(call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    await state.set_state(AdminShell.Balance.amount)
    await state.set_data({"uid": target.id, "direction": callback_data.action})
    await render(call, app, _amount_prompt(callback_data.action, target), kb.cancel_kb(_cancel(target.id)))


@router.message(AdminShell.Balance.amount)
async def balance_amount(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    target = await session.get(User, data.get("uid", 0))
    if target is None:
        await state.clear()
        await render(message, app, t.FORM_EXPIRED, kb.back_only(UserCB(action="home")))
        return
    direction = data.get("direction", "add")
    amount = parse_int(message.text)
    error = None
    if amount is None or amount <= 0:
        error = t.AMOUNT_INVALID
    elif amount > MAX_AMOUNT:
        error = t.AMOUNT_TOO_LARGE.format(max=money(MAX_AMOUNT))
    elif direction == "sub" and amount > target.balance:
        error = t.AMOUNT_EXCEEDS_BALANCE.format(balance=money(target.balance))
    if error:
        await render(message, app, f"{error}\n\n{_amount_prompt(direction, target)}", kb.cancel_kb(_cancel(target.id)))
        return
    await state.update_data(amount=amount)
    await state.set_state(AdminShell.Balance.reason)
    await render(
        message, app, t.BALANCE_ASK_REASON, kb.skip_cancel(UserCB(action="skip", id=target.id), _cancel(target.id))
    )


async def _balance_confirm(event: Message | CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    target = await session.get(User, data["uid"])
    if target is None:
        await state.clear()
        await render(event, app, t.FORM_EXPIRED, kb.back_only(UserCB(action="home")))
        return
    direction, amount = data["direction"], int(data["amount"])
    after = target.balance + amount if direction == "add" else target.balance - amount
    token = new_token()
    await state.update_data(token=token)
    await state.set_state(AdminShell.Balance.confirm)
    text = t.BALANCE_CONFIRM.format(
        title=t.BALANCE_TITLES[direction],
        name=display_name(target),
        id=target.id,
        balance=money(target.balance),
        sign="➕" if direction == "add" else "➖",
        amount=money(amount),
        after=money(after),
        reason=esc(data.get("reason") or "—"),
    )
    await render(event, app, text, kb.confirm_cancel(UserCB(action="bal_ok", id=target.id), _cancel(target.id)))


@router.message(AdminShell.Balance.reason)
async def balance_reason(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    uid = data.get("uid", 0)
    reason = (message.text or "").strip()
    error = None
    if not reason:
        error = t.TEXT_ONLY
    elif len(reason) > REASON_MAX:
        error = t.REASON_TOO_LONG.format(max=REASON_MAX)
    if error:
        await render(
            message, app, f"{error}\n\n{t.BALANCE_ASK_REASON}", kb.skip_cancel(UserCB(action="skip", id=uid), _cancel(uid))
        )
        return
    await state.update_data(reason=reason)
    await _balance_confirm(message, state, app, session)


@router.callback_query(UserCB.filter(F.action == "skip"))
async def balance_skip_reason(call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.Balance.reason.state or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    await state.update_data(reason=None)
    await _balance_confirm(call, state, app, session)


@router.callback_query(UserCB.filter(F.action == "bal_ok"))
async def balance_apply(
    call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.Balance.confirm.state or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    direction, amount, reason = data["direction"], int(data["amount"]), data.get("reason")
    uid = int(data["uid"])
    description = reason or (t.BALANCE_DEFAULT_ADD if direction == "add" else t.BALANCE_DEFAULT_SUB)
    try:
        invoice = await wallet.create_invoice(
            session,
            user_id=uid,
            kind=InvoiceKind.ADMIN,
            method=PaymentMethod.ADMIN,
            amount=amount,
            status=InvoiceStatus.PAID,
            description=description,
            reviewed_by=user.id,
            gateway_data={"direction": direction, "admin_id": user.id},
        )
        entry = await wallet.change_balance(
            session,
            uid,
            amount if direction == "add" else -amount,
            reason=InvoiceKind.ADMIN.value,
            description=description,
            invoice_id=invoice.id,
            created_by=user.id,
        )
    except wallet.InsufficientBalance as exc:
        await session.rollback()
        await render(call, app, t.BALANCE_FAILED_NEGATIVE.format(balance=money(exc.balance)), kb.user_back(uid))
        return
    code, balance_after = invoice.code, entry.balance_after
    await session.commit()

    target = await session.get(User, uid)
    reason_line = t.USER_REASON_LINE.format(reason=esc(reason)) if reason else ""
    notice = t.USER_BALANCE_ADDED if direction == "add" else t.USER_BALANCE_REDUCED
    await safe_send(bot, uid, notice.format(amount=money(amount), code=code, balance=money(balance_after), reason=reason_line))
    text = t.BALANCE_DONE.format(
        name=display_name(target, uid),
        id=uid,
        code=code,
        sign="+" if direction == "add" else "-",
        amount=money(amount),
        balance=money(balance_after),
    )
    await render(call, app, text, kb.user_back(uid))


# ================================================================ ban / unban / test reset


@router.callback_query(UserCB.filter(F.action == "ban"))
async def ban_ask(call: CallbackQuery, callback_data: UserCB, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    if await app.is_admin(target.id):
        await call.answer(t.CANNOT_BAN_ADMIN, show_alert=True)
        return
    if target.is_banned:
        await call.answer(t.USER_ALREADY_BANNED, show_alert=True)
        await show_card(call, app, session, target)
        return
    text = t.BAN_CONFIRM.format(name=display_name(target), id=target.id)
    await render(
        call, app, text, kb.danger_confirm(UserCB(action="ban_ok", id=target.id), AdminListCB(what="user", id=target.id), t.BTN_BAN_CONFIRM)
    )


@router.callback_query(UserCB.filter(F.action == "ban_ok"))
async def ban_apply(call: CallbackQuery, callback_data: UserCB, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    if await app.is_admin(target.id):
        await call.answer(t.CANNOT_BAN_ADMIN, show_alert=True)
        return
    if target.is_banned:
        await call.answer(t.USER_ALREADY_BANNED)
    else:
        target.is_banned = True
        await session.commit()
        await call.answer(t.USER_BANNED, show_alert=True)
    await show_card(call, app, session, target)


@router.callback_query(UserCB.filter(F.action == "unban"))
async def unban(call: CallbackQuery, callback_data: UserCB, app: App, session: AsyncSession, bot: Bot) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    if not target.is_banned:
        await call.answer(t.USER_NOT_BANNED)
    else:
        target.is_banned = False
        await session.commit()
        await call.answer(t.USER_UNBANNED, show_alert=True)
        await safe_send(bot, target.id, t.USER_UNBANNED_NOTICE)
    await show_card(call, app, session, target)


@router.callback_query(UserCB.filter(F.action == "reset_test"))
async def reset_test(call: CallbackQuery, callback_data: UserCB, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    if not target.test_used:
        await call.answer(t.TEST_NOT_USED, show_alert=True)
        return
    target.test_used = False
    await session.commit()
    await call.answer(t.TEST_RESET_DONE, show_alert=True)
    await show_card(call, app, session, target)


# ================================================================ send a message (FSM)


@router.callback_query(UserCB.filter(F.action == "msg"))
async def message_start(call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    await state.set_state(AdminShell.UserMessage.content)
    await state.set_data({"uid": target.id})
    await render(call, app, t.USER_MSG_ASK.format(name=display_name(target), id=target.id), kb.cancel_kb(_cancel(target.id)))


def _content_kind(message: Message) -> str:
    if message.text:
        return "text"
    if message.content_type in CAPTION_MEDIA:
        return "caption"
    return "other"


def _um_buttons(data: dict) -> list[dict]:
    return list(data.get("um_buttons") or [])


async def _show_msg_confirm(
    event: Message | CallbackQuery, state: FSMContext, app: App, target: User
) -> None:
    await state.set_state(AdminShell.UserMessage.confirm)
    data = await state.get_data()
    text = t.USER_MSG_CONFIRM.format(name=display_name(target), id=target.id)
    nbtn = len(_um_buttons(data))
    if nbtn:
        text += t.BC_CONFIRM_BUTTONS.format(count=nbtn)
    markup = (
        Kb()
        .row(green(t.BTN_SEND, UserCB(action="msg_ok", id=target.id)), red(common.BTN_CANCEL, _cancel(target.id)))
        .row(blue(t.BC_BTN_OPEN_BUILDER, UserMsgBtnCB(action="builder", id=target.id)))
        .markup()
    )
    await render(event, app, text, markup)


@router.message(AdminShell.UserMessage.content)
async def message_content(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    target = await session.get(User, data.get("uid", 0))
    if target is None:
        await state.clear()
        await render(message, app, t.FORM_EXPIRED, kb.back_only(UserCB(action="home")))
        return
    kind = _content_kind(message)
    await state.update_data(
        chat_id=message.chat.id,
        message_id=message.message_id,
        kind=kind,
        html=message.html_text if kind != "other" else "",
        plain_len=len(message.text or message.caption or ""),
        token=new_token(),
    )
    await _show_msg_confirm(message, state, app, target)


async def _show_um_builder(event: Message | CallbackQuery, state: FSMContext, app: App, uid: int) -> None:
    await state.set_state(None)
    data = await state.get_data()
    buttons = _um_buttons(data)
    if buttons:
        lines = "\n".join(
            t.BC_BUTTON_LINE.format(
                i=i,
                color=gb.COLORS[gb.color_of(b)][0],
                label=esc(b["label"]) + (" ✨" if b.get("icon") else ""),
                target=esc(gb.target_label(b)),
            )
            for i, b in enumerate(buttons, 1)
        )
    else:
        lines = t.BC_NO_BUTTONS
    text = t.UM_BUILDER.format(buttons=lines)
    builder = Kb()
    if len(buttons) < gb.MAX_BUTTONS:
        builder.row(green(t.BC_BTN_ADD, UserMsgBtnCB(action="add", id=uid)))
    if buttons:
        builder.row(red(t.BC_BTN_CLEAR, UserMsgBtnCB(action="clear", id=uid)))
    builder.row(blue(t.BC_BTN_PREVIEW, UserMsgBtnCB(action="preview", id=uid)))
    builder.row(green(t.BC_BTN_CONTINUE, UserMsgBtnCB(action="review", id=uid)))
    builder.row(blue(t.BC_BTN_EDIT_CONTENT, UserMsgBtnCB(action="editcontent", id=uid)))
    builder.back(UserMsgBtnCB(action="review", id=uid))
    await render(event, app, text, builder.markup())


@router.callback_query(UserMsgBtnCB.filter(F.action == "builder"))
async def um_builder(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if not data.get("message_id") or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    await _show_um_builder(call, state, app, callback_data.id)


@router.callback_query(UserMsgBtnCB.filter(F.action == "editcontent"))
async def um_edit_content(
    call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    await state.set_state(AdminShell.UserMessage.content)
    await render(call, app, t.USER_MSG_ASK.format(name=display_name(target), id=target.id), kb.cancel_kb(_cancel(target.id)))


@router.callback_query(UserMsgBtnCB.filter(F.action == "add"))
async def um_add(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if not data.get("message_id") or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if len(_um_buttons(data)) >= gb.MAX_BUTTONS:
        await call.answer(t.BC_MAX_BUTTONS, show_alert=True)
        return
    await state.set_state(AdminShell.UserMessage.button_label)
    await render(call, app, t.BC_ASK_LABEL, Kb().back(UserMsgBtnCB(action="builder", id=callback_data.id)).markup())


@router.message(AdminShell.UserMessage.button_label, F.text, ~F.text.startswith("/"))
async def um_label(message: Message, state: FSMContext, app: App) -> None:
    label = (message.text or "").strip()
    if not label or len(label) > 64:
        await message.answer(t.BC_LABEL_BAD)
        return
    data = await state.get_data()
    uid = int(data.get("uid") or 0)
    await state.update_data(um_label=label)
    await state.set_state(None)
    picker = Kb().row(
        blue(t.BC_COLOR_BLUE, UserMsgBtnCB(action="color", id=uid, arg="blue")),
        green(t.BC_COLOR_GREEN, UserMsgBtnCB(action="color", id=uid, arg="green")),
        red(t.BC_COLOR_RED, UserMsgBtnCB(action="color", id=uid, arg="red")),
    )
    picker.back(UserMsgBtnCB(action="builder", id=uid))
    await render(message, app, t.BC_ASK_COLOR.format(label=esc(label)), picker.markup())


@router.callback_query(UserMsgBtnCB.filter(F.action == "color"))
async def um_color(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    color = callback_data.arg if callback_data.arg in gb.COLORS else gb.DEFAULT_COLOR
    await state.update_data(um_color=color, um_icon=None)
    data = await state.get_data()
    uid = int(data.get("uid") or callback_data.id)
    label = str(data.get("um_label") or "")
    await state.set_state(AdminShell.UserMessage.button_icon)
    markup = (
        Kb()
        .row(blue(t.UM_BTN_ICON_SKIP, UserMsgBtnCB(action="icon_skip", id=uid)))
        .back(UserMsgBtnCB(action="builder", id=uid))
        .markup()
    )
    await render(call, app, t.UM_ASK_ICON.format(label=esc(label)), markup)


async def _show_um_target(event: Message | CallbackQuery, app: App, state: FSMContext, uid: int, label: str) -> None:
    await state.set_state(AdminShell.UserMessage.button_target)
    picker = Kb()
    for key, lbl in deeplink.TARGETS.items():
        picker.row(blue(lbl, UserMsgBtnCB(action="target", id=uid, arg=key)))
    picker.row(green(t.BC_TARGET_CUSTOM, UserMsgBtnCB(action="target", id=uid, arg="_url")))
    picker.row(blue(t.UM_BTN_TARGET_SKIP, UserMsgBtnCB(action="target", id=uid, arg="_none")))
    picker.back(UserMsgBtnCB(action="builder", id=uid))
    await render(event, app, t.BC_ASK_TARGET.format(label=esc(label)), picker.markup())


@router.message(AdminShell.UserMessage.button_icon, ~F.text.startswith("/"))
async def um_icon_input(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    uid = int(data.get("uid") or 0)
    found = premium_entity(message)
    if found is None:
        markup = (
            Kb()
            .row(blue(t.UM_BTN_ICON_SKIP, UserMsgBtnCB(action="icon_skip", id=uid)))
            .back(UserMsgBtnCB(action="builder", id=uid))
            .markup()
        )
        await render(message, app, t.UM_ICON_BAD, markup)
        return
    _, custom_emoji_id = found
    await state.update_data(um_icon=custom_emoji_id)
    await _show_um_target(message, app, state, uid, str(data.get("um_label") or ""))


@router.callback_query(UserMsgBtnCB.filter(F.action == "icon_skip"))
async def um_icon_skip(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    await state.update_data(um_icon=None)
    data = await state.get_data()
    uid = int(data.get("uid") or callback_data.id)
    await _show_um_target(call, app, state, uid, str(data.get("um_label") or ""))


@router.callback_query(UserMsgBtnCB.filter(F.action == "target"))
async def um_target(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    uid = int(data.get("uid") or callback_data.id)
    label = str(data.get("um_label") or "")
    color = str(data.get("um_color") or gb.DEFAULT_COLOR)
    icon = data.get("um_icon") or None
    if callback_data.arg == "_url":
        await state.set_state(AdminShell.UserMessage.button_url)
        await render(call, app, t.BC_ASK_URL, Kb().back(UserMsgBtnCB(action="builder", id=uid)).markup())
        return
    if callback_data.arg == "_none":
        buttons = _um_buttons(data)
        btn: dict[str, Any] = {"label": label, "color": color}
        if icon:
            btn["icon"] = icon
        buttons.append(btn)
        await state.update_data(um_buttons=buttons, um_label=None, um_color=None, um_icon=None)
        await call.answer(t.BC_BUTTON_ADDED.format(label=label))
        await _show_um_builder(call, state, app, uid)
        return
    if not deeplink.is_target(callback_data.arg):
        await call.answer()
        return
    buttons = _um_buttons(data)
    btn: dict[str, Any] = {"label": label, "target": callback_data.arg, "color": color}
    if icon:
        btn["icon"] = icon
    buttons.append(btn)
    await state.update_data(um_buttons=buttons, um_label=None, um_color=None, um_icon=None)
    await call.answer(t.BC_BUTTON_ADDED.format(label=label))
    await _show_um_builder(call, state, app, uid)


@router.message(AdminShell.UserMessage.button_url, F.text, ~F.text.startswith("/"))
async def um_url(message: Message, state: FSMContext, app: App) -> None:
    url = (message.text or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")) or " " in url or len(url) > 256:
        await message.answer(t.BC_BAD_URL)
        return
    data = await state.get_data()
    uid = int(data.get("uid") or 0)
    buttons = _um_buttons(data)
    btn: dict[str, Any] = {
        "label": str(data.get("um_label") or ""),
        "url": url,
        "color": str(data.get("um_color") or gb.DEFAULT_COLOR),
    }
    if data.get("um_icon"):
        btn["icon"] = data["um_icon"]
    buttons.append(btn)
    await state.update_data(um_buttons=buttons, um_label=None, um_color=None, um_icon=None)
    await _show_um_builder(message, state, app, uid)


@router.callback_query(UserMsgBtnCB.filter(F.action == "clear"))
async def um_clear(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App) -> None:
    await state.update_data(um_buttons=[])
    await call.answer(t.BC_BUTTONS_CLEARED)
    await _show_um_builder(call, state, app, callback_data.id)


@router.callback_query(UserMsgBtnCB.filter(F.action == "preview"))
async def um_preview(call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App, bot: Bot) -> None:
    data = await state.get_data()
    if not data.get("message_id"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    markup = await gb.markup_for(app, bot, _um_buttons(data))
    with contextlib.suppress(Exception):
        await call.answer()
    try:
        await _deliver(bot, call.from_user.id, data, reply_markup=markup)
        await bot.send_message(call.from_user.id, t.UM_PREVIEW_NOTE)
    except TelegramAPIError as exc:
        await call.answer(esc(str(exc))[:180], show_alert=True)
    await _show_um_builder(call, state, app, callback_data.id)


@router.callback_query(UserMsgBtnCB.filter(F.action == "review"))
async def um_review(
    call: CallbackQuery, callback_data: UserMsgBtnCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    data = await state.get_data()
    if not data.get("message_id") or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    target = await session.get(User, callback_data.id)
    if target is None:
        await state.clear()
        await render(call, app, t.FORM_EXPIRED, kb.back_only(UserCB(action="home")))
        return
    await _show_msg_confirm(call, state, app, target)


async def _deliver(bot: Bot, user_id: int, data: dict, *, reply_markup: Any = None) -> bool:
    header = t.USER_MSG_HEADER
    try:
        if data["kind"] == "text":
            await bot.send_message(user_id, f"{header}\n\n{data['html']}", reply_markup=reply_markup)
        elif data["kind"] == "caption" and data.get("plain_len", 0) + 40 <= CAPTION_LIMIT:
            caption = f"{header}\n\n{data['html']}" if data.get("html") else header
            await bot.copy_message(user_id, data["chat_id"], data["message_id"], caption=caption, reply_markup=reply_markup)
        else:
            await bot.send_message(user_id, header)
            await bot.copy_message(user_id, data["chat_id"], data["message_id"], reply_markup=reply_markup)
        return True
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.info("Admin message to %s failed: %s", user_id, exc)
        return False
    except TelegramAPIError:
        logger.exception("Admin message to %s failed", user_id)
        return False


@router.callback_query(UserCB.filter(F.action == "msg_ok"))
async def message_send(
    call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.UserMessage.confirm.state or data.get("uid") != callback_data.id:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    markup = await gb.markup_for(app, bot, _um_buttons(data))
    await state.clear()
    target = await session.get(User, callback_data.id)
    ok = await _deliver(bot, callback_data.id, data, reply_markup=markup)
    text = (
        t.USER_MSG_SENT.format(name=display_name(target, callback_data.id), id=callback_data.id)
        if ok
        else t.USER_MSG_FAILED
    )
    await render(call, app, text, kb.user_back(callback_data.id))


# ================================================================ gift a product to the user


KIND_LABELS = {"vpn": "اشتراک VPN 🌐", "virtual": "خدمات مجازی 🧩"}


@router.callback_query(kb.GiftCB.filter(F.action == "kind"))
async def gift_kind(
    call: CallbackQuery, callback_data: kb.GiftCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    kinds = [(KIND_LABELS.get(k.value, k.value), k.value) for k in gift.GIFTABLE]
    text = t.GIFT_KIND.format(name=esc(display_name(target, target.id)), user_id=target.id)
    await render(call, app, text, kb.gift_kinds(target.id, kinds))


@router.callback_query(kb.GiftCB.filter(F.action == "prod"))
async def gift_products(
    call: CallbackQuery, callback_data: kb.GiftCB, app: App, session: AsyncSession
) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    try:
        kind = ProductKind(callback_data.arg)
    except ValueError:
        await call.answer(common.ERROR, show_alert=True)
        return
    products = await gift.giftable_products(session, kind)
    if not products:
        await call.answer(t.GIFT_NO_PRODUCTS, show_alert=True)
        return
    items = [
        (fit(f"{await gift.product_label(session, p)} · {money(p.price)}", 60), p.id)
        for p in products[:30]
    ]
    text = t.GIFT_PRODUCTS.format(
        name=esc(display_name(target, target.id)),
        user_id=target.id,
        kind=KIND_LABELS.get(kind.value, kind.value),
    )
    await render(call, app, text, kb.gift_products(target.id, kind.value, items))


@router.callback_query(kb.GiftCB.filter(F.action == "pick"))
async def gift_pick(call: CallbackQuery, callback_data: kb.GiftCB, app: App, session: AsyncSession) -> None:
    user_id = parse_int(callback_data.arg) or 0
    target = await _target(call, session, user_id)
    if target is None:
        return
    product = await session.get(Product, callback_data.id)
    if product is None or not product.is_active:
        await call.answer(t.GIFT_ERRORS["unavailable"], show_alert=True)
        return
    note = t.GIFT_NOTE_VPN if product.kind == ProductKind.VPN.value else t.GIFT_NOTE_VIRTUAL
    text = t.GIFT_CONFIRM.format(
        name=esc(display_name(target, target.id)),
        user_id=target.id,
        product=esc(await gift.product_label(session, product)),
        price=money(product.price),
        note=note,
    )
    await render(call, app, text, kb.gift_confirm(target.id, product.id, product.kind))


@router.callback_query(kb.GiftCB.filter(F.action == "ok"))
async def gift_send(
    call: CallbackQuery, callback_data: kb.GiftCB, app: App, session: AsyncSession, bot: Bot
) -> None:
    user_id = parse_int(callback_data.arg) or 0
    target = await _target(call, session, user_id)
    if target is None:
        return
    product = await session.get(Product, callback_data.id)
    if product is None:
        await call.answer(t.GIFT_ERRORS["unavailable"], show_alert=True)
        return
    kind, title = product.kind, await gift.product_label(session, product)
    try:
        result = await gift.gift(app, session, user_id=target.id, product_id=product.id, admin_id=call.from_user.id)
    except gift.GiftError as exc:
        await session.rollback()
        message = t.GIFT_ERRORS.get(exc.message, exc.message)
        await render(call, app, t.GIFT_FAILED.format(error=esc(message)), kb.user_back(target.id))
        return
    await session.commit()
    service_id = result.service.id

    if kind != ProductKind.VPN.value:
        await safe_send(bot, target.id, t.GIFT_USER_NOTICE.format(product=esc(title)))
        await render(call, app, t.GIFT_DONE_MANUAL.format(id=service_id, user_id=target.id), kb.user_back(target.id))
        return

    # VPN: create the account on the panel and hand the buyer the same delivery a purchase sends.
    outcome = await vpn_service.provision(app, session, result.service)
    await session.commit()
    if outcome.ok:
        delivery = await vpn_service.build_delivery(app, bot, session, result.service)
        await vpn_service.send_delivery_to(bot, target.id, delivery)
        done = t.GIFT_DONE_VPN.format(user_id=target.id, id=service_id)
    elif outcome.status == "no_panel":
        done = t.GIFT_DONE_NO_PANEL.format(id=service_id)
    else:
        done = t.GIFT_DELIVERY_FAILED.format(id=service_id, error=esc(outcome.error))
    await render(call, app, done, kb.user_back(target.id))


# ================================================================ manual invoice (bill a user)


@router.callback_query(UserCB.filter(F.action == "bill"))
async def bill_start(call: CallbackQuery, callback_data: UserCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    target = await _target(call, session, callback_data.id)
    if target is None:
        return
    await state.set_state(AdminShell.Bill.amount)
    await state.update_data(bill_user=target.id)
    await render(call, app, t.BILL_ASK_AMOUNT.format(user_id=target.id), kb.user_back(target.id))


@router.message(AdminShell.Bill.amount, F.text)
async def bill_amount(message: Message, state: FSMContext, app: App) -> None:
    amount = parse_int(message.text)
    if amount is None or amount <= 0 or amount > MAX_AMOUNT:
        await message.answer(t.BILL_BAD_AMOUNT)
        return
    await state.update_data(bill_amount=amount)
    await state.set_state(AdminShell.Bill.description)
    await message.answer(t.BILL_ASK_DESC.format(amount=money(amount)))


@router.message(AdminShell.Bill.description, F.text)
async def bill_description(message: Message, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    from app.keyboards.common import TopupCB
    from app.ui.buttons import green as green_btn

    data = await state.get_data()
    user_id = int(data.get("bill_user", 0))
    amount = int(data.get("bill_amount", 0))
    await state.clear()
    if not user_id or amount <= 0:
        await show_users(message, app, session)
        return
    raw = (message.text or "").strip()
    desc = "" if raw in ("-", "") else raw[:300]
    desc_block = t.BILL_USER_DESC.format(desc=esc(desc)) if desc else ""
    text = t.BILL_USER.format(desc=desc_block, amount=money(amount))
    markup = Kb().row(green_btn(t.BTN_BILL_PAY, TopupCB(amount=amount))).markup()
    sent = await safe_send(bot, user_id, text, markup)
    note = t.BILL_SENT.format(amount=money(amount), user_id=user_id) if sent else t.BILL_FAILED.format(amount=money(amount))
    await message.answer(note)
    target = await session.get(User, user_id)
    if target is not None:
        await show_card(message, app, session, target)
