"""General settings (section='settings'): shop name, welcome text, support group, support username,
maintenance, force-join toggle, button color mode and expiry reminder days.

Owner: feature F.
"""

from __future__ import annotations

import contextlib
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.home import claim_once, new_token
from app.keyboards import admin as kb
from app.keyboards.admin import ColorModeCB, SettingsCB
from app.keyboards.common import AdminCB
from app.services.notify import safe_send
from app.services.settings import DEFAULT_WELCOME, K
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.emoji import COLOR_MODES
from app.ui.screen import render
from app.utils.text import esc, parse_int

router = Router(name="admin.settings")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

SHOP_MIN, SHOP_MAX = 2, 40
WELCOME_MAX = 3500
REMINDER_MIN, REMINDER_MAX, REMINDER_LIMIT = 1, 60, 6
SUPPORT_RE = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{4,31})$")

# Cancel targets (SettingsCB(action="cancel", arg=...)).
TO_HOME, TO_WELCOME, TO_GROUP, TO_SUPPORT, TO_REMINDERS = 0, 1, 2, 3, 4


def _cancel(target: int = TO_HOME) -> SettingsCB:
    return SettingsCB(action="cancel", arg=target)


def reminder_days_text(days: list[int]) -> str:
    """[3, 1] -> '3 و 1 روز مانده'."""
    values = sorted({int(d) for d in days if int(d) > 0}, reverse=True)
    if not values:
        return t.REMINDERS_DISABLED
    return t.REMINDERS_FORMAT.format(days=" و ".join(str(d) for d in values))


async def _reminder_days(app: App) -> list[int]:
    return sorted({int(d) for d in (await app.settings.get(K.EXPIRY_REMINDER_DAYS) or []) if int(d) > 0}, reverse=True)


async def _expired(call: CallbackQuery, state: FSMContext, expected: str) -> dict | None:
    """FSM data if the admin is still on the expected confirmation step, else alert."""
    if await state.get_state() != expected:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return None
    return await state.get_data()


# ================================================================ home


async def show_settings(event: Message | CallbackQuery, app: App) -> None:
    values = await app.settings.get_many(
        K.SHOP_NAME, K.WELCOME_TEXT, K.SUPPORT_CHAT_ID, K.SUPPORT_USERNAME, K.MAINTENANCE, K.FORCE_JOIN_ENABLED,
        K.RICH_UI_ENABLED, K.BUTTON_LOADING_ENABLED, K.BUTTON_LOADING_EMOJI,
        K.BUTTON_COLOR_MODE, K.EXPIRY_REMINDER_DAYS, K.KEYBOARD_MODE, K.KEYBOARD_PERSISTENT,
    )
    rich_ui = bool(values[K.RICH_UI_ENABLED])
    loading = bool(values[K.BUTTON_LOADING_ENABLED])
    loading_emoji = str(values[K.BUTTON_LOADING_EMOJI] or "⏳")
    text = t.SETTINGS_HOME.format(
        shop=esc(values[K.SHOP_NAME]),
        welcome=t.WELCOME_DEFAULT if values[K.WELCOME_TEXT] == DEFAULT_WELCOME else t.WELCOME_CUSTOM,
        group=f"<code>{values[K.SUPPORT_CHAT_ID]}</code>" if values[K.SUPPORT_CHAT_ID] else t.GROUP_NOT_SET,
        support=esc(values[K.SUPPORT_USERNAME]) if values[K.SUPPORT_USERNAME] else t.NOT_SET,
        maintenance=t.ON if values[K.MAINTENANCE] else t.OFF,
        force_join=t.ON if values[K.FORCE_JOIN_ENABLED] else t.OFF,
        rich_ui=t.ON if rich_ui else t.OFF,
        loading=f"{t.ON} ({loading_emoji})" if loading else t.OFF,
        color_mode=t.COLOR_MODE_TITLES.get(values[K.BUTTON_COLOR_MODE], t.COLOR_MODE_TITLES["native"]),
        reminders=reminder_days_text(values[K.EXPIRY_REMINDER_DAYS] or []),
    )
    await render(event, app, text, kb.settings_home(
        bool(values[K.MAINTENANCE]), bool(values[K.FORCE_JOIN_ENABLED]),
        reply_mode=str(values[K.KEYBOARD_MODE] or "inline") == "reply",
        persistent=bool(values[K.KEYBOARD_PERSISTENT]),
        rich_ui=rich_ui,
        loading=loading,
    ))


