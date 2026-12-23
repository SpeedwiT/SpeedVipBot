"""/start, the main menu, account info, the "my services" list and the force-join check."""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import BotLicensePlan, Category, Service, User
from app.filters import IsPrivate
from app.keyboards.common import AdminCB, ForceJoinCB, MenuCB, ServiceCB
from app.middlewares.base import force_join_keyboard, missing_channels
from app.services import botlicense
from app.services import custom_buttons as cb_svc
from app.services import force_join as force_join_svc
from app.services import menu_items
from app.services import virtual as virtual_shop
from app.services import vps as vps_shop
from app.services.notify import safe_send
from app.services.settings import K
from app.texts import common
from app.texts import botlicense as botlicense_texts
from app.texts import virtual as virtual_texts
from app.ui import rich as rich_ui
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdate
from app.utils.text import esc, fit, money

router = Router(name="user.start")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

SERVICES_PAGE = 10


async def main_menu_markup(app: App, session: AsyncSession, is_admin: bool) -> InlineKeyboardMarkup:
    test_enabled, domain_enabled, referral_enabled = (
        await app.settings.get(K.TEST_ENABLED),
        await app.settings.get(K.DOMAIN_ENABLED),
        await app.settings.get(K.REFERRAL_ENABLED),
    )
    featured = (
        await session.execute(
            select(Category)
            .where(Category.is_featured.is_(True), Category.is_active.is_(True))
            .order_by(Category.sort_order, Category.id)
        )
    ).scalars().all()
    virtual_enabled = bool(await virtual_shop.shop_categories(session))
    host_available = await vps_shop.has_host_plans(session)
    off = await menu_items.disabled(app)

    def on(key: str, *, extra: bool = True) -> bool:
        return extra and key not in off

    kb = Kb()
    for category in featured:
        kb.row(green(f"خرید {category.title} {category.icon or '⭐️'}", MenuCB(action="cat", arg=category.id)))
    # Shop buttons auto-pack two per row so the layout never leaves a gap when one is hidden
    # (e.g. no host plans, or domain/test turned off).
    shop_buttons = [
        btn
        for btn in (
            green(common.BTN_BUY_VPN, MenuCB(action="buy")) if on("vpn") else None,
            green(common.BTN_TEST, MenuCB(action="test")) if on("test", extra=test_enabled) else None,
            green(common.BTN_BUY_VPS, MenuCB(action="vps")) if on("vps") else None,
            green(common.BTN_BUY_HOST, MenuCB(action="host")) if on("host", extra=host_available) else None,
            green(common.BTN_BUY_DOMAIN, MenuCB(action="domain")) if on("domain", extra=domain_enabled) else None,
            green(common.BTN_BUY_RESELLER, MenuCB(action="reseller")) if on("reseller") else None,
            green(virtual_texts.BTN_VIRTUAL, MenuCB(action="virtual")) if on("virtual", extra=virtual_enabled) else None,
        )
        if btn is not None
    ]
    custom_top = await cb_svc.list_nodes(app, parent_id=None, active_only=True)
    from app.handlers.user.custom_buttons import UcmbCB

    custom_half = [
        cb_svc.build_node_button(n, UcmbCB(action="open", id=int(n["id"])))
        for n in custom_top
        if str(n.get("layout") or "half") != "full"
    ]
    custom_full = [
        cb_svc.build_node_button(n, UcmbCB(action="open", id=int(n["id"])))
        for n in custom_top
        if str(n.get("layout") or "half") == "full"
    ]
    shop_buttons.extend(custom_half)
    kb.rows(shop_buttons, width=2)
    for btn in custom_full:
        kb.row(btn)
    kb.row(red(common.BTN_MY_SERVICES, MenuCB(action="services")) if on("services") else None)
    kb.row(
        blue(common.BTN_RENEW, MenuCB(action="renew")) if on("renew") else None,
        blue(common.BTN_WALLET, MenuCB(action="wallet")) if on("wallet") else None,
    )
    kb.row(
        blue(common.BTN_REFERRAL, MenuCB(action="referral")) if on("referral", extra=referral_enabled) else None,
        blue(common.BTN_ACCOUNT, MenuCB(action="account")) if on("account") else None,
    )
    kb.row(
        green(common.BTN_TUTORIALS, MenuCB(action="tutorials")) if on("tutorials") else None,
        green(common.BTN_SUPPORT, MenuCB(action="support")) if on("support") else None,
    )
    # Bot shop and "open website" sit side by side on one row.
    from app.ui.buttons import button
    bot_shop_btn = None
    if await session.scalar(
        select(BotLicensePlan.id).where(BotLicensePlan.is_active.is_(True)).limit(1)
    ):
        bot_shop_btn = green(botlicense_texts.BTN_SHOP_MENU, MenuCB(action="botlic"))
    site_url = str(await app.settings.get(K.SITE_URL) or "").strip()
    site_on = botlicense.is_vendor(app) or bool(await app.settings.get(K.BOT_SITE_ENABLED))
    site_btn = button(common.BTN_OPEN_SITE, url=site_url) if (site_url and site_on) else None
    kb.row(bot_shop_btn, site_btn)
    if bool(await app.settings.get(K.LIVE_RATES_ENABLED)) and on("rates"):
        kb.row(blue("💱 نرخ لحظه‌ای ارز و طلا", MenuCB(action="rates")))
    if is_admin:
        kb.row(blue(common.BTN_ADMIN, AdminCB(section="home")))
    return kb.markup()


