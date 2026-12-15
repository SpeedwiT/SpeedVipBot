"""Admin panel shell keyboards and callback data (feature F).

Callback prefixes (all start with `h`):
  hst StatsCB        statistics period
  hu  UserCB         users section actions (search, balance/ban/message forms); the users list and the
                     user card are the shared AdminListCB(what="users"/"user") handled by feature F
  hb  BroadcastCB    broadcast form, progress, history
  hs  SettingsCB     general settings items and forms
  hc  ColorModeCB    button color mode picker (shared by settings and theme)
  he  EmojiCB        premium emoji list / add / delete
  ht  ThemeCB        button theme (groups, buttons, styles, label/icon forms) and QR card
  hf  ForceJoinAdminCB  force-join channels
  hm  AdminsCB       admins list / add / remove
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.keyboards.common import AdminCB, AdminListCB, MenuCB
from app.texts import admin as t
from app.texts import diagnostics as diag_texts
from app.texts import monitor as mon_texts
from app.texts import channel_post as channel_post_texts
from app.texts import common
from app.ui.buttons import Kb, blue, green, red


class StatsCB(CallbackData, prefix="hst"):
    period: str = "today"  # today | week | month | all


class UserCB(CallbackData, prefix="hu"):
    """User actions (the list and the card itself are `AdminListCB(what="users"/"user")`).

    action: home | search | add | sub | skip | bal_ok | ban | ban_ok | unban | reset_test | msg | msg_ok |
    cancel."""

    action: str
    id: int = 0


class UserMsgBtnCB(CallbackData, prefix="hum"):
    """Glass-button builder for direct messages to a user.

    action: builder | add | color | icon_skip | target | clear | preview | review | editcontent."""

    action: str
    id: int = 0
    arg: str = ""


class GiftCB(CallbackData, prefix="hg"):
    """Gifting a product to a user. action: kind (id=user) | prod (id=user, arg=kind) |
    pick (id=product, arg=user) | ok (id=product, arg=user)."""

    action: str
    id: int = 0
    arg: str = ""


class BroadcastCB(CallbackData, prefix="hb"):
    """action: new | send | cancel | view | stop | stop_ok | history | active |
    builder | editcontent | add | color | target | clear | preview (arg = colour/target key)."""

    action: str
    id: int = 0
    arg: str = ""


class ChannelPostCB(CallbackData, prefix="cp"):
    """Channel-post composer. action: home | add | target | clear | preview | send | editcontent |
    back. arg carries a deep-link target key or "_url"."""

    action: str
    arg: str = ""


class SettingsCB(CallbackData, prefix="hs"):
    """action: shop | shop_ok | welcome | welcome_edit | welcome_ok | welcome_reset | group | group_step1 |
    group_step2 | group_ok | group_clear | support | support_set | support_ok | support_clear | maint |
    force | reminders | rem_add | rem_ok | rem_del | cancel."""

    action: str
    arg: int = 0


class ColorModeCB(CallbackData, prefix="hc"):
    """mode: "" shows the picker; native | emoji | both selects. back: settings | theme."""

    mode: str = ""
    back: str = "settings"


class EmojiCB(CallbackData, prefix="he"):
    """action: list | add | ok | del | del_ok | cancel."""

    action: str
    id: int = 0
    page: int = 0


class ThemeCB(CallbackData, prefix="ht"):
    """Button theme and QR card. `key` is a short hash of the button's theme key.

    action: home | groups | group | btn | style | label | label_ok | icon | icon_ok | icon_del | reset |
    reset_all | reset_all_ok | noop | qr | qr_toggle | qr_brand | qr_brand_ok | qr_brand_clear | qr_sub |
    qr_sub_ok | qr_sub_clear | qr_sub_default | qr_bg | qr_bg_ok | qr_bg_del | qr_preview | cancel.
    """

    action: str
    key: str = ""
    group: str = ""
    page: int = 0
    style: str = ""


class ForceJoinAdminCB(CallbackData, prefix="hf"):
    """action: list | view | toggle | check | del | del_ok | add | use_title | use_public | make_link | ok |
    toggle_all | cancel."""

    action: str
    id: int = 0


class AdminsCB(CallbackData, prefix="hm"):
    """action: list | add | ok | del | del_ok | cancel."""

    action: str
    id: int = 0


# ---------------------------------------------------------------- generic helpers


def admin_back(text: str | None = None) -> InlineKeyboardButton:
    return red(text or common.BTN_BACK, AdminCB(section="home"))


def back_only(callback: CallbackData | str, text: str | None = None) -> InlineKeyboardMarkup:
    return Kb().back(callback, text).markup()


def cancel_kb(callback: CallbackData | str) -> InlineKeyboardMarkup:
    return Kb().cancel(callback).markup()


def skip_cancel(skip: CallbackData | str, cancel: CallbackData | str) -> InlineKeyboardMarkup:
    return Kb().row(blue(common.BTN_SKIP, skip)).cancel(cancel).markup()


def confirm_cancel(
    confirm: CallbackData | str, cancel: CallbackData | str, confirm_text: str | None = None
) -> InlineKeyboardMarkup:
    return Kb().row(green(confirm_text or common.BTN_CONFIRM, confirm), red(common.BTN_CANCEL, cancel)).markup()


def danger_confirm(confirm: CallbackData | str, cancel: CallbackData | str, confirm_text: str) -> InlineKeyboardMarkup:
    """Confirmation of a destructive action (delete/ban/stop): both the action and cancel are red."""
    return Kb().row(red(confirm_text, confirm), red(common.BTN_CANCEL, cancel)).markup()


def selected(label: str, is_selected: bool) -> str:
    return t.SELECTED.format(label=label) if is_selected else label


# ---------------------------------------------------------------- admin home


def admin_home(*, vendor: bool = False, creator: bool = False, host_mode: bool = False) -> InlineKeyboardMarkup:
    """`vendor`: the seller's bot (creator panel for selling bot licenses); `creator`: a logged-in creator."""

    # The admin panel menu is all red (danger style), by request.
    def b(label: str, section: str) -> InlineKeyboardButton:
        return red(label, AdminCB(section=section))

    from app.keyboards.botlicense import BlCB
    from app.texts import botlicense as bl

    kb = Kb()
    if vendor:
        from app.texts import managed as managed_texts
        kb.row(red(bl.BTN_CR_PANEL, AdminCB(section="vendor")), red(managed_texts.BTN_MANAGED, AdminCB(section="managed")))
    elif creator:
        kb.row(red(bl.BTN_CR_PANEL, BlCB(action="creator")))
    if not vendor:
        kb.row(red("فروش لایسنس ربات 🤖", AdminCB(section="resell_license")))
    kb = (
        kb
        .row(b(t.BTN_STATS, "stats"), b(t.BTN_USERS, "users"))
        .row(b(t.BTN_DATA, "data"), b(t.BTN_BACKUP, "backup"))
        .row(b(t.BTN_PAYMENTS, "payments"), b(t.BTN_RATES, "rates"))
        .row(b(t.BTN_DISCOUNTS, "discounts"), b(t.BTN_UPDATER, "updater"))
        .row(b(diag_texts.BTN_DIAG, "diag"), b(mon_texts.BTN_MONITOR, "monitor"))
        .row(b(t.BTN_PANELS, "panels"), b(t.BTN_VPN, "vpn"))
        .row(b(t.BTN_VPS, "vps"), b(t.BTN_HOST_ADMIN, "host"))
        .row(b(t.BTN_DOMAINS, "domains"), b(t.BTN_RESELLER, "reseller"))
        .row(b(common.BTN_VIRTUAL, "virtual"), b(t.BTN_REFERRAL, "referral"))
        .row(b(t.BTN_TICKETS, "tickets"), b(t.BTN_AI, "ai"))
        .row(b(t.BTN_TUTORIALS, "tutorials"), b(t.BTN_BROADCAST, "broadcast"))
        .row(b(channel_post_texts.BTN_CHANNEL_POST, "channelpost"))
        .row(b(t.BTN_FORCE_JOIN, "force_join"), b(t.BTN_EMOJI, "emoji"))
        .row(b(t.BTN_THEME, "theme"), b(t.BTN_SETTINGS, "settings"))
        .row(b(t.BTN_ADMINS, "admins"), b(bl.BTN_BL_STATUS, "botlicense"))
    )
    if host_mode:
        kb.row(b(t.BTN_WEBSITE, "website"), b(t.BTN_HOST_PANEL, "host_panel"))
    else:
        kb.row(b(t.BTN_WEBSITE, "website"))
        kb.row(b(t.BTN_RESTART, "restart"))
    kb.row(b(t.BTN_MENU_TOGGLE, "menu"))
    return kb.row(red(t.BTN_BOT_MENU, MenuCB(action="home"))).markup()