@router.callback_query(SettingsCB.filter(F.action == "rates"))
async def cb_rates_admin(call: CallbackQuery, app: App) -> None:
    await show_live_rates_admin(call, app)


@router.callback_query(SettingsCB.filter(F.action == "rates_toggle"))
async def cb_rates_toggle(call: CallbackQuery, app: App) -> None:
    cur = bool(await app.settings.get(K.LIVE_RATES_ENABLED))
    await app.settings.set(K.LIVE_RATES_ENABLED, not cur)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("✅ ذخیره شد.")
    await show_live_rates_admin(call, app)


@router.callback_query(SettingsCB.filter(F.action == "rates_item"))
async def cb_rates_item_toggle(call: CallbackQuery, callback_data: SettingsCB, app: App) -> None:
    from app.services import live_rates

    idx = int(callback_data.arg)
    if not 0 <= idx < len(live_rates.RATES_CATALOG):
        await call.answer("❗️ مورد نامعتبر", show_alert=True)
        return
    spec = live_rates.RATES_CATALOG[idx]
    selected = list(await live_rates.get_selected_keys(app))
    if spec.key in selected:
        if len(selected) <= 1:
            await call.answer("⚠️ حداقل یک ارز یا طلا باید فعال بماند.", show_alert=True)
            return
        selected.remove(spec.key)
    else:
        selected.append(spec.key)
    order = [item.key for item in live_rates.RATES_CATALOG if item.key in set(selected)]
    await app.settings.set(K.LIVE_RATES_ITEMS, order)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer("✅ ذخیره شد.")
    await show_live_rates_admin(call, app)


async def show_live_rates_admin(event: Message | CallbackQuery, app: App) -> None:
    from app.services import live_rates

    enabled = bool(await app.settings.get(K.LIVE_RATES_ENABLED))
    selected = set(await live_rates.get_selected_keys(app))
    kb_b = Kb().row(
        red("⏸ غیرفعال‌سازی نمایش نرخ", SettingsCB(action="rates_toggle"))
        if enabled
        else green("▶️ فعال‌سازی نمایش نرخ", SettingsCB(action="rates_toggle"))
    )
    pair: list = []
    for idx, spec in enumerate(live_rates.RATES_CATALOG):
        on_item = spec.key in selected
        btn = (
            green(f"✅ {spec.title}", SettingsCB(action="rates_item", arg=idx))
            if on_item
            else blue(f"▫️ {spec.title}", SettingsCB(action="rates_item", arg=idx))
        )
        pair.append(btn)
        if len(pair) == 2:
            kb_b.row(*pair)
            pair = []
    if pair:
        kb_b.row(*pair)
    kb_b.row(red(common.BTN_BACK, AdminCB(section="settings")))
    text = (
        "💱 <b>مدیریت نرخ لحظه‌ای ارز، طلا و سکه</b>\n\n"
        f"• وضعیت نمایش در منوی اصلی: <b>{'فعال ✅' if enabled else 'غیرفعال ⏸'}</b>\n"
        f"• موارد انتخاب‌شده: <b>{len(selected)} از {len(live_rates.RATES_CATALOG)}</b>\n\n"
        "روی هر مورد بزنید تا در جدول زنده کاربران نمایش داده یا مخفی شود 👇"
    )
    await render(event, app, text, kb_b.markup())


