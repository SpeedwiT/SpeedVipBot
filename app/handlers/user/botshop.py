"""Seller's bot only: «خرید ربات 🤖». Customers pick a plan, pay from the wallet and get the license code,
the one-line install command and the install guide at once (`/start bl_<bot id>` from a customer's
activation screen opens the same shop). Every purchase is a service in «سرویس‌های من» (status, expiry,
days left, the code and install guide again, renewal)."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus
from app.db.models import BotLicensePlan, IssuedBotLicense, Service, User
from app.filters import IsPrivate
from app.handlers.admin.vendor import delivery_text, host_delivery_text, send_host_package
from app.keyboards import botlicense as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.services import botlicense as bl
from app.services.notify import notify_admins
from app.services.purchase import create_service
from app.services.settings import K
from app.services.wallet import InsufficientBalance, change_balance, create_invoice
from app.states.botlicense import HostForm
from app.texts import botlicense as t
from app.texts import common
from app.ui import rich as rich_ui
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.text import esc, fit, money
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money

logger = logging.getLogger(__name__)

router = Router(name="user.botshop")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

DEADLINE_DAYS = 7  # a bought code must be activated within a week
RENEWAL_DEADLINE_DAYS = 30  # the customer's bot picks a renewal up at its next online check
PAY_LOCK = "vipbot:botshop:pay:{user_id}"
KIND = ProductKind.BOTLICENSE
Event = Message | CallbackQuery


async def active_plans(session: AsyncSession) -> list[BotLicensePlan]:
    rows = await session.execute(
        select(BotLicensePlan).where(BotLicensePlan.is_active.is_(True)).order_by(BotLicensePlan.sort_order, BotLicensePlan.id)
    )
    return list(rows.scalars().all())


async def show_plans(event: Event, app: App, session: AsyncSession, user: User) -> None:
    plans = await active_plans(session)
    if not plans:
        await render(event, app, t.SHOP_EMPTY, kb.shop_plans([]))
        return
    info = str(await app.settings.get(K.BOT_SHOP_INFO) or "")
    if await app.settings.get(K.RICH_UI_ENABLED):
        plan_rows = [
            [
                esc(fit(p.title, 22)),
                t.DAYS.format(days=p.days) if p.days else t.PERMANENT,
                money(p.price),
            ]
            for p in plans[:10]
        ]
        parts = [rich_ui.heading("🤖 خرید ربات اختصاصی (لایسنس)")]
        if info.strip():
            parts.append(info.strip())
        parts.extend([
            rich_ui.kv_table([
                ("💰 موجودی کیف پول", f"<b>{money(user.balance)}</b>"),
                ("📦 پلن‌های فعال", f"{len(plans)} پلن"),
            ]),
            rich_ui.grid_table(["📦 پلن", "⏳ مدت اعتبار", "💰 قیمت"], plan_rows),
            rich_ui.quote("برای خرید لایسنس، یکی از پلن‌های زیر را انتخاب کنید 👇"),
        ])
        text = "\n\n".join(parts)
    else:
        text = t.SHOP_PLANS.format(info=info, balance=money(user.balance))
    await render(event, app, text, kb.shop_plans(plans))


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^bl_\d{1,19}$")))
async def start_from_customer_bot(message: Message, app: App, session: AsyncSession, user: User, state: FSMContext,
                                  is_admin: bool = False) -> None:
    await state.clear()
    if not bl.is_vendor(app):
        from app.handlers.user.start import show_main_menu

        await show_main_menu(message, app, session, is_admin)
        return
    await show_plans(message, app, session, user)


@router.callback_query(MenuCB.filter(F.action == "botlic"))
@router.callback_query(kb.BsCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    if not bl.is_vendor(app) and not await active_plans(session):
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    await show_plans(call, app, session, user)


@router.callback_query(kb.BsCB.filter(F.action == "plan"))
async def cb_plan(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                  state: FSMContext) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None or not plan.is_active:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    token = secrets.token_hex(4)
    await state.update_data(bs_token=token, bs_plan=plan.id, bs_svc=callback_data.svc)
    from app.services import festival

    final_price, fest_disc, fest = await festival.apply_festival_price(app, plan.price, kind=KIND.value)
    price_text = (
        f"{money(final_price)} (🎉 {esc(fest['title'])}: {money(fest_disc)} تخفیف از {money(plan.price)})"
        if fest and fest_disc > 0
        else money(final_price)
    )
    if callback_data.svc:
        service = await _own_service(session, user, callback_data.svc)
        if service is None:
            await call.answer(t.NOT_YOURS, show_alert=True)
            return
        text = t.RENEW_CONFIRM.format(title=esc(plan.title), kind=kb.kind(plan.days), price=price_text,
                                      balance=money(user.balance), expires=_expiry(app, service))
    else:
        text = t.SHOP_CONFIRM.format(title=esc(plan.title), kind=kb.kind(plan.days), price=price_text,
                                     balance=money(user.balance))
    await render(call, app, text, kb.shop_confirm(plan.id, token, callback_data.svc))


@router.callback_query(kb.BsCB.filter(F.action == "pay"))
async def cb_pay(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                 state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if (not callback_data.token or data.get("bs_token") != callback_data.token or data.get("bs_plan") != callback_data.id
            or int(data.get("bs_svc") or 0) != callback_data.svc):
        await call.answer(t.SHOP_EXPIRED, show_alert=True)
        return
    lock = PAY_LOCK.format(user_id=user.id)
    try:
        locked = bool(await app.redis.set(lock, 1, nx=True, ex=60))
    except Exception:
        locked = True
    if not locked:
        await call.answer(t.SHOP_EXPIRED, show_alert=True)
        return
    try:
        await state.update_data(bs_token=None)  # one click = one purchase
        await _pay(call, callback_data, app, session, user, bot)
    finally:
        try:
            await app.redis.delete(lock)
        except Exception:
            logger.warning("Could not release %s", lock, exc_info=True)


async def _pay(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User, bot: Bot) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None or not plan.is_active:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    from app.services import festival

    final_price, _, _ = await festival.apply_festival_price(app, plan.price, kind=KIND.value)
    if not bl.is_vendor(app):
        # Downstream reseller bot: charge customer, save pending relay order, offer "ارسال به سازنده" to admin.
        from app.services import relay

        title, days, price = plan.title, plan.days, final_price
        try:
            async with session.begin_nested():
                invoice = await create_invoice(
                    session, user_id=user.id, kind=InvoiceKind.BOT_LICENSE, method=PaymentMethod.WALLET,
                    amount=price, status=InvoiceStatus.PAID, description=f"{t.SHOP_WHAT_NEW}: {title}",
                )
                if price > 0:
                    await change_balance(
                        session, user.id, -price, reason=InvoiceKind.BOT_LICENSE.value,
                        description=invoice.description, invoice_id=invoice.id,
                    )
                service = await create_service(
                    session, user_id=user.id, kind=KIND, title=t.SERVICE_TITLE.format(plan=title)[:128],
                    price=price, status=ServiceStatus.PENDING,
                )
                invoice.service_id = service.id
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, kb.BsCB(action="plans")))
            return
        await session.commit()
        order = {
            "service_id": service.id,
            "customer_id": user.id,
            "customer_name": user.full_name or "",
            "days": days,
            "customer_paid": price,
            "status": "pending",
            "invoice_code": invoice.code,
        }
        await relay.save_relay_order(app, service.id, order)
        await render(
            call, app,
            f"✅ <b>سفارش لایسنس ربات شما ثبت شد (#{service.id})</b>\n\n"
            f"📦 پلن: <b>{esc(title)}</b> ({kb.kind(days)})\n"
            f"💰 مبلغ پرداختی: {money(price)}\n"
            f"🧾 کد پیگیری: <code>{esc(invoice.code)}</code>\n\n"
            "⏳ سفارش شما برای صدور لایسنس به مدیریت ارسال شد و پس از تایید، کد لایسنس به‌صورت خودکار برای شما ارسال می‌شود.",
            Kb().row(blue(common.BTN_MY_SERVICES, MenuCB(action="services"))).markup(),
        )
        handle = f" @{esc(user.username)}" if user.username else ""
        admin_kb = (
            Kb()
            .row(green("📤 ارسال به سازنده", kb.BlRelayCB(action="send", id=service.id)))
            .markup()
        )
        await notify_admins(
            bot, app,
            f"🤖 <b>سفارش جدید لایسنس ربات (#{service.id})</b>\n\n"
            f"👤 مشتری: {esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)\n"
            f"📦 پلن: <b>{esc(title)}</b> ({kb.kind(days)})\n"
            f"💰 مبلغ دریافتی: {money(price)}\n"
            f"🧾 فاکتور: <code>{esc(invoice.code)}</code>\n\n"
            "برای دریافت لایسنس از سازنده و تحویل خودکار به مشتری، روی «ارسال به سازنده» بزنید 👇",
            admin_kb,
        )
        return
    renew_of: Service | None = None
    bound: IssuedBotLicense | None = None
    if callback_data.svc:
        renew_of = await _own_service(session, user, callback_data.svc)
        bound = bl.service_bot(await bl.service_codes(session, renew_of.id)) if renew_of else None
        if renew_of is None or bound is None:
            await call.answer(t.RENEW_NOT_BOUND, show_alert=True)
            return
    title, days, price = plan.title, plan.days, final_price
    try:
        async with session.begin_nested():  # a short wallet leaves nothing behind
            invoice = await create_invoice(
                session, user_id=user.id, kind=InvoiceKind.BOT_LICENSE, method=PaymentMethod.WALLET, amount=price,
                status=InvoiceStatus.PAID,
                description=(t.SHOP_WHAT_RENEW if renew_of else t.SHOP_WHAT_NEW) + f": {title}",
            )
            if price > 0:
                await change_balance(
                    session, user.id, -price, reason=InvoiceKind.BOT_LICENSE.value,
                    description=invoice.description, invoice_id=invoice.id,
                )
            service = renew_of or await create_service(
                session, user_id=user.id, kind=KIND, title=t.SERVICE_TITLE.format(plan=title)[:128], price=price,
                status=ServiceStatus.PENDING,
            )
            invoice.service_id = service.id
            item = await bl.issue(
                app, session, bot_id=bound.bound_bot_id if bound else 0, days=days,
                deadline_days=RENEWAL_DEADLINE_DAYS if renew_of else DEADLINE_DAYS, admin_id=None,
                buyer_id=user.id, plan_id=plan.id, invoice_id=invoice.id, note=user.full_name or None,
                service_id=service.id, renewal=renew_of is not None,
            )
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        back = ServiceCB(kind=KIND.value, id=renew_of.id, action="renew") if renew_of else kb.BsCB(action="plans")
        await render(call, app, text, insufficient_balance(exc.missing, back))
        return
    invoice_code, service_id = invoice.code, service.id
    await session.commit()
    if renew_of is not None:
        service = await session.get(Service, service_id, populate_existing=True)
        text = t.RENEWED.format(expires=_expiry(app, service), code=item.code)
        markup = Kb().row(blue(t.BTN_BL_STATUS, ServiceCB(kind=KIND.value, id=service_id))).markup()
    else:
        from app.services import managed as msvc

        hosted_on = await msvc.enabled(app)
        text = t.CHOOSE_INSTALL_ENV.format(
            code=item.code,
            kind=kb.kind(days),
            deadline=jdatetime_str(item.activate_before, app.config.tz),
            hosted_note=t.CHOOSE_HOSTED_NOTE if hosted_on else "",
        )
        builder = (
            Kb()
            .row(green(t.BTN_SVC_HOST_GUIDE, ServiceCB(kind=KIND.value, id=service.id, action="hostguide")))
            .row(blue(t.BTN_INSTALL_SELF, ServiceCB(kind=KIND.value, id=service.id, action="guide")))
        )
        if hosted_on:
            builder.row(green(t.BTN_INSTALL_HOSTED, ServiceCB(kind=KIND.value, id=service.id, action="host")))
        builder.row(blue(common.BTN_MY_SERVICES, MenuCB(action="services")))
        markup = builder.markup()
    await render(call, app, text, markup)
    bot_line = ""
    if bound is not None:
        name = f"@{esc(bound.bound_username)} " if bound.bound_username else ""
        bot_line = t.SHOP_BOT_LINE.format(bot=f"{name}<code>{bound.bound_bot_id}</code>")
    handle = f" @{esc(user.username)}" if user.username else ""
    await notify_admins(bot, app, t.SHOP_ADMIN.format(
        what=t.SHOP_WHAT_RENEW if renew_of else t.SHOP_WHAT_NEW,
        user=f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)", title=esc(title), kind=kb.kind(days),
        price=money(price), invoice=esc(invoice_code), id=item.id, bot=bot_line,
        time=jdatetime_str(datetime.now(app.config.tz), app.config.tz),
    ))


# ---------------------------------------------------------------------------- «سرویس‌های من»


@router.callback_query(kb.BlRelayCB.filter(F.action == "send"))
async def cb_relay_send(
    call: CallbackQuery, callback_data: kb.BlRelayCB, app: App, session: AsyncSession, bot: Bot, is_admin: bool = False
) -> None:
    """Admin clicks «ارسال به سازنده» to forward a paid customer license order to the creator."""
    if not is_admin:
        await call.answer(common.ERROR, show_alert=True)
        return
    from app.services import relay

    order = await relay.get_relay_order(app, callback_data.id)
    if order is None:
        await call.answer("سفارش یافت نشد.", show_alert=True)
        return
    ok, updated, err = await relay.send_to_creator(app, session, bot, order)
    if not ok:
        await call.answer(err[:200], show_alert=True)
        return
    cost = int(updated.get("vendor_amount") or 0)
    pay_info = esc(str(updated.get("payment_info") or "هماهنگی با سازنده"))
    await render(
        call, app,
        f"📤 <b>درخواست برای سازنده ارسال شد! (#{updated.get('request_id')})</b>\n\n"
        f"🛍 سفارش مشتری: #{updated['service_id']}\n"
        f"⏳ مدت: {kb.kind(int(updated.get('days') or 0))}\n"
        f"💰 هزینه قابل پرداخت به سازنده: <b>{money(cost) if cost else 'طبق توافق'}</b>\n"
        f"💳 اطلاعات تماس / پرداخت سازنده: {pay_info}\n\n"
        "پس از پرداخت و تایید سازنده، با زدن دکمه زیر لایسنس دریافت و به‌صورت خودکار به مشتری تحویل داده می‌شود 👇",
        Kb().row(green("🔄 بررسی پرداخت و تحویل خودکار", kb.BlRelayCB(action="poll", id=int(updated["service_id"])))).markup(),
    )


@router.callback_query(kb.BlRelayCB.filter(F.action == "poll"))
async def cb_relay_poll(
    call: CallbackQuery, callback_data: kb.BlRelayCB, app: App, session: AsyncSession, bot: Bot, is_admin: bool = False
) -> None:
    """Admin polls creator status; once issued, license is auto-delivered to the customer."""
    if not is_admin:
        await call.answer(common.ERROR, show_alert=True)
        return
    from app.services import relay

    order = await relay.get_relay_order(app, callback_data.id)
    if order is None:
        await call.answer("سفارش یافت نشد.", show_alert=True)
        return
    ok, status, updated = await relay.poll_creator(app, session, bot, order)
    if not ok:
        await call.answer("خطا در بررسی وضعیت از سرور سازنده.", show_alert=True)
        return
    if status == "issued":
        await session.commit()
        code = str(updated.get("license_code") or "")
        days = int(updated.get("days") or 0)
        paid = int(updated.get("customer_paid") or 0)
        cust_name = esc(str(updated.get("customer_name") or updated.get("customer_id") or "—"))
        cust_id = int(updated.get("customer_id") or 0)
        when = jdatetime_str(datetime.now(), app.config.tz)
        builder = Kb()
        if code:
            builder.row(green("📋 کپی کد لایسنس", copy_text=code))
        builder.row(blue(common.BTN_HOME, MenuCB(action="home")))
        await render(
            call, app,
            "✅ <b>لایسنس دریافت و به‌صورت خودکار برای مشتری ارسال شد!</b>\n\n"
            f"🧾 شماره سفارش: <b>#{updated['service_id']}</b>\n"
            f"👤 مشتری: {cust_name} (<code>{cust_id}</code>)\n"
            f"⏳ مدت لایسنس: <b>{kb.kind(days)}</b>\n"
            f"💰 مبلغ سفارش: {money(paid)}\n"
            f"📅 زمان تحویل: {when}\n\n"
            f"🔑 کد لایسنس تحویل‌شده:\n<code>{esc(code)}</code>",
            builder.markup(),
        )
    elif status == "rejected":
        await render(
            call, app,
            f"❌ <b>درخواست توسط سازنده رد شد.</b>\nعلت: {esc(updated.get('reject_reason') or '—')}",
            Kb().row(blue(common.BTN_HOME, MenuCB(action="home"))).markup(),
        )
    else:
        await call.answer("⏳ هنوز در انتظار تایید پرداخت توسط سازنده است.", show_alert=True)


async def _own_service(session: AsyncSession, user: User, service_id: int) -> Service | None:
    service = await session.get(Service, service_id)
    if service is None or service.user_id != user.id or service.kind != KIND.value:
        return None
    return service


def _expiry(app: App, service: Service) -> str:
    if service.status == ServiceStatus.PENDING.value:
        return t.NONE
    return jdatetime_str(service.expires_at, app.config.tz) if service.expires_at else t.PERMANENT


def _remaining(service: Service) -> str:
    if service.status in (ServiceStatus.PENDING.value, ServiceStatus.SUSPENDED.value):
        return t.NONE
    if service.expires_at is None:
        return t.PERMANENT
    delta = service.expires_at - bl.now()
    if delta.total_seconds() <= 0:
        return t.NONE
    return t.REMAINING.format(days=delta.days, hours=delta.seconds // 3600)


async def _relay_item(app: App, service: Service):
    """Build an issued-license-compatible object from downstream `K.RELAY_ORDERS` when present."""
    from types import SimpleNamespace
    from datetime import timedelta, timezone
    from app.services import relay

    order = await relay.get_relay_order(app, service.id)
    if not order or not order.get("license_code"):
        return None
    days = int(order.get("days") or 0)
    delivered_at = order.get("delivered_at")
    try:
        base_dt = datetime.fromisoformat(str(delivered_at)) if delivered_at else service.created_at
    except ValueError:
        base_dt = service.created_at
    if base_dt.tzinfo is None:
        base_dt = base_dt.replace(tzinfo=timezone.utc)
    return SimpleNamespace(
        code=str(order["license_code"]),
        days=days,
        activate_before=base_dt + timedelta(days=7),
        bound_bot_id=None,
        bound_username=None,
        bound_at=None,
        renewal=False,
        install_command=str(order.get("install_command") or ""),
    )


async def service_view(app: App, session: AsyncSession, service: Service) -> tuple[str, object]:
    await bl.recompute_service(session, service.id)
    codes = await bl.service_codes(session, service.id)
    relay_item = None if codes else await _relay_item(app, service)
    first = bl.service_bot(codes)
    bot_text = t.NONE
    if first is not None:
        name = f"@{esc(first.bound_username)} " if first.bound_username else ""
        bot_text = f"{name}<code>{first.bound_bot_id}</code>"
    if service.status == ServiceStatus.SUSPENDED.value:
        hint = t.SERVICE_HINT_REVOKED
    elif relay_item is not None:
        hint = f"🔑 کد لایسنس آماده است:\n<code>{esc(relay_item.code)}</code>"
    elif first is None:
        hint = t.SERVICE_HINT_PENDING
    else:
        hint = t.SERVICE_HINT_ACTIVE
    code_count = len(codes) if codes else (1 if relay_item is not None else 0)
    text = t.SERVICE_VIEW.format(
        title=esc(service.title), status=common.SERVICE_STATUS.get(service.status, service.status), bot=bot_text,
        activated=jdatetime_str(first.bound_at, app.config.tz) if first and first.bound_at else t.NONE,
        expires=_expiry(app, service), remaining=_remaining(service), codes=code_count, hint=hint,
    )
    markup = Kb()
    if relay_item is not None:
        markup.row(green("📋 کپی کد لایسنس", copy_text=relay_item.code))
    if first is not None and service.status != ServiceStatus.SUSPENDED.value:
        markup.row(green(t.BTN_SVC_RENEW, ServiceCB(kind=KIND.value, id=service.id, action="renew")))
    if codes or relay_item is not None:
        markup.row(green(t.BTN_SVC_HOST_GUIDE, ServiceCB(kind=KIND.value, id=service.id, action="hostguide")))
        markup.row(blue(t.BTN_SVC_GUIDE, ServiceCB(kind=KIND.value, id=service.id, action="guide")))
    # Offer "host it on our server" when the add-on is on, the license is active, and it isn't hosted yet.
    from app.db.models import ManagedBot
    from app.db.models import managed as mstates
    from app.services import managed as msvc
    if service.status != ServiceStatus.SUSPENDED.value and await msvc.enabled(app):
        hosted = await session.scalar(
            select(ManagedBot).where(ManagedBot.service_id == service.id,
                                     ManagedBot.status != mstates.STATUS_REMOVED).limit(1)
        )
        if hosted is None:
            markup.row(green(t.BTN_SVC_HOST, ServiceCB(kind=KIND.value, id=service.id, action="host")))
        else:
            markup.row(blue(t.BTN_SVC_HOSTED, ServiceCB(kind=KIND.value, id=service.id, action="host")))
    markup.back(MenuCB(action="services"))
    return text, markup.markup()


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "view")))
async def cb_service(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    text, markup = await service_view(app, session, service)
    await session.commit()
    await render(call, app, text, markup)


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "guide")))
async def cb_guide(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    codes = await bl.service_codes(session, service.id)
    first = next((c for c in codes if not c.renewal), codes[0]) if codes else await _relay_item(app, service)
    if first is None:
        await call.answer("⏳ کد لایسنس هنوز صادر نشده است.", show_alert=True)
        return
    if codes:
        guide_text = delivery_text(app, first)
        cmd = licserver.install_command(app) if hasattr(first, "id") else ""
    else:
        cmd = getattr(first, "install_command", "") or ""
        guide_text = t.DELIVERY.format(
            code=first.code,
            kind=kb.kind(first.days),
            deadline=jdatetime_str(first.activate_before, app.config.tz),
            command=t.DELIVERY_COMMAND.format(command=esc(cmd)) if cmd else t.DELIVERY_NO_COMMAND,
        )
    builder = Kb().row(green("📋 کپی کد لایسنس", copy_text=first.code))
    if cmd:
        builder.row(blue("📋 کپی دستور نصب لینوکس", copy_text=cmd))
    builder.back(ServiceCB(kind=KIND.value, id=service.id))
    await render(call, app, guide_text, builder.markup())


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "hostguide")))
async def cb_host_guide(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    codes = await bl.service_codes(session, service.id)
    first = next((c for c in codes if not c.renewal), codes[0]) if codes else await _relay_item(app, service)
    if first is None:
        await call.answer("⏳ کد لایسنس هنوز صادر نشده است.", show_alert=True)
        return
    builder = Kb().row(green("📋 کپی کد لایسنس", copy_text=first.code))
    if codes:
        builder.row(green(t.BTN_DOWNLOAD_HOST_ZIP, ServiceCB(kind=KIND.value, id=service.id, action="hostzip")))
        guide_text = host_delivery_text(app, first)
    else:
        from urllib.parse import quote as url_quote

        server = (app.config.license_server or "").strip().rstrip("/")
        zip_url = f"{server}/host-package.zip?code={url_quote(first.code, safe='')}" if server else ""
        guide_text = t.HOST_DELIVERY.format(
            code=first.code,
            kind=kb.kind(first.days),
            deadline=jdatetime_str(first.activate_before, app.config.tz),
            zip_line=t.HOST_ZIP_LINK.format(url=esc(zip_url)) if zip_url else t.DELIVERY_NO_COMMAND,
        )
    builder.back(ServiceCB(kind=KIND.value, id=service.id))
    await render(call, app, guide_text, builder.markup())


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "hostzip")))
async def cb_host_zip(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User, bot: Bot) -> None:
    service = await _own_service(session, user, callback_data.id)
    codes = await bl.service_codes(session, service.id) if service else []
    if service is None or not codes:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    first = next((c for c in codes if not c.renewal), codes[0])
    await call.answer()
    ok = await send_host_package(app, bot, user.id, first, session)
    await session.commit()
    await bot.send_message(user.id, t.HOST_PKG_SENT if ok else t.HOST_PKG_ERROR)


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "host")))
async def cb_host(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User,
                  state: FSMContext) -> None:
    """Customer asks the seller to host this bot-license's bot on the seller's server."""
    from app.db.models import ManagedBot
    from app.db.models import managed as mstates
    from app.services import managed as msvc

    await state.clear()
    service = await _own_service(session, user, callback_data.id)
    if service is None or service.status == ServiceStatus.SUSPENDED.value:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    if not await msvc.enabled(app):
        await call.answer(t.HOST_DISABLED, show_alert=True)
        return
    hosted = await session.scalar(
        select(ManagedBot).where(ManagedBot.service_id == service.id,
                                 ManagedBot.status != mstates.STATUS_REMOVED).limit(1)
    )
    if hosted is not None:
        # Open a full status screen (not a popup — popups can't render HTML, which leaked the tags).
        tz = app.config.tz
        username = f"@{hosted.bot_username}" if hosted.bot_username else "—"
        seen = f"🕒 آخرین فعالیت: {jdatetime_str(hosted.last_seen_at, tz)}\n" if hosted.last_seen_at else ""
        expiry = f"📅 اعتبار میزبانی تا: {jdatetime_str(hosted.expires_at, tz)}\n" if hosted.expires_at else ""
        text = t.HOST_STATUS.format(
            username=username,
            status=t.HOST_STATUS_FA.get(hosted.status, hosted.status),
            seen=seen, expiry=expiry,
        )
        await render(call, app, text, Kb().back(ServiceCB(kind=KIND.value, id=service.id)).markup())
        return
    if await msvc.at_capacity(app, session):
        await call.answer(t.HOST_FULL, show_alert=True)
        return
    await state.update_data(host_service=service.id)
    await state.set_state(HostForm.token)
    await render(call, app, t.HOST_PROMPT, Kb().back(ServiceCB(kind=KIND.value, id=service.id)).markup())


@router.message(HostForm.token, F.text)
async def host_token(message: Message, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    from app.db.models import managed as mstates
    from app.services import managed as msvc

    data = await state.get_data()
    service = await _own_service(session, user, int(data.get("host_service") or 0))
    if service is None:
        await state.clear()
        return
    try:
        bot_id, username = await msvc.validate_token(app, message.text or "")
    except msvc.ManagedError:
        await message.answer(t.HOST_BAD_TOKEN)
        return
    codes = await bl.service_codes(session, service.id)
    bound = bl.service_bot(codes)
    if bound is not None and bound.bound_bot_id and bot_id and int(bound.bound_bot_id) != int(bot_id):
        await message.answer(t.HOST_WRONG_BOT)
        return
    await state.clear()
    if await msvc.at_capacity(app, session):
        await message.answer(t.HOST_FULL)
        return
    code = next((c.code for c in codes if not c.renewal), (codes[0].code if codes else None))
    m = await msvc.create(
        app, session, token=(message.text or "").strip(), admin_telegram_id=user.id,
        bot_id=int(bot_id or 0), bot_username=username, owner_id=user.id, service_id=service.id,
        license_id=(bound.id if bound else None), license_code=code,
    )
    if msvc.agent_ready(app):
        import contextlib
        with contextlib.suppress(OSError):
            await msvc.provision(app, m, by=user.id)
    else:
        m.status = mstates.STATUS_PENDING
    await message.answer(t.HOST_DONE.format(status=t.HOST_STATUS_FA.get(m.status, m.status)),
                         reply_markup=Kb().row(blue(common.BTN_VIEW_SERVICE,
                                                    ServiceCB(kind=KIND.value, id=service.id))).markup())


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "renew")))
async def cb_renew(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User,
                   state: FSMContext) -> None:
    await state.clear()
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    if bl.service_bot(await bl.service_codes(session, service.id)) is None:
        await call.answer(t.RENEW_NOT_BOUND, show_alert=True)
        return
    plans = await active_plans(session)
    if not plans:
        await render(call, app, t.SHOP_EMPTY, Kb().back(ServiceCB(kind=KIND.value, id=service.id)).markup())
        return
    text = t.RENEW_PLANS.format(expires=_expiry(app, service), balance=money(user.balance))
    await render(call, app, text, kb.shop_plans(plans, svc=service.id))