PERIODS = (("today", t.BTN_PERIOD_TODAY), ("week", t.BTN_PERIOD_WEEK), ("month", t.BTN_PERIOD_MONTH), ("all", t.BTN_PERIOD_ALL))


def stats(period: str) -> InlineKeyboardMarkup:
    buttons = [blue(selected(label, key == period), StatsCB(period=key)) for key, label in PERIODS]
    return (
        Kb()
        .row(*buttons[:2])
        .row(*buttons[2:])
        .row(blue(t.BTN_REFRESH, StatsCB(period=period)))
        .row(admin_back())
        .markup()
    )


# ---------------------------------------------------------------- users

USER_FILTERS = (
    ("", t.BTN_FILTER_ALL),
    ("buyers", t.BTN_FILTER_BUYERS),
    ("balance", t.BTN_FILTER_BALANCE),
    ("banned", t.BTN_FILTER_BANNED),
    ("today", t.BTN_FILTER_TODAY),
    ("week", t.BTN_FILTER_WEEK),
)


def users_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(t.BTN_USER_SEARCH, UserCB(action="search")), blue(t.BTN_USER_LIST, AdminListCB(what="users")))
        .row(admin_back())
        .markup()
    )


def users_filters(current: str) -> list[InlineKeyboardButton]:
    return [blue(selected(label, key == current), AdminListCB(what="users", f=key)) for key, label in USER_FILTERS]