async def main_menu_text(app: App, user: User | None = None, *, active_services: int | None = None) -> str:
    welcome, shop = await app.settings.get(K.WELCOME_TEXT), await app.settings.get(K.SHOP_NAME)
    if user is not None and await app.settings.get(K.RICH_UI_ENABLED):
        base = common.MAIN_MENU_RICH.format(
            shop=esc(shop),
            name=esc(user.full_name or "کاربر"),
            welcome=welcome,
            balance=money(user.balance),
            active=int(active_services or 0),
            user_id=user.id,
            version=__version__,
        )
        if "👇" not in welcome:
            base += common.MAIN_MENU_PROMPT
        return base
    return welcome + common.MAIN_MENU_FOOTER.format(shop=esc(shop), version=__version__)


async def _resolve_user_and_active(
    event: Message | CallbackQuery, session: AsyncSession, user: User | None
) -> tuple[User | None, int]:
    resolved = user
    if resolved is None and getattr(event, "from_user", None) is not None:
        resolved = await session.get(User, event.from_user.id)
    if resolved is None:
        return None, 0
    active = (
        await session.execute(
            select(func.count(Service.id)).where(
                Service.user_id == resolved.id,
                Service.status == ServiceStatus.ACTIVE.value,
            )
        )
    ).scalar_one()
    return resolved, int(active or 0)


async def show_main_menu(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    is_admin: bool,
    user: User | None = None,
) -> None:
    from app.handlers.user import keyboard_mode

    markup = await main_menu_markup(app, session, is_admin)
    resolved_user, active_count = (
        await _resolve_user_and_active(event, session, user)
        if await app.settings.get(K.RICH_UI_ENABLED)
        else (user, 0)
    )
    text = await main_menu_text(app, resolved_user, active_services=active_count)
    if await keyboard_mode.is_reply_mode(app):
        await keyboard_mode.show_home_reply(event, app, text, keyboard_mode.entries_from_markup(markup))
    else:
        await render(event, app, text, markup)


async def _attach_referrer(bot: Bot, session: AsyncSession, user: User, payload: str) -> None:
    try:
        referrer_id = int(payload.removeprefix("ref_"))
    except ValueError:
        return
    if referrer_id == user.id or user.referred_by is not None:
        return
    referrer = await session.get(User, referrer_id)
    if referrer is None:
        return
    user.referred_by = referrer_id
    await session.flush()
    await safe_send(
        bot,
        referrer_id,
        f"🎉 کاربر جدید <b>{esc(user.full_name or user.id)}</b> با لینک دعوت شما عضو ربات شد.\n"
        "از هر خرید این کاربر، پورسانت به کیف پول شما اضافه می‌شود.",
    )