async def show_phone_verify_admin(event: Message | CallbackQuery, app: App) -> None:
    enabled = bool(await app.settings.get(K.PHONE_VERIFY_ENABLED))
    iran_only = bool(await app.settings.get(K.PHONE_VERIFY_IRAN_ONLY))
    verified_map = await app.settings.get(K.PHONE_VERIFIED_USERS) or {}
    verified_count = len(verified_map) if isinstance(verified_map, dict) else 0

    text = (
        "📱 <b>مدیریت احراز هویت شماره تماس</b>\n\n"
        f"• وضعیت سیستم: <b>{'روشن ✅' if enabled else 'خاموش ⏸'}</b>\n"
        f"• محدودیت شماره: <b>{'فقط شماره ایران (+98) 🇮🇷' if iran_only else 'همه شماره‌های دنیا 🌍'}</b>\n"
        f"• کاربران تاییدشده: <b>{verified_count:,} نفر</b>\n\n"
        "ℹ️ وقتی این سیستم روشن باشد، <b>تمام کاربران جدید و قدیمی</b> (به‌جز ادمین‌ها) هنگام استارت ربات "
        "یا استفاده از دکمه‌ها، ابتدا باید شماره تماس تلگرام خود را ارسال و تایید کنند."
    )
    markup = (
        Kb()
        .row(
            red("⏸ غیرفعال‌سازی", SettingsCB(action="phone_toggle"))
            if enabled
            else green("✅ فعال‌سازی", SettingsCB(action="phone_toggle")),
            blue(
                "🇮🇷 فقط ایران (+98)" if iran_only else "🌍 همه شماره‌ها",
                SettingsCB(action="phone_iran"),
            ),
        )
        .row(kb.admin_back())
        .markup()
    )
    await render(event, app, text, markup)


@router.callback_query(AdminCB.filter(F.section == "phone_verify"))
async def admin_phone_verify(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_phone_verify_admin(call, app)


@router.callback_query(SettingsCB.filter(F.action == "phone_toggle"))
async def settings_phone_toggle(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    new_val = not bool(await app.settings.get(K.PHONE_VERIFY_ENABLED))
    await app.settings.set(K.PHONE_VERIFY_ENABLED, new_val)
    await call.answer("📱 احراز شماره تماس روشن شد ✅" if new_val else "📱 احراز شماره تماس خاموش شد ⏸")
    await show_phone_verify_admin(call, app)


@router.callback_query(SettingsCB.filter(F.action == "phone_iran"))
async def settings_phone_iran(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    new_val = not bool(await app.settings.get(K.PHONE_VERIFY_IRAN_ONLY))
    await app.settings.set(K.PHONE_VERIFY_IRAN_ONLY, new_val)
    await call.answer("🇮🇷 محدودیت شماره: فقط ایران (+98)" if new_val else "🌍 محدودیت شماره: همه کشورها")
    await show_phone_verify_admin(call, app)


@router.callback_query(AdminCB.filter(F.section == "settings"))
async def settings_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "cancel"))
async def settings_cancel(call: CallbackQuery, callback_data: SettingsCB, state: FSMContext, app: App) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    target = callback_data.arg
    if target == TO_WELCOME:
        await show_welcome(call, app)
    elif target == TO_GROUP:
        await show_group(call, app)
    elif target == TO_SUPPORT:
        await show_support(call, app)
    elif target == TO_REMINDERS:
        await show_reminders(call, app)
    else:
        await show_settings(call, app)


# ================================================================ toggles


@router.callback_query(SettingsCB.filter(F.action == "maint"))
async def toggle_maintenance(call: CallbackQuery, app: App) -> None:
    value = not bool(await app.settings.get(K.MAINTENANCE))
    await app.settings.set(K.MAINTENANCE, value)
    await call.answer(t.MAINT_ON_TOAST if value else t.MAINT_OFF_TOAST, show_alert=value)
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "force"))
async def toggle_force_join(call: CallbackQuery, app: App) -> None:
    value = not bool(await app.settings.get(K.FORCE_JOIN_ENABLED))
    await app.settings.set(K.FORCE_JOIN_ENABLED, value)
    if not value:
        await app.enqueue("check_force_join")
    await call.answer(t.FJ_ON_TOAST if value else t.FJ_OFF_TOAST)
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "rich"))
async def toggle_rich_ui(call: CallbackQuery, app: App) -> None:
    value = not bool(await app.settings.get(K.RICH_UI_ENABLED))
    await app.settings.set(K.RICH_UI_ENABLED, value)
    await call.answer(t.RICH_UI_ON_TOAST if value else t.RICH_UI_OFF_TOAST)
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "loading"))
async def toggle_button_loading(call: CallbackQuery, app: App) -> None:
    value = not bool(await app.settings.get(K.BUTTON_LOADING_ENABLED))
    await app.settings.set(K.BUTTON_LOADING_ENABLED, value)
    await call.answer(t.LOADING_ON_TOAST if value else t.LOADING_OFF_TOAST)
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "kbmode"))
async def toggle_keyboard_mode(call: CallbackQuery, app: App, session: AsyncSession, is_admin: bool) -> None:
    """Switch the main menu between inline (glass) buttons and a persistent reply keyboard."""
    from app.handlers.user import keyboard_mode as km

    to_reply = str(await app.settings.get(K.KEYBOARD_MODE) or "inline") != "reply"
    await app.settings.set(K.KEYBOARD_MODE, "reply" if to_reply else "inline")
    await call.answer(t.KB_MODE_REPLY_TOAST if to_reply else t.KB_MODE_INLINE_TOAST, show_alert=True)
    if isinstance(call.message, Message):
        if to_reply:  # show the new keyboard right away
            from app.handlers.user.start import main_menu_markup, main_menu_text
            rows = km.entries_from_markup(await main_menu_markup(app, session, is_admin))
            with contextlib.suppress(Exception):
                await call.message.answer(
                    await main_menu_text(app),
                    reply_markup=km.reply_markup(rows, persistent=await km.is_persistent_kb(app)),
                )
        else:
            await km.clear_reply_keyboard(call.message, t.KB_MODE_INLINE_APPLIED)
    await show_settings(call, app)


