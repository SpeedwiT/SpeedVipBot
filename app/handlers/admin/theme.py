"""Theme (section='theme'): every button's color / label / premium icon, QR card design, color mode.

* Buttons: groups (texts modules) -> paginated buttons -> button detail with a live preview,
  green/blue/red/default style buttons, label FSM, premium icon FSM, remove icon, reset.
* QR card: on/off, brand name FSM (or the shop name), subtitle FSM (clear / default), background
  photo FSM (remove), preview via `app.services.qr.subscription_qr`.

Owner: feature F.
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.emoji import premium_entity, premium_html, render_premium
from app.handlers.admin.home import claim_once, new_token
from app.keyboards import admin as kb
from app.keyboards.admin import ThemeCB
from app.keyboards.common import AdminCB
from app.services import theme
from app.services.qr import subscription_qr
from app.services.settings import DEFAULTS, K
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import MAX_LABEL, Kb, Style, blue, button, green, red
from app.ui.emoji import COLOR_MODES, COLOR_SCHEMES, STYLES
from app.ui.screen import render
from app.utils.jalali import jdate
from app.utils.text import esc, fit

router = Router(name="admin.theme")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

PAGE_SIZE = 10
BRAND_MAX = 40
SUBTITLE_MAX = 60
PREVIEW_LINK = "https://example.com/sub/demo"
IMAGE_MIMES = ("image/jpeg", "image/png", "image/webp")


# ================================================================ catalogue helpers


def key_hash(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:10]


def catalogue() -> dict[str, theme.ButtonInfo]:
    return {key_hash(info.key): info for info in theme.known_buttons()}


def groups() -> dict[str, list[theme.ButtonInfo]]:
    result: dict[str, list[theme.ButtonInfo]] = {}
    for info in theme.known_buttons():
        result.setdefault(info.group, []).append(info)
    return result


def group_name(group: str) -> str:
    title = theme.group_title(group)
    return t.THEME_GROUP_FALLBACK.get(group, title) if title == group else title


def current_label(info: theme.ButtonInfo, override: dict) -> str:
    return str(override.get("text") or info.label)


async def _info(call: CallbackQuery, key: str) -> theme.ButtonInfo | None:
    info = catalogue().get(key)
    if info is None:
        await call.answer(t.THEME_UNKNOWN_BUTTON, show_alert=True)
    return info


# ================================================================ home


LOADING_PRESETS = ("⏳", "⌛️", "✨", "⚡", "🔄")


async def show_theme_home(event: Message | CallbackQuery, app: App) -> None:
    overrides = await theme.get_theme(app)
    mode = await app.settings.get(K.BUTTON_COLOR_MODE)
    rich_ui = bool(await app.settings.get(K.RICH_UI_ENABLED))
    loading = bool(await app.settings.get(K.BUTTON_LOADING_ENABLED))
    loading_emoji = str(await app.settings.get(K.BUTTON_LOADING_EMOJI) or "⏳")
    raw_colored = await app.settings.get(K.COLORED_BUTTONS)
    colored_buttons = True if raw_colored is None else bool(raw_colored)
    scheme = str(await app.settings.get(K.COLOR_SCHEME) or "default")
    scheme_label = COLOR_SCHEMES.get(scheme, COLOR_SCHEMES["default"])[0]
    text = t.THEME_HOME.format(
        total=len(theme.known_buttons()),
        custom=len(overrides),
        mode=t.COLOR_MODE_TITLES.get(mode if mode in COLOR_MODES else "native"),
        qr=t.ON if await app.settings.get(K.QR_CARD_ENABLED) else t.OFF,
        rich_ui=t.ON if rich_ui else t.OFF,
        loading=f"{t.ON} ({loading_emoji})" if loading else t.OFF,
    )
    text += (
        f"\n\n🎨 <b>دکمه‌های رنگی کل ربات:</b> {'روشن ✅' if colored_buttons else 'خاموش ❌'}"
        f"\n🖌 <b>پالت رنگ فعال:</b> {esc(scheme_label)}"
    )
    await render(
        event,
        app,
        text,
        kb.theme_home(
            rich_ui=rich_ui,
            loading=loading,
            colored_buttons=colored_buttons,
            scheme_label=scheme_label,
        ),
    )


@router.callback_query(ThemeCB.filter(F.action == "colors_toggle"))
async def theme_colors_toggle(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    raw = await app.settings.get(K.COLORED_BUTTONS)
    cur = True if raw is None else bool(raw)
    new_val = not cur
    await app.settings.set(K.COLORED_BUTTONS, new_val)
    await call.answer("🎨 دکمه‌های رنگی روشن شد ✅" if new_val else "🎨 دکمه‌های رنگی خاموش شد ❌")
    await show_theme_home(call, app)


@router.callback_query(ThemeCB.filter(F.action == "scheme_menu"))
async def theme_scheme_menu(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    current = str(await app.settings.get(K.COLOR_SCHEME) or "default")
    markup = Kb()
    for key, (label, _) in COLOR_SCHEMES.items():
        mark = " ✅" if key == current else ""
        markup.row(
            green(f"{label}{mark}", ThemeCB(action="scheme_set", key=key))
            if key == current
            else blue(f"{label}", ThemeCB(action="scheme_set", key=key))
        )
    markup.back(ThemeCB(action="home"))
    await render(
        call,
        app,
        "🖌 <b>انتخاب پالت رنگ دکمه‌های ربات</b>\n\n"
        "با انتخاب هر پالت، رنگ تمام دکمه‌های ربات بلافاصله تغییر می‌کند:",
        markup.markup(),
    )


@router.callback_query(ThemeCB.filter(F.action == "scheme_set"))
async def theme_scheme_set(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    key = callback_data.key or "default"
    if key not in COLOR_SCHEMES:
        key = "default"
    await app.settings.set(K.COLOR_SCHEME, key)
    if key != "classic":
        await app.settings.set(K.COLORED_BUTTONS, True)
    await call.answer(f"🖌 پالت «{COLOR_SCHEMES[key][0]}» فعال شد")
    await show_theme_home(call, app)


@router.callback_query(AdminCB.filter(F.section == "theme"))
async def theme_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_theme_home(call, app)


@router.callback_query(ThemeCB.filter(F.action == "home"))
async def theme_home_cb(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_theme_home(call, app)


@router.callback_query(ThemeCB.filter(F.action == "rich_toggle"))
async def theme_rich_toggle(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    value = not bool(await app.settings.get(K.RICH_UI_ENABLED))
    await app.settings.set(K.RICH_UI_ENABLED, value)
    await call.answer(t.RICH_UI_ON_TOAST if value else t.RICH_UI_OFF_TOAST)
    await show_theme_home(call, app)


@router.callback_query(ThemeCB.filter(F.action == "loading_toggle"))
async def theme_loading_toggle(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    value = not bool(await app.settings.get(K.BUTTON_LOADING_ENABLED))
    await app.settings.set(K.BUTTON_LOADING_ENABLED, value)
    await call.answer(t.LOADING_ON_TOAST if value else t.LOADING_OFF_TOAST)
    await show_theme_home(call, app)


async def _show_loading_emoji_picker(event: Message | CallbackQuery, app: App) -> None:
    current = str(await app.settings.get(K.BUTTON_LOADING_EMOJI) or "⏳")
    markup = Kb()
    markup.row(*[blue(em, ThemeCB(action="loading_set", key=str(i))) for i, em in enumerate(LOADING_PRESETS)])
    markup.back(ThemeCB(action="home"))
    await render(event, app, t.LOADING_EMOJI_SCREEN.format(current=current), markup.markup())


@router.callback_query(ThemeCB.filter(F.action == "loading_emoji"))
async def theme_loading_emoji(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.LoadingEmoji.emoji)
    await _show_loading_emoji_picker(call, app)


@router.callback_query(ThemeCB.filter(F.action == "loading_set"))
async def theme_loading_set_preset(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    try:
        idx = int(callback_data.key)
        emoji_val = LOADING_PRESETS[idx]
    except (ValueError, IndexError):
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    await app.settings.set(K.BUTTON_LOADING_EMOJI, emoji_val)
    await call.answer(t.LOADING_EMOJI_SAVED)
    await show_theme_home(call, app)


@router.message(AdminShell.LoadingEmoji.emoji)
async def theme_loading_emoji_input(message: Message, state: FSMContext, app: App) -> None:
    found = premium_entity(message)
    if found is not None:
        fallback, custom_id = found
        saved = premium_html(custom_id, fallback)
    else:
        raw = (message.text or "").strip()
        if not raw or len(raw) > 12 or "\n" in raw:
            await message.answer(t.LOADING_EMOJI_INVALID)
            return
        saved = raw
    await state.clear()
    await app.settings.set(K.BUTTON_LOADING_EMOJI, saved)
    await message.answer(t.LOADING_EMOJI_SAVED)
    await show_theme_home(message, app)


@router.callback_query(ThemeCB.filter(F.action == "noop"))
async def preview_click(call: CallbackQuery) -> None:
    await call.answer(t.THEME_PREVIEW_ALERT)


# ================================================================ groups / buttons


@router.callback_query(ThemeCB.filter(F.action == "groups"))
async def theme_groups(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    markup = Kb()
    for group, items in groups().items():
        label = t.THEME_GROUP_ITEM.format(title=group_name(group), count=len(items))
        markup.row(blue(label, ThemeCB(action="group", group=group)))
    markup.back(AdminCB(section="theme"))
    await render(call, app, t.THEME_GROUPS, markup.markup())


async def show_group(event: Message | CallbackQuery, app: App, group: str, page: int) -> None:
    items = groups().get(group, [])
    overrides = await theme.get_theme(app)
    pages = max(1, math.ceil(len(items) / PAGE_SIZE))
    page = min(max(0, page), pages - 1)
    markup = Kb()
    for index, info in enumerate(items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE], start=page * PAGE_SIZE + 1):
        override = overrides.get(info.key, {})
        dot = t.STYLE_DOTS.get(override.get("style") or "", t.STYLE_DOTS[""])
        label = fit(t.THEME_BUTTON_ITEM.format(dot=dot, index=index, label=current_label(info, override)), MAX_LABEL)
        markup.row(blue(label, ThemeCB(action="btn", key=key_hash(info.key), page=page)))
    markup.row(
        blue(common.BTN_PREV, ThemeCB(action="group", group=group, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, ThemeCB(action="group", group=group, page=page + 1)) if page + 1 < pages else None,
    )
    markup.back(ThemeCB(action="groups"))
    text = t.THEME_GROUP.format(group=esc(group_name(group)), page=page + 1, pages=pages)
    await render(event, app, text, markup.markup())


@router.callback_query(ThemeCB.filter(F.action == "group"))
async def theme_group(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    if callback_data.group not in groups():
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    await show_group(call, app, callback_data.group, callback_data.page)


async def show_button(event: Message | CallbackQuery, app: App, info: theme.ButtonInfo, page: int) -> None:
    override = (await theme.get_theme(app)).get(info.key, {})
    style = override.get("style") if override.get("style") in STYLES else ""
    icon = override.get("icon")
    key = key_hash(info.key)
    text = t.THEME_BUTTON.format(
        group=esc(group_name(info.group)),
        default=esc(info.label),
        current=esc(current_label(info, override)),
        color=t.STYLE_TITLES[style],
        icon=f"<code>{esc(icon)}</code>" if icon else t.ICON_NONE,
    )

    def style_btn(label: str, value: str, color: Style | None):  # noqa: ANN202
        return button(kb.selected(label, style == value), ThemeCB(action="style", key=key, page=page, style=value), style=color)

    markup = Kb()
    # Live preview: the default label goes through VipBot's theme transform like every real keyboard.
    markup.row(button(info.label, ThemeCB(action="noop"), style=Style(style) if style else Style.BLUE))
    markup.row(style_btn(t.BTN_STYLE_GREEN, "success", Style.GREEN), style_btn(t.BTN_STYLE_BLUE, "primary", Style.BLUE))
    markup.row(style_btn(t.BTN_STYLE_RED, "danger", Style.RED), style_btn(t.BTN_STYLE_DEFAULT, "", None))
    markup.row(green(t.BTN_LABEL_EDIT, ThemeCB(action="label", key=key, page=page)), green(t.BTN_ICON_SET, ThemeCB(action="icon", key=key, page=page)))
    markup.row(
        red(t.BTN_ICON_REMOVE, ThemeCB(action="icon_del", key=key, page=page)) if icon else None,
        red(t.BTN_BUTTON_RESET, ThemeCB(action="reset", key=key, page=page)) if override else None,
    )
    markup.back(ThemeCB(action="group", group=info.group, page=page))
    await render(event, app, text, markup.markup())


@router.callback_query(ThemeCB.filter(F.action == "btn"))
async def theme_button(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    info = await _info(call, callback_data.key)
    if info is not None:
        await show_button(call, app, info, callback_data.page)


@router.callback_query(ThemeCB.filter(F.action == "style"))
async def theme_style(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    info = await _info(call, callback_data.key)
    if info is None:
        return
    if callback_data.style not in ("", *STYLES):
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    await theme.set_override(app, info.label, style=callback_data.style)
    await call.answer(t.THEME_STYLE_SAVED)
    await show_button(call, app, info, callback_data.page)


@router.callback_query(ThemeCB.filter(F.action == "icon_del"))
async def theme_icon_remove(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    info = await _info(call, callback_data.key)
    if info is None:
        return
    await theme.set_override(app, info.label, icon="")
    await call.answer(t.THEME_ICON_REMOVED)
    await show_button(call, app, info, callback_data.page)


@router.callback_query(ThemeCB.filter(F.action == "reset"))
async def theme_reset_button(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    info = await _info(call, callback_data.key)
    if info is None:
        return
    if info.key not in await theme.get_theme(app):
        await call.answer(t.THEME_NOTHING_TO_RESET)
    else:
        await theme.reset_override(app, info.label)
        await call.answer(t.THEME_BUTTON_RESET_DONE)
    await show_button(call, app, info, callback_data.page)


@router.callback_query(ThemeCB.filter(F.action == "cancel"))
async def theme_cancel(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    info = catalogue().get(callback_data.key) if callback_data.key else None
    if info is None:
        await show_theme_home(call, app)
        return
    await show_button(call, app, info, callback_data.page)


def _form_cancel(key: str, page: int) -> InlineKeyboardMarkup:
    return kb.cancel_kb(ThemeCB(action="cancel", key=key, page=page))


async def _form_data(call: CallbackQuery, state: FSMContext, expected: str, key: str) -> dict | None:
    data = await state.get_data()
    if await state.get_state() != expected or data.get("key") != key:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return None
    return data


# ---------------------------------------------------------------- label FSM


@router.callback_query(ThemeCB.filter(F.action == "label"))
async def label_start(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    info = await _info(call, callback_data.key)
    if info is None:
        return
    await state.set_state(AdminShell.ThemeLabel.label)
    await state.set_data({"key": callback_data.key, "page": callback_data.page})
    text = t.THEME_LABEL_ASK.format(default=esc(info.label), max=MAX_LABEL)
    await render(call, app, text, _form_cancel(callback_data.key, callback_data.page))


@router.message(AdminShell.ThemeLabel.label)
async def label_input(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    info = catalogue().get(data.get("key", ""))
    if info is None:
        await state.clear()
        await render(message, app, t.FORM_EXPIRED, kb.back_only(ThemeCB(action="groups")))
        return
    label = (message.text or "").strip()
    cancel = _form_cancel(data["key"], data.get("page", 0))
    if not label or len(label) > MAX_LABEL or "\n" in label:
        prompt = t.THEME_LABEL_ASK.format(default=esc(info.label), max=MAX_LABEL)
        await render(message, app, f"{t.THEME_LABEL_INVALID.format(max=MAX_LABEL)}\n\n{prompt}", cancel)
        return
    await state.update_data(label=label, token=new_token())
    await state.set_state(AdminShell.ThemeLabel.confirm)
    markup = kb.confirm_cancel(
        ThemeCB(action="label_ok", key=data["key"], page=data.get("page", 0)),
        ThemeCB(action="cancel", key=data["key"], page=data.get("page", 0)),
    )
    await render(message, app, t.THEME_LABEL_CONFIRM.format(default=esc(info.label), new=esc(label)), markup)


@router.callback_query(ThemeCB.filter(F.action == "label_ok"))
async def label_save(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    data = await _form_data(call, state, AdminShell.ThemeLabel.confirm.state, callback_data.key)
    if data is None:
        return
    info = await _info(call, callback_data.key)
    if info is None:
        await state.clear()
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await theme.set_override(app, info.label, text=data["label"])
    await call.answer(t.SAVED)
    await show_button(call, app, info, callback_data.page)


# ---------------------------------------------------------------- premium icon FSM


@router.callback_query(ThemeCB.filter(F.action == "icon"))
async def icon_start(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    info = await _info(call, callback_data.key)
    if info is None:
        return
    await state.set_state(AdminShell.ThemeIcon.icon)
    await state.set_data({"key": callback_data.key, "page": callback_data.page})
    await render(call, app, t.THEME_ICON_ASK.format(default=esc(info.label)), _form_cancel(callback_data.key, callback_data.page))


@router.message(AdminShell.ThemeIcon.icon)
async def icon_input(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    info = catalogue().get(data.get("key", ""))
    if info is None:
        await state.clear()
        await render(message, app, t.FORM_EXPIRED, kb.back_only(ThemeCB(action="groups")))
        return
    page = data.get("page", 0)
    found = premium_entity(message)
    if found is None:
        prompt = t.THEME_ICON_ASK.format(default=esc(info.label))
        await render(message, app, f"{t.EMOJI_NO_PREMIUM}\n\n{prompt}", _form_cancel(data["key"], page))
        return
    fallback, custom_id = found
    await state.update_data(icon=custom_id, fallback=fallback, token=new_token())
    await state.set_state(AdminShell.ThemeIcon.confirm)
    markup = kb.confirm_cancel(
        ThemeCB(action="icon_ok", key=data["key"], page=page), ThemeCB(action="cancel", key=data["key"], page=page)
    )
    values = {"default": esc(info.label), "id": esc(custom_id)}
    await render_premium(
        message,
        app,
        t.THEME_ICON_CONFIRM.format(premium=premium_html(custom_id, fallback), **values),
        t.THEME_ICON_CONFIRM.format(premium=esc(fallback), **values),
        markup,
    )


@router.callback_query(ThemeCB.filter(F.action == "icon_ok"))
async def icon_save(call: CallbackQuery, callback_data: ThemeCB, state: FSMContext, app: App) -> None:
    data = await _form_data(call, state, AdminShell.ThemeIcon.confirm.state, callback_data.key)
    if data is None:
        return
    info = await _info(call, callback_data.key)
    if info is None:
        await state.clear()
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await theme.set_override(app, info.label, icon=data["icon"])
    await call.answer(t.SAVED)
    await show_button(call, app, info, callback_data.page)


# ---------------------------------------------------------------- reset all


@router.callback_query(ThemeCB.filter(F.action == "reset_all"))
async def reset_all_ask(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    count = len(await theme.get_theme(app))
    if not count:
        await call.answer(t.THEME_NOTHING_CUSTOM, show_alert=True)
        return
    markup = kb.danger_confirm(ThemeCB(action="reset_all_ok"), ThemeCB(action="home"), t.BTN_RESET_CONFIRM)
    await render(call, app, t.THEME_RESET_ALL_CONFIRM.format(count=count), markup)


@router.callback_query(ThemeCB.filter(F.action == "reset_all_ok"))
async def reset_all(call: CallbackQuery, app: App) -> None:
    await theme.reset_all(app)
    await call.answer(t.THEME_RESET_ALL_DONE, show_alert=True)
    await show_theme_home(call, app)


# ================================================================ QR card


async def show_qr(event: Message | CallbackQuery, app: App) -> None:
    values = await app.settings.get_many(
        K.QR_CARD_ENABLED, K.QR_BRAND_NAME, K.QR_SUBTITLE, K.QR_BACKGROUND_FILE_ID, K.SHOP_NAME
    )
    brand = values[K.QR_BRAND_NAME] or values[K.SHOP_NAME]
    text = t.QR_HOME.format(
        enabled=t.ON if values[K.QR_CARD_ENABLED] else t.OFF,
        brand=esc(brand),
        brand_note="" if values[K.QR_BRAND_NAME] else t.QR_BRAND_FROM_SHOP,
        subtitle=esc(values[K.QR_SUBTITLE]) if values[K.QR_SUBTITLE] else t.QR_SUBTITLE_NONE,
        background=t.QR_BG_CUSTOM if values[K.QR_BACKGROUND_FILE_ID] else t.QR_BG_DEFAULT,
    )
    await render(event, app, text, kb.qr_home(bool(values[K.QR_CARD_ENABLED]), bool(values[K.QR_BACKGROUND_FILE_ID])))


def _qr_cancel() -> ThemeCB:
    return ThemeCB(action="qr_cancel")


@router.callback_query(ThemeCB.filter(F.action == "qr"))
async def qr_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_cancel"))
async def qr_cancel(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_toggle"))
async def qr_toggle(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    value = not bool(await app.settings.get(K.QR_CARD_ENABLED))
    await app.settings.set(K.QR_CARD_ENABLED, value)
    await call.answer(t.QR_ENABLED_TOAST if value else t.QR_DISABLED_TOAST)
    await show_qr(call, app)


# ---------------------------------------------------------------- brand name FSM


async def _brand_prompt(app: App) -> tuple[str, InlineKeyboardMarkup]:
    custom = await app.settings.get(K.QR_BRAND_NAME)
    current = custom or await app.settings.get(K.SHOP_NAME)
    text = t.QR_BRAND_ASK.format(current=esc(current), note="" if custom else t.QR_BRAND_FROM_SHOP, max=BRAND_MAX)
    markup = Kb().row(blue(t.BTN_QR_USE_SHOP_NAME, ThemeCB(action="qr_brand_clear"))).cancel(_qr_cancel()).markup()
    return text, markup


@router.callback_query(ThemeCB.filter(F.action == "qr_brand"))
async def brand_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.QrBrand.name)
    text, markup = await _brand_prompt(app)
    await render(call, app, text, markup)


@router.message(AdminShell.QrBrand.name)
async def brand_input(message: Message, state: FSMContext, app: App) -> None:
    name = (message.text or "").strip()
    if not name or len(name) > BRAND_MAX or "\n" in name:
        text, markup = await _brand_prompt(app)
        await render(message, app, f"{t.QR_BRAND_INVALID.format(max=BRAND_MAX)}\n\n{text}", markup)
        return
    await state.update_data(name=name, token=new_token())
    await state.set_state(AdminShell.QrBrand.confirm)
    await render(
        message, app, t.QR_BRAND_CONFIRM.format(name=esc(name)), kb.confirm_cancel(ThemeCB(action="qr_brand_ok"), _qr_cancel())
    )


@router.callback_query(ThemeCB.filter(F.action == "qr_brand_ok"))
async def brand_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await state.get_state() != AdminShell.QrBrand.confirm.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    data = await state.get_data()
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.QR_BRAND_NAME, data["name"])
    await call.answer(t.SAVED)
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_brand_clear"))
async def brand_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.QR_BRAND_NAME, None)
    await call.answer(t.QR_BRAND_CLEARED, show_alert=True)
    await show_qr(call, app)


# ---------------------------------------------------------------- subtitle FSM


async def _subtitle_prompt(app: App) -> tuple[str, InlineKeyboardMarkup]:
    current = await app.settings.get(K.QR_SUBTITLE)
    text = t.QR_SUBTITLE_ASK.format(current=esc(current) if current else t.QR_SUBTITLE_NONE, max=SUBTITLE_MAX)
    markup = Kb().row(
        red(t.BTN_QR_SUBTITLE_CLEAR, ThemeCB(action="qr_sub_clear")) if current else None,
        blue(t.BTN_QR_SUBTITLE_DEFAULT, ThemeCB(action="qr_sub_default")) if current != DEFAULTS[K.QR_SUBTITLE] else None,
    )
    return text, markup.cancel(_qr_cancel()).markup()


@router.callback_query(ThemeCB.filter(F.action == "qr_sub"))
async def subtitle_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.QrSubtitle.text)
    text, markup = await _subtitle_prompt(app)
    await render(call, app, text, markup)


@router.message(AdminShell.QrSubtitle.text)
async def subtitle_input(message: Message, state: FSMContext, app: App) -> None:
    subtitle = (message.text or "").strip()
    if not subtitle or len(subtitle) > SUBTITLE_MAX or "\n" in subtitle:
        text, markup = await _subtitle_prompt(app)
        await render(message, app, f"{t.QR_SUBTITLE_INVALID.format(max=SUBTITLE_MAX)}\n\n{text}", markup)
        return
    await state.update_data(subtitle=subtitle, token=new_token())
    await state.set_state(AdminShell.QrSubtitle.confirm)
    await render(
        message,
        app,
        t.QR_SUBTITLE_CONFIRM.format(subtitle=esc(subtitle)),
        kb.confirm_cancel(ThemeCB(action="qr_sub_ok"), _qr_cancel()),
    )


@router.callback_query(ThemeCB.filter(F.action == "qr_sub_ok"))
async def subtitle_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await state.get_state() != AdminShell.QrSubtitle.confirm.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    data = await state.get_data()
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.QR_SUBTITLE, data["subtitle"])
    await call.answer(t.SAVED)
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_sub_clear"))
async def subtitle_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.QR_SUBTITLE, "")
    await call.answer(t.QR_SUBTITLE_CLEARED)
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_sub_default"))
async def subtitle_default(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.reset(K.QR_SUBTITLE)
    await call.answer(t.QR_SUBTITLE_RESET)
    await show_qr(call, app)


# ---------------------------------------------------------------- background FSM


@router.callback_query(ThemeCB.filter(F.action == "qr_bg"))
async def background_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.QrBackground.photo)
    await render(call, app, t.QR_ASK_BG, kb.cancel_kb(_qr_cancel()))


def _image_file_id(message: Message) -> str | None:
    if message.photo:
        return message.photo[-1].file_id  # the largest size
    document = message.document
    if document is not None and (document.mime_type or "").lower() in IMAGE_MIMES:
        return document.file_id
    return None


@router.message(AdminShell.QrBackground.photo)
async def background_input(message: Message, state: FSMContext, app: App) -> None:
    file_id = _image_file_id(message)
    if file_id is None:
        await render(message, app, f"{t.QR_BG_INVALID}\n\n{t.QR_ASK_BG}", kb.cancel_kb(_qr_cancel()))
        return
    await state.update_data(file_id=file_id, token=new_token())
    await state.set_state(AdminShell.QrBackground.confirm)
    markup = kb.confirm_cancel(ThemeCB(action="qr_bg_ok"), _qr_cancel())
    if message.photo:
        await render(message, app, t.QR_BG_CONFIRM, markup, photo=file_id)
    else:
        await render(message, app, t.QR_BG_CONFIRM, markup)


@router.callback_query(ThemeCB.filter(F.action == "qr_bg_ok"))
async def background_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await state.get_state() != AdminShell.QrBackground.confirm.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    data = await state.get_data()
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await app.settings.set(K.QR_BACKGROUND_FILE_ID, data["file_id"])
    await call.answer(t.QR_BG_SAVED, show_alert=True)
    await show_qr(call, app)


@router.callback_query(ThemeCB.filter(F.action == "qr_bg_del"))
async def background_remove(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.QR_BACKGROUND_FILE_ID, None)
    await call.answer(t.QR_BG_REMOVED)
    await show_qr(call, app)


# ---------------------------------------------------------------- preview


@router.callback_query(ThemeCB.filter(F.action == "qr_preview"))
async def qr_preview(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    await state.clear()
    expires = jdate(datetime.now(timezone.utc) + timedelta(days=30), app.config.tz)
    lines = [line.format(date=expires) for line in t.QR_PREVIEW_LINES]
    png = await subscription_qr(app, bot, PREVIEW_LINK, lines=lines)
    await render(call, app, t.QR_PREVIEW_CAPTION, kb.qr_back(), photo=png)