def user_card(user_id: int, *, banned: bool, f: str = "", page: int = 0, cards: int = 0) -> InlineKeyboardMarkup:
    from app.keyboards.kyc import AdminKycCB

    kb = Kb()
    kb.row(green(t.BTN_BALANCE_ADD, UserCB(action="add", id=user_id)), red(t.BTN_BALANCE_SUB, UserCB(action="sub", id=user_id)))
    kb.row(
        blue(t.BTN_USER_ORDERS, AdminListCB(what="orders", id=user_id)),
        blue(t.BTN_USER_INVOICES, AdminListCB(what="invoices", id=user_id)),
    )
    kb.row(blue(t.BTN_USER_TX, AdminListCB(what="tx", id=user_id)), green(t.BTN_USER_MESSAGE, UserCB(action="msg", id=user_id)))
    kb.row(green(t.BTN_BILL, UserCB(action="bill", id=user_id)))
    kb.row(
        green(t.BTN_UNBAN, UserCB(action="unban", id=user_id)) if banned else red(t.BTN_BAN, UserCB(action="ban", id=user_id)),
        blue(t.BTN_RESET_TEST, UserCB(action="reset_test", id=user_id)),
    )
    kb.row(blue(t.BTN_USER_CARDS.format(count=cards), AdminKycCB(action="user", id=user_id)))
    kb.row(green(t.BTN_GIFT, GiftCB(action="kind", id=user_id)))
    kb.row(blue(t.BTN_USER_REFRESH, AdminListCB(what="user", id=user_id, f=f, page=page)))
    kb.back(AdminListCB(what="users", f=f, page=page), t.BTN_USERS_BACK)
    return kb.markup()


