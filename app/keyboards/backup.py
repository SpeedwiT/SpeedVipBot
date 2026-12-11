"""Keyboards of the admin section "💾 پشتیبان‌گیری" (feature H).

Callback prefixes: bk (BackupCB).
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.keyboards.common import AdminCB
from app.texts import backup as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red

INTERVAL_PRESETS = (1, 3, 6, 12, 24)
FILES_PAGE = 8


class BackupCB(CallbackData, prefix="bk"):
    """action: now | auto | interval | int (arg=hours) | intc | keep | dest | dset | dpm | send |
    files (page) | file (arg=stamp) | dl | del | delok | rs (restore a server file) | up (upload) |
    rsy (first confirm, arg=token) | rsf (final confirm, arg=token) | cancel |
    cfg (settings backup) | cfgt (toggle a section, arg=section) | cfgx (export, arg="s" with secrets) |
    cfgup (upload) | cfgok (apply, arg=token)."""

    action: str
    arg: str = ""
    page: int = 0


def section_cb() -> AdminCB:
    return AdminCB(section="backup")


def back_to_section() -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_BACK_TO_BACKUP, section_cb())).markup()


def migrate_menu(*, with_zip: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_MIG_BACKUP_NOW, BackupCB(action="now")))
    kb.row(blue(t.BTN_MIG_TO_HOST, BackupCB(action="mig_host")))
    kb.row(blue(t.BTN_MIG_TO_LINUX, BackupCB(action="mig_linux")))
    if with_zip:
        kb.row(blue(t.BTN_MIG_HOST_ZIP, BackupCB(action="mig_zip")))
    return kb.back(section_cb(), t.BTN_BACK_TO_BACKUP).markup()


def migrate_detail(*, with_zip: bool = True) -> InlineKeyboardMarkup:
    kb = Kb().row(green(t.BTN_MIG_BACKUP_NOW, BackupCB(action="now")))
    if with_zip:
        kb.row(blue(t.BTN_MIG_HOST_ZIP, BackupCB(action="mig_zip")))
    return kb.back(BackupCB(action="migrate"), t.BTN_MIGRATE).markup()


def section(auto_enabled: bool, can_restore: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_BACKUP_NOW, BackupCB(action="now")))
    kb.row(blue(t.BTN_AUTO_ON if auto_enabled else t.BTN_AUTO_OFF, BackupCB(action="auto")))
    kb.row(blue(t.BTN_INTERVAL, BackupCB(action="interval")), blue(t.BTN_KEEP, BackupCB(action="keep")))
    kb.row(blue(t.BTN_DESTINATION, BackupCB(action="dest")))
    kb.row(blue(t.BTN_FILES, BackupCB(action="files")))
    kb.row(green(t.BTN_CONFIG, BackupCB(action="cfg")))
    kb.row(blue(t.BTN_MIGRATE, BackupCB(action="migrate")))
    if can_restore:
        kb.row(red(t.BTN_RESTORE, BackupCB(action="up")))
    kb.back(AdminCB(section="home"))
    return kb.markup()


def progress() -> InlineKeyboardMarkup:
    return back_to_section()


def interval(current: int) -> InlineKeyboardMarkup:
    buttons = [
        blue(("✅ " if hours == current else "") + t.HOURS_LABEL.format(hours=hours), BackupCB(action="int", arg=str(hours)))
        for hours in INTERVAL_PRESETS
    ]
    return (
        Kb()
        .rows(buttons, width=3)
        .row(blue(t.BTN_INTERVAL_CUSTOM, BackupCB(action="intc")))
        .back(section_cb())
        .markup()
    )


def cancel() -> InlineKeyboardMarkup:
    return Kb().cancel(BackupCB(action="cancel")).markup()


def destination(has_channel: bool, send_enabled: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_SET_CHANNEL, BackupCB(action="dset")))
    if has_channel:
        kb.row(red(t.BTN_ADMINS_PM, BackupCB(action="dpm")))
    kb.row(blue(t.BTN_SEND_ON if send_enabled else t.BTN_SEND_OFF, BackupCB(action="send")))
    kb.back(section_cb())
    return kb.markup()


def files(items: list[tuple[str, str]], page: int, has_next: bool) -> InlineKeyboardMarkup:
    """items: (label, stamp)."""
    kb = Kb()
    for label, stamp in items:
        kb.row(blue(label, BackupCB(action="file", arg=stamp, page=page)))
    kb.row(
        blue(common.BTN_PREV, BackupCB(action="files", page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, BackupCB(action="files", page=page + 1)) if has_next else None,
    )
    kb.back(section_cb())
    return kb.markup()


def file(stamp: str, page: int, can_restore: bool, valid: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(t.BTN_DOWNLOAD, BackupCB(action="dl", arg=stamp, page=page)))
    if can_restore and valid:
        kb.row(red(t.BTN_RESTORE_THIS, BackupCB(action="rs", arg=stamp, page=page)))
    kb.row(red(t.BTN_DELETE, BackupCB(action="del", arg=stamp, page=page)))
    kb.row(red(t.BTN_BACK_TO_FILES, BackupCB(action="files", page=page)))
    return kb.markup()


def confirm_delete(stamp: str, page: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_DELETE_CONFIRM, BackupCB(action="delok", arg=stamp, page=page)))
        .row(red(common.BTN_CANCEL, BackupCB(action="file", arg=stamp, page=page)))
        .markup()
    )


def restore_first(token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_RESTORE_YES, BackupCB(action="rsy", arg=token)))
        .cancel(BackupCB(action="cancel"))
        .markup()
    )


def restore_final(token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(t.BTN_RESTORE_FINAL, BackupCB(action="rsf", arg=token)))
        .cancel(BackupCB(action="cancel"))
        .markup()
    )


from app.services.config_backup import PRODUCT_SECTIONS, SECTIONS as CONFIG_SECTIONS

# "Products only" is what makes a one-kind export easy: tick a kind, not everything else.
PRODUCT_ONLY = (*PRODUCT_SECTIONS, "panels", "tlds")


def config(is_super: bool, selected: set[str]) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(
        blue(t.BTN_CONFIG_ALL, BackupCB(action="cfgt", arg="*all")),
        blue(t.BTN_CONFIG_NONE, BackupCB(action="cfgt", arg="*none")),
    )
    kb.row(blue(t.BTN_CONFIG_ONLY_PRODUCTS, BackupCB(action="cfgt", arg="*products")))
    # Two per row: with thirteen sections, one per row made the screen scroll for pages.
    kb.rows(
        [
            (green if key in selected else blue)(
                ("✅ " if key in selected else "⬜️ ") + t.CONFIG_SECTION_LABELS[key],
                BackupCB(action="cfgt", arg=key),
            )
            for key in CONFIG_SECTIONS
        ],
        width=2,
    )
    if selected:
        kb.row(green(t.BTN_CONFIG_EXPORT, BackupCB(action="cfgx")))
        if is_super:
            kb.row(blue(t.BTN_CONFIG_EXPORT_SECRETS, BackupCB(action="cfgx", arg="s")))
    if is_super:
        kb.row(red(t.BTN_CONFIG_RESTORE, BackupCB(action="cfgup")))
    kb.back(section_cb())
    return kb.markup()


def back_to_config() -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_BACK_TO_CONFIG, BackupCB(action="cfg"))).markup()


def config_cancel() -> InlineKeyboardMarkup:
    return Kb().cancel(BackupCB(action="cfg")).markup()


def config_confirm(token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_CONFIG_APPLY, BackupCB(action="cfgok", arg=token)))
        .cancel(BackupCB(action="cfg"))
        .markup()
    )