async def leave_form(message: Message, state: FSMContext) -> None:
    """Clear the form; a form that showed a reply keyboard (the phone step of card verification) also removes it."""
    from app.handlers.user.kyc import remove_phone_keyboard
    from app.states.wallet import KycForm

    current = await state.get_state()
    await state.clear()
    if current == KycForm.phone.state:
        await remove_phone_keyboard(message)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    user: User,
    is_admin: bool,
    is_new_user: bool = False,
) -> None:
    await leave_form(message, state)
    payload = (command.args or "").strip()
    if payload.startswith("st_"):
        parts = payload[3:].split("_")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            import asyncio as _asyncio
            import contextlib as _ctx
            from datetime import datetime, timezone
            from aiogram.types import BufferedInputFile
            from app.services.speedtest_render import SpeedtestReport, render_speedtest_png, resolve_speedtest_url

            dl = round(int(parts[0]) / 10.0, 1)
            ul = round(int(parts[1]) / 10.0, 1)
            ping = round(int(parts[2]) / 10.0, 1)
            jit = round(int(parts[3]) / 10.0, 1)
            brand_name, bot_handle = "Speed iT", "@SpeediT_Bot"
            with _ctx.suppress(Exception):
                me = await message.bot.me()
                brand_name = (me.first_name or "Speed iT").strip()
                bot_handle = f"@{me.username}" if me.username else "@SpeediT_Bot"
            rep = SpeedtestReport(
                title="Client Network Speedtest",
                client_ip="",
                isp_name="User Device",
                country_cc="",
                country_label="Live Device",
                download_mbps=dl,
                upload_mbps=ul,
                ping_ms=ping,
                jitter_ms=jit,
                timestamp_str=datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC"),
                brand_name=brand_name,
                bot_handle=bot_handle,
                config_label="User Device · Live",
            )
            st_url = await resolve_speedtest_url(app)
            kb = Kb().row(green("🔄 تست مجدد", web_app=st_url)).markup() if st_url else None
            caption = (
                f"⚡️ <b>گزارش اسپید تست اینترنت شما</b>\n\n"
                f"📥 دانلود: <b>{dl:.1f} Mbps</b>\n"
                f"📤 آپلود: <b>{ul:.1f} Mbps</b>\n"
                f"🏓 پینگ: <b>{ping:.1f} ms</b> · جیتر: <b>{jit:.1f} ms</b>\n\n"
                f"🤖 <b>Bot:</b> {esc(bot_handle)}"
            )
            try:
                png_bytes = await _asyncio.to_thread(render_speedtest_png, rep)
                await message.answer_photo(
                    photo=BufferedInputFile(png_bytes, filename="speedtest-report.png"),
                    caption=caption,
                    reply_markup=kb,
                )
            except Exception:
                await message.answer(caption, reply_markup=kb)
            return
    if is_new_user and payload.startswith("ref_") and await app.settings.get(K.REFERRAL_ENABLED):
        await _attach_referrer(message.bot, session, user, payload)
    # A channel-post button deep link (?start=go-<section>): open that section directly, after the
    # main menu so the "home" back button always works.
    from app.services import deeplink

    target = deeplink.target_of(payload)
    if target is not None and target != "menu":
        from app.services import rules as rules_svc
    from app.handlers.user.rules import RulesCB

    if not is_admin and await rules_svc.is_enabled(app) and not await rules_svc.has_accepted(app, user.id):
        extra_home = None if await rules_svc.is_forced(app) else MenuCB(action="home")
        await render(
            message,
            app,
            await rules_svc.rules_text(app),
            await rules_svc.accept_markup(app, RulesCB(action="accept"), extra_home=extra_home),
        )
        return
    await show_main_menu(message, app, session, is_admin)
        with __import__("contextlib").suppress(Exception):
            if await deeplink.open(target, message, app, session, user, state, message.bot):
                return
        return
    from app.services import rules as rules_svc
    from app.handlers.user.rules import RulesCB

    if not is_admin and await rules_svc.is_enabled(app) and not await rules_svc.has_accepted(app, user.id):
        extra_home = None if await rules_svc.is_forced(app) else MenuCB(action="home")
        await render(
            message,
            app,
            await rules_svc.rules_text(app),
            await rules_svc.accept_markup(app, RulesCB(action="accept"), extra_home=extra_home),
        )
        return
    await show_main_menu(message, app, session, is_admin)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext, app: App, session: AsyncSession, is_admin: bool) -> None:
    await leave_form(message, state)
    from app.services import rules as rules_svc
    from app.handlers.user.rules import RulesCB

    if not is_admin and await rules_svc.is_enabled(app) and not await rules_svc.has_accepted(app, user.id):
        extra_home = None if await rules_svc.is_forced(app) else MenuCB(action="home")
        await render(
            message,
            app,
            await rules_svc.rules_text(app),
            await rules_svc.accept_markup(app, RulesCB(action="accept"), extra_home=extra_home),
        )
        return
    await show_main_menu(message, app, session, is_admin)


@router.callback_query(MenuCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, is_admin: bool) -> None:
    await state.clear()
    await show_main_menu(call, app, session, is_admin)