def gift_kinds(user_id: int, kinds: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """`kinds` is [(label, kind value)] — only the kinds a gift can create end to end."""
    kb = Kb().rows([blue(label, GiftCB(action="prod", id=user_id, arg=value)) for label, value in kinds], width=2)
    return kb.back(AdminListCB(what="user", id=user_id), t.BTN_USERS_BACK).markup()


def gift_products(user_id: int, kind: str, items: list[tuple[str, int]]) -> InlineKeyboardMarkup:
    kb = Kb().rows([blue(label, GiftCB(action="pick", id=pid, arg=str(user_id))) for label, pid in items], width=1)
    return kb.back(GiftCB(action="kind", id=user_id), t.BTN_USERS_BACK).markup()


def gift_confirm(user_id: int, product_id: int, kind: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_GIFT_SEND, GiftCB(action="ok", id=product_id, arg=str(user_id))))
        .row(blue(t.BTN_GIFT_BACK, GiftCB(action="prod", id=user_id, arg=kind)))
        .back(AdminListCB(what="user", id=user_id), t.BTN_USERS_BACK)
        .markup()
    )


def user_back(user_id: int) -> InlineKeyboardMarkup:
    return back_only(AdminListCB(what="user", id=user_id))


# ---------------------------------------------------------------- broadcast


def broadcast_home(active_id: int | None) -> InlineKeyboardMarkup:
    kb = Kb()
    if active_id:
        kb.row(blue(t.BTN_BROADCAST_ACTIVE, BroadcastCB(action="view", id=active_id)))
    else:
        kb.row(green(t.BTN_BROADCAST_NEW, BroadcastCB(action="new")))
    kb.row(blue(t.BTN_BROADCAST_HISTORY, BroadcastCB(action="history")))
    kb.row(admin_back())
    return kb.markup()