@router.callback_query(SettingsCB.filter(F.action == "kbpersist"))
async def toggle_keyboard_persistent(call: CallbackQuery, app: App) -> None:
    """Reply mode: keep the keyboard always open, or let users collapse it to type."""
    value = not bool(await app.settings.get(K.KEYBOARD_PERSISTENT))
    await app.settings.set(K.KEYBOARD_PERSISTENT, value)
    await call.answer(t.KB_PERSIST_ON_TOAST if value else t.KB_PERSIST_OFF_TOAST, show_alert=True)
    await show_settings(call, app)


# ================================================================ shop name


def _shop_prompt(current: str) -> str:
    return t.SHOP_ASK.format(current=esc(current), min=SHOP_MIN, max=SHOP_MAX)


@router.callback_query(SettingsCB.filter(F.action == "shop"))
async def shop_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.ShopName.name)
    await render(call, app, _shop_prompt(await app.settings.get(K.SHOP_NAME)), kb.cancel_kb(_cancel()))


@router.message(AdminShell.ShopName.name)
async def shop_input(message: Message, state: FSMContext, app: App) -> None:
    name = (message.text or "").strip()
    if not (SHOP_MIN <= len(name) <= SHOP_MAX) or "\n" in name:
        error = t.SHOP_INVALID.format(min=SHOP_MIN, max=SHOP_MAX)
        await render(message, app, f"{error}\n\n{_shop_prompt(await app.settings.get(K.SHOP_NAME))}", kb.cancel_kb(_cancel()))
        return
    await state.update_data(name=name, token=new_token())
    await state.set_state(AdminShell.ShopName.confirm)
    text = t.SHOP_CONFIRM.format(old=esc(await app.settings.get(K.SHOP_NAME)), new=esc(name))
    await render(message, app, text, kb.confirm_cancel(SettingsCB(action="shop_ok"), _cancel()))


@router.callback_query(SettingsCB.filter(F.action == "shop_ok"))
async def shop_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await _expired(call, state, AdminShell.ShopName.confirm.state)
    if data is None:
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.SHOP_NAME, data["name"])
    await call.answer(t.SAVED)
    await show_settings(call, app)


# ================================================================ welcome text