@router.callback_query(MenuCB.filter(F.action == "account"))
async def cb_account(call: CallbackQuery, app: App, session: AsyncSession, user: User) -> None:
    total, active = (
        await session.execute(
            select(
                func.count(Service.id),
                func.count(Service.id).filter(Service.status == ServiceStatus.ACTIVE.value),
            ).where(Service.user_id == user.id)
        )
    ).one()
    referrals = (await session.execute(select(func.count()).where(User.referred_by == user.id))).scalar_one()
    from app.handlers.user.kyc import account_line
    from app.services import phone_verify

    kyc_extra = await account_line(app, session, user.id)
    phone = await phone_verify.get_phone(app, user.id)
    phone_display = f"<code>{esc(phone)}</code>" if phone else "ثبت نشده"
    if await app.settings.get(K.RICH_UI_ENABLED):
        info_rows: list[tuple[str, str]] = [
            ("🆔 شناسه کاربری", f"<code>{user.id}</code>"),
            ("👤 نام", esc(user.full_name or "—")),
            ("🏷 نام کاربری", f"@{esc(user.username)}" if user.username else "تنظیم نشده"),
            ("📱 شماره تماس", phone_display),
            ("📅 تاریخ عضویت", jdate(user.created_at, app.config.tz)),
        ]
        stats_rows: list[tuple[str, str]] = [
            ("💰 موجودی کیف پول", money(user.balance)),
            ("🛍 سرویس‌های فعال", f"{active} از {total}"),
            ("👥 زیرمجموعه‌ها", f"{referrals} نفر"),
        ]
        parts = [
            rich_ui.heading("👤 حساب کاربری"),
            rich_ui.kv_table(info_rows),
            rich_ui.heading("📊 خلاصه فعالیت حساب"),
            rich_ui.kv_table(stats_rows),
        ]
        if kyc_extra.strip():
            parts.append(rich_ui.quote(kyc_extra.strip()))
        text = "\n\n".join(parts)
    else:
        text = (
            common.ACCOUNT.format(
                user_id=user.id,
                name=esc(user.full_name or "—"),
                balance=money(user.balance),
                active=active,
                total=total,
                referrals=referrals,
                joined=jdate(user.created_at, app.config.tz),
            )
            + f"\n📱 شماره تماس: {phone_display}"
            + kyc_extra
        )
    kb = Kb().row(blue(common.BTN_WALLET, MenuCB(action="wallet"))).back(MenuCB(action="home"))
    await render(call, app, text, kb.markup())


def _service_label(service: Service) -> str:
    icon = common.SERVICE_KIND.get(service.kind, "•")
    status = common.SERVICE_STATUS.get(service.status, service.status).split(" ")[0]
    return fit(f"{status} {service.title} {icon}", 32)