def broadcast_progress(broadcast_id: int, running: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if running:
        kb.row(blue(t.BTN_REFRESH, BroadcastCB(action="view", id=broadcast_id)), red(t.BTN_STOP, BroadcastCB(action="stop", id=broadcast_id)))
    kb.back(AdminCB(section="broadcast"))
    return kb.markup()


# ---------------------------------------------------------------- settings


def settings_home(
    maintenance: bool,
    force_join: bool,
    reply_mode: bool = False,
    persistent: bool = False,
    rich_ui: bool = True,
    loading: bool = True,
    phone_verify: bool = False,
    phone_iran_only: bool = False,
) -> InlineKeyboardMarkup:
    kb = (
        Kb()
        .row(blue(t.BTN_SET_SHOP, SettingsCB(action="shop")), blue(t.BTN_SET_WELCOME, SettingsCB(action="welcome")))
        .row(blue(t.BTN_SET_GROUP, SettingsCB(action="group")), blue(t.BTN_SET_SUPPORT, SettingsCB(action="support")))
        .row(green(t.BTN_MAINT_ON if maintenance else t.BTN_MAINT_OFF, SettingsCB(action="maint")))
        .row(green(t.BTN_FJ_ON if force_join else t.BTN_FJ_OFF, SettingsCB(action="force")))
        .row(
            green("📱 احراز شماره: روشن ✅", SettingsCB(action="phone_toggle"))
            if phone_verify
            else blue("📱 احراز شماره: خاموش ⏸", SettingsCB(action="phone_toggle")),
            blue("🇮🇷 فقط ایران (+98)" if phone_iran_only else "🌍 همه شماره‌ها", SettingsCB(action="phone_iran")),
        )
        .row(green(t.BTN_RICH_UI_ON, SettingsCB(action="rich")) if rich_ui else blue(t.BTN_RICH_UI_OFF, SettingsCB(action="rich")))
        .row(green(t.BTN_LOADING_ON, SettingsCB(action="loading")) if loading else blue(t.BTN_LOADING_OFF, SettingsCB(action="loading")))
        .row(blue(t.BTN_KB_REPLY if reply_mode else t.BTN_KB_INLINE, SettingsCB(action="kbmode")))
    )
    if reply_mode:  # only meaningful while the main menu is a reply keyboard
        kb.row(blue(t.BTN_KB_PERSIST_ON if persistent else t.BTN_KB_PERSIST_OFF, SettingsCB(action="kbpersist")))
    return (
        kb.row(blue(t.BTN_SET_COLORS, ColorModeCB(back="settings")), blue(t.BTN_SET_REMINDERS, SettingsCB(action="reminders")))
        .row(admin_back())
        .markup()
    )


def settings_back() -> InlineKeyboardMarkup:
    return back_only(AdminCB(section="settings"), t.BTN_SETTINGS_BACK)


COLOR_MODES = (("native", t.BTN_COLOR_NATIVE), ("emoji", t.BTN_COLOR_EMOJI), ("both", t.BTN_COLOR_BOTH))


def color_modes(current: str, back: str) -> InlineKeyboardMarkup:
    kb = Kb()
    for mode, label in COLOR_MODES:
        kb.row(blue(selected(label, mode == current), ColorModeCB(mode=mode, back=back)))
    kb.back(AdminCB(section="theme" if back == "theme" else "settings"))
    return kb.markup()


# ---------------------------------------------------------------- force join


def force_join_cancel() -> InlineKeyboardMarkup:
    return cancel_kb(ForceJoinAdminCB(action="cancel"))


# ---------------------------------------------------------------- theme


def theme_home(
    rich_ui: bool = True,
    loading: bool = True,
    colored_buttons: bool = True,
    scheme_label: str = "استاندارد",
) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            green("🎨 دکمه‌های رنگی: روشن ✅", ThemeCB(action="colors_toggle"))
            if colored_buttons
            else red("🎨 دکمه‌های رنگی: خاموش ❌", ThemeCB(action="colors_toggle"))
        )
        .row(blue(f"🖌 پالت رنگ: {scheme_label}", ThemeCB(action="scheme_menu")))
        .row(blue(t.BTN_THEME_BUTTONS, ThemeCB(action="groups")))
        .row(blue(t.BTN_THEME_QR, ThemeCB(action="qr")))
        .row(green(t.BTN_RICH_UI_ON, ThemeCB(action="rich_toggle")) if rich_ui else blue(t.BTN_RICH_UI_OFF, ThemeCB(action="rich_toggle")))
        .row(green(t.BTN_LOADING_ON, ThemeCB(action="loading_toggle")) if loading else blue(t.BTN_LOADING_OFF, ThemeCB(action="loading_toggle")))
        .row(blue(t.BTN_LOADING_EMOJI, ThemeCB(action="loading_emoji")))
        .row(blue(t.BTN_SET_COLORS, ColorModeCB(back="theme")))
        .row(red(t.BTN_THEME_RESET_ALL, ThemeCB(action="reset_all")))
        .row(admin_back())
        .markup()
    )


def qr_home(enabled: bool, has_background: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_QR_ON if enabled else t.BTN_QR_OFF, ThemeCB(action="qr_toggle")))
    kb.row(blue(t.BTN_QR_BRAND, ThemeCB(action="qr_brand")), blue(t.BTN_QR_SUBTITLE, ThemeCB(action="qr_sub")))
    kb.row(
        green(t.BTN_QR_UPLOAD, ThemeCB(action="qr_bg")),
        red(t.BTN_QR_REMOVE_BG, ThemeCB(action="qr_bg_del")) if has_background else None,
    )
    kb.row(blue(t.BTN_QR_PREVIEW, ThemeCB(action="qr_preview")))
    kb.back(AdminCB(section="theme"))
    return kb.markup()


def qr_back() -> InlineKeyboardMarkup:
    return back_only(ThemeCB(action="qr"), t.BTN_QR_BACK)


__all__ = [
    "AdminsCB",
    "BroadcastCB",
    "ColorModeCB",
    "EmojiCB",
    "ForceJoinAdminCB",
    "SettingsCB",
    "StatsCB",
    "ThemeCB",
    "UserCB",
]