async def show_welcome(event: Message | CallbackQuery, app: App) -> None:
    current = await app.settings.get(K.WELCOME_TEXT)
    custom = current != DEFAULT_WELCOME
    text = t.WELCOME_HOME.format(status=t.WELCOME_CUSTOM if custom else t.WELCOME_DEFAULT, text=current)
    markup = Kb().row(green(t.BTN_WELCOME_EDIT, SettingsCB(action="welcome_edit")))
    if custom:
        markup.row(red(t.BTN_WELCOME_RESET, SettingsCB(action="welcome_reset")))
    markup.back(AdminCB(section="settings"))
    await render(event, app, text, markup.markup())


@router.callback_query(SettingsCB.filter(F.action == "welcome"))
async def welcome_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_welcome(call, app)


@router.callback_query(SettingsCB.filter(F.action == "welcome_edit"))
async def welcome_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.Welcome.text)
    await render(call, app, t.WELCOME_ASK.format(max=WELCOME_MAX), kb.cancel_kb(_cancel(TO_WELCOME)))


@router.message(AdminShell.Welcome.text)
async def welcome_input(message: Message, state: FSMContext, app: App) -> None:
    error = None
    if not message.text or not message.text.strip():
        error = t.TEXT_ONLY
    elif len(message.text) > WELCOME_MAX:
        error = t.WELCOME_TOO_LONG.format(max=WELCOME_MAX)
    if error:
        await render(message, app, f"{error}\n\n{t.WELCOME_ASK.format(max=WELCOME_MAX)}", kb.cancel_kb(_cancel(TO_WELCOME)))
        return
    html = message.html_text.strip()
    await state.update_data(html=html, token=new_token())
    await state.set_state(AdminShell.Welcome.confirm)
    markup = kb.confirm_cancel(SettingsCB(action="welcome_ok"), _cancel(TO_WELCOME))
    try:
        await render(message, app, t.WELCOME_CONFIRM.format(text=html), markup)
    except TelegramBadRequest:
        await state.set_state(AdminShell.Welcome.text)
        await render(message, app, f"{t.TEXT_ONLY}\n\n{t.WELCOME_ASK.format(max=WELCOME_MAX)}", kb.cancel_kb(_cancel(TO_WELCOME)))


@router.callback_query(SettingsCB.filter(F.action == "welcome_ok"))
async def welcome_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await _expired(call, state, AdminShell.Welcome.confirm.state)
    if data is None:
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.WELCOME_TEXT, data["html"])
    await call.answer(t.SAVED)
    await show_welcome(call, app)