async def show_services(event, app: App, session: AsyncSession, user: User, page: int = 0) -> None:
    page = max(0, page)
    query = (
        select(Service)
        .where(Service.user_id == user.id, Service.status != ServiceStatus.CANCELLED.value)
        .order_by(Service.id.desc())
    )
    services = (await session.execute(query.offset(page * SERVICES_PAGE).limit(SERVICES_PAGE + 1))).scalars().all()
    if not services and page == 0:
        kb = Kb().row(green(common.BTN_BUY_VPN, MenuCB(action="buy"))).back(MenuCB(action="home"))
        if await app.settings.get(K.RICH_UI_ENABLED):
            empty_text = "\n\n".join([
                rich_ui.heading("🌍 سرویس‌های من"),
                rich_ui.kv_table([
                    ("✅ سرویس‌های فعال", "0 سرویس"),
                    ("📦 مجموع سرویس‌ها", "0 مورد"),
                ]),
                rich_ui.quote(common.NO_SERVICES),
            ])
        else:
            empty_text = common.NO_SERVICES
        await render(event, app, empty_text, kb.markup())
        return
    kb = Kb()
    for service in services[:SERVICES_PAGE]:
        kb.row(blue(_service_label(service), ServiceCB(kind=service.kind, id=service.id)))
    kb.row(
        blue(common.BTN_PREV, MenuCB(action="services", arg=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, MenuCB(action="services", arg=page + 1)) if len(services) > SERVICES_PAGE else None,
    )
    kb.back(MenuCB(action="home"))
    if await app.settings.get(K.RICH_UI_ENABLED):
        total, active, pending = (
            await session.execute(
                select(
                    func.count(Service.id),
                    func.count(Service.id).filter(Service.status == ServiceStatus.ACTIVE.value),
                    func.count(Service.id).filter(Service.status == ServiceStatus.PENDING.value),
                ).where(Service.user_id == user.id, Service.status != ServiceStatus.CANCELLED.value)
            )
        ).one()
        list_rows = [
            [
                f"{common.SERVICE_KIND.get(s.kind, '•')} {esc(fit(s.title, 26))}",
                common.SERVICE_STATUS.get(s.status, esc(s.status)),
            ]
            for s in services[:SERVICES_PAGE]
        ]
        parts = [
            rich_ui.heading("🌍 سرویس‌های من"),
            rich_ui.kv_table([
                ("✅ سرویس‌های فعال", f"<b>{active} سرویس</b>"),
                ("⏳ در انتظار", f"<b>{pending} مورد</b>"),
                ("📦 مجموع سرویس‌ها", f"<b>{total} مورد</b>"),
            ]),
            rich_ui.grid_table(["🛍 سرویس", "📊 وضعیت"], list_rows),
            rich_ui.quote("برای مدیریت هر سرویس روی آن بزنید 👇"),
        ]
        title = "\n\n".join(parts)
    else:
        title = common.MY_SERVICES_TITLE
    await render(event, app, title, kb.markup())


@router.callback_query(MenuCB.filter(F.action == "rates"))
async def cb_live_rates(call: CallbackQuery, callback_data: MenuCB, app: App) -> None:
    from datetime import datetime, timezone

    from aiogram.exceptions import TelegramBadRequest

    from app.services import live_rates
    from app.utils.jalali import to_jalali

    force = callback_data.arg == 1
    if force:
        with contextlib.suppress(TelegramBadRequest):
            await call.answer("🔄 در حال دریافت نرخ لحظه‌ای...")
    items = await live_rates.fetch_live_rates(app, force=force)
    now_str = to_jalali(datetime.now(timezone.utc)).strftime("%Y/%m/%d - %H:%M:%S")
    if not items:
        text = (
            "💱 <b>نرخ لحظه‌ای ارز، طلا و سکه</b>\n\n"
            "⚠️ در حال حاضر دریافت نرخ زنده با اختلال موقت مواجه شد. لطفاً چند لحظه بعد دوباره تلاش کنید."
        )
    else:
        rows = [[item.title, item.price_text, live_rates.trend_badge(item)] for item in items]
        text = "\n\n".join([
            rich_ui.heading("💱 نرخ لحظه‌ای ارز، طلا و سکه"),
            rich_ui.grid_table(["💎 عنوان", "💰 قیمت", "📊 تغییر"], rows),
            rich_ui.kv_table([("🕒 آخرین بروزرسانی", now_str)]),
        ])
    markup = (
        Kb()
        .row(green("🔄 بروزرسانی لحظه‌ای", MenuCB(action="rates", arg=1)))
        .back(MenuCB(action="home"), common.BTN_BACK)
        .markup()
    )
    await render(call, app, text, markup)


@router.callback_query(MenuCB.filter(F.action == "services"))
async def cb_services(call: CallbackQuery, callback_data: MenuCB, app: App, session: AsyncSession, user: User) -> None:
    await show_services(call, app, session, user, page=callback_data.arg)


@router.callback_query(ForceJoinCB.filter())
async def cb_force_join_check(
    call: CallbackQuery, bot: Bot, app: App, session: AsyncSession, user: User, is_admin: bool
) -> None:
    missing = await missing_channels(app, bot, session, user.id, use_cache=False)
    if missing:
        await call.answer(common.NOT_JOINED_YET, show_alert=True)
        prompt = common.FORCE_JOIN_SUSPENDED_SCREEN if user.force_join_suspended else common.FORCE_JOIN
        if isinstance(call.message, Message):
            with contextlib.suppress(TelegramAPIError):
                await call.message.edit_text(prompt, reply_markup=force_join_keyboard(missing))
        return
    was_suspended = user.force_join_suspended
    await force_join_svc.restore_user_from_force_join(app, session, user)
    if was_suspended:
        with contextlib.suppress(TelegramAPIError):
            await call.answer(common.FORCE_JOIN_REACTIVATED_TOAST, show_alert=True)
    await show_main_menu(call, app, session, is_admin)


__all__ = ["main_menu_markup", "main_menu_text", "router", "show_main_menu"]