@router.callback_query(SettingsCB.filter(F.action == "welcome_reset"))
async def welcome_reset(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    if await app.settings.get(K.WELCOME_TEXT) == DEFAULT_WELCOME:
        await call.answer(t.WELCOME_ALREADY_DEFAULT)
    else:
        await app.settings.reset(K.WELCOME_TEXT)
        await call.answer(t.WELCOME_RESET_DONE, show_alert=True)
    await show_welcome(call, app)


# ================================================================ support group


async def show_group(event: Message | CallbackQuery, app: App) -> None:
    current = await app.settings.get(K.SUPPORT_CHAT_ID)
    text = t.GROUP_HOME.format(current=f"<code>{current}</code>" if current else t.GROUP_NOT_SET)
    markup = Kb().row(
        green(t.BTN_GROUP_SET, SettingsCB(action="group_step1")),
        red(t.BTN_GROUP_CLEAR, SettingsCB(action="group_clear")) if current else None,
    )
    markup.back(AdminCB(section="settings"))
    await render(event, app, text, markup.markup())


@router.callback_query(SettingsCB.filter(F.action == "group"))
async def group_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_group(call, app)


@router.callback_query(SettingsCB.filter(F.action == "group_step1"))
async def group_step1(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    markup = Kb().row(blue(t.BTN_CONTINUE, SettingsCB(action="group_step2"))).cancel(_cancel(TO_GROUP)).markup()
    await render(call, app, t.GROUP_STEP1, markup)


@router.callback_query(SettingsCB.filter(F.action == "group_step2"))
async def group_step2(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.SupportGroup.chat_id)
    await render(call, app, t.GROUP_STEP2, kb.cancel_kb(_cancel(TO_GROUP)))


@router.message(AdminShell.SupportGroup.chat_id)
async def group_input(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    chat_id = parse_int(message.text)
    error = None
    if chat_id is None or chat_id >= 0 or chat_id < -(10**15):
        error = t.GROUP_INVALID
    else:
        shop = esc(await app.settings.get(K.SHOP_NAME))
        if await safe_send(bot, chat_id, t.GROUP_TEST_MESSAGE.format(shop=shop)) is None:
            error = t.GROUP_SEND_FAILED
    if error:
        await render(message, app, f"{error}\n\n{t.GROUP_STEP2}", kb.cancel_kb(_cancel(TO_GROUP)))
        return
    await state.update_data(chat_id=chat_id, token=new_token())
    await state.set_state(AdminShell.SupportGroup.confirm)
    await render(
        message, app, t.GROUP_CONFIRM.format(chat_id=chat_id), kb.confirm_cancel(SettingsCB(action="group_ok"), _cancel(TO_GROUP))
    )


@router.callback_query(SettingsCB.filter(F.action == "group_ok"))
async def group_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await _expired(call, state, AdminShell.SupportGroup.confirm.state)
    if data is None:
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.SUPPORT_CHAT_ID, int(data["chat_id"]))
    await call.answer(t.SAVED)
    await show_group(call, app)


@router.callback_query(SettingsCB.filter(F.action == "group_clear"))
async def group_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.SUPPORT_CHAT_ID, None)
    await call.answer(t.GROUP_CLEARED, show_alert=True)
    await show_group(call, app)


# ================================================================ support username


async def show_support(event: Message | CallbackQuery, app: App) -> None:
    current = await app.settings.get(K.SUPPORT_USERNAME)
    text = t.SUPPORT_HOME.format(current=esc(current) if current else t.NOT_SET)
    markup = Kb().row(
        green(t.BTN_SUPPORT_SET, SettingsCB(action="support_set")),
        red(t.BTN_SUPPORT_CLEAR, SettingsCB(action="support_clear")) if current else None,
    )
    markup.back(AdminCB(section="settings"))
    await render(event, app, text, markup.markup())


@router.callback_query(SettingsCB.filter(F.action == "support"))
async def support_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_support(call, app)


@router.callback_query(SettingsCB.filter(F.action == "support_set"))
async def support_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.SupportUsername.username)
    await render(call, app, t.SUPPORT_ASK, kb.cancel_kb(_cancel(TO_SUPPORT)))


@router.message(AdminShell.SupportUsername.username)
async def support_input(message: Message, state: FSMContext, app: App) -> None:
    match = SUPPORT_RE.match((message.text or "").strip())
    if not match:
        await render(message, app, f"{t.SUPPORT_INVALID}\n\n{t.SUPPORT_ASK}", kb.cancel_kb(_cancel(TO_SUPPORT)))
        return
    username = "@" + match.group(1)
    await state.update_data(username=username, token=new_token())
    await state.set_state(AdminShell.SupportUsername.confirm)
    await render(
        message,
        app,
        t.SUPPORT_CONFIRM.format(username=esc(username)),
        kb.confirm_cancel(SettingsCB(action="support_ok"), _cancel(TO_SUPPORT)),
    )


@router.callback_query(SettingsCB.filter(F.action == "support_ok"))
async def support_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await _expired(call, state, AdminShell.SupportUsername.confirm.state)
    if data is None:
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.SUPPORT_USERNAME, data["username"])
    await call.answer(t.SAVED)
    await show_support(call, app)


@router.callback_query(SettingsCB.filter(F.action == "support_clear"))
async def support_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.SUPPORT_USERNAME, None)
    await call.answer(t.SUPPORT_CLEARED)
    await show_support(call, app)


# ================================================================ button color mode (also opened from the theme menu)


async def show_colors(call: CallbackQuery, app: App, back: str) -> None:
    mode = await app.settings.get(K.BUTTON_COLOR_MODE)
    if mode not in COLOR_MODES:
        mode = "native"
    await render(call, app, t.COLORS_HOME.format(mode=t.COLOR_MODE_TITLES[mode]), kb.color_modes(mode, back))


@router.callback_query(ColorModeCB.filter())
async def color_mode(call: CallbackQuery, callback_data: ColorModeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    back = "theme" if callback_data.back == "theme" else "settings"
    if callback_data.mode:
        if callback_data.mode not in COLOR_MODES:
            await call.answer(common.NOT_FOUND, show_alert=True)
            return
        if callback_data.mode != await app.settings.get(K.BUTTON_COLOR_MODE):
            # The outgoing transform (VipBot) reads this setting on every request: applies immediately.
            await app.settings.set(K.BUTTON_COLOR_MODE, callback_data.mode)
            await call.answer(t.COLOR_CHANGED)
    await show_colors(call, app, back)


# ================================================================ expiry reminder days


async def show_reminders(event: Message | CallbackQuery, app: App) -> None:
    days = await _reminder_days(app)
    markup = Kb()
    for day in days:
        markup.row(red(t.REMINDER_DELETE.format(days=day), SettingsCB(action="rem_del", arg=day)))
    if len(days) < REMINDER_LIMIT:
        markup.row(green(t.BTN_REMINDER_ADD, SettingsCB(action="rem_add")))
    markup.back(AdminCB(section="settings"))
    await render(event, app, t.REMINDERS_HOME.format(days=reminder_days_text(days)), markup.markup())


@router.callback_query(SettingsCB.filter(F.action == "reminders"))
async def reminders_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_reminders(call, app)


def _reminder_prompt() -> str:
    return t.REMINDER_ASK.format(min=REMINDER_MIN, max=REMINDER_MAX)


@router.callback_query(SettingsCB.filter(F.action == "rem_add"))
async def reminder_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if len(await _reminder_days(app)) >= REMINDER_LIMIT:
        await call.answer(t.REMINDER_LIMIT.format(max=REMINDER_LIMIT), show_alert=True)
        return
    await state.set_state(AdminShell.Reminder.days)
    await render(call, app, _reminder_prompt(), kb.cancel_kb(_cancel(TO_REMINDERS)))


@router.message(AdminShell.Reminder.days)
async def reminder_input(message: Message, state: FSMContext, app: App) -> None:
    value = parse_int(message.text)
    days = await _reminder_days(app)
    error = None
    if value is None or not (REMINDER_MIN <= value <= REMINDER_MAX):
        error = t.REMINDER_INVALID.format(min=REMINDER_MIN, max=REMINDER_MAX)
    elif value in days:
        error = t.REMINDER_DUPLICATE.format(days=value)
    elif len(days) >= REMINDER_LIMIT:
        error = t.REMINDER_LIMIT.format(max=REMINDER_LIMIT)
    if error:
        await render(message, app, f"{error}\n\n{_reminder_prompt()}", kb.cancel_kb(_cancel(TO_REMINDERS)))
        return
    await state.update_data(days=value, token=new_token())
    await state.set_state(AdminShell.Reminder.confirm)
    text = t.REMINDER_CONFIRM.format(days=value, all=reminder_days_text([*days, value]))
    await render(message, app, text, kb.confirm_cancel(SettingsCB(action="rem_ok"), _cancel(TO_REMINDERS)))


@router.callback_query(SettingsCB.filter(F.action == "rem_ok"))
async def reminder_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await _expired(call, state, AdminShell.Reminder.confirm.state)
    if data is None:
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    days = await _reminder_days(app)
    value = int(data["days"])
    if value not in days and len(days) < REMINDER_LIMIT:
        await app.settings.set(K.EXPIRY_REMINDER_DAYS, sorted({*days, value}, reverse=True))
    await call.answer(t.SAVED)
    await show_reminders(call, app)


@router.callback_query(SettingsCB.filter(F.action == "rem_del"))
async def reminder_delete(call: CallbackQuery, callback_data: SettingsCB, state: FSMContext, app: App) -> None:
    await state.clear()
    days = await _reminder_days(app)
    if callback_data.arg not in days:
        await call.answer(common.NOT_FOUND, show_alert=True)
    else:
        await app.settings.set(K.EXPIRY_REMINDER_DAYS, [d for d in days if d != callback_data.arg])
        await call.answer(t.REMINDER_REMOVED.format(days=callback_data.arg))
    await show_reminders(call, app)
