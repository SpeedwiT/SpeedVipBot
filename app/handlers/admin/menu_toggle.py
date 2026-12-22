"""Admin: turn main-menu buttons on/off (AdminCB section="menu"). See app.services.menu_items."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery

from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB, MenuToggleCB
from app.services import custom_buttons as cb_svc
from app.services import menu_items
from app.texts import admin as t
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render

router = Router(name="admin.menu_toggle")
router.callback_query.filter(IsAdmin())


async def _markup(app: App):
    from app.handlers.admin.custom_buttons import CmbCB

    off = await menu_items.disabled(app)
    custom_top = await cb_svc.list_nodes(app, parent_id=None)
    kb = Kb()
    kb.row(
        green("➕ ایجاد دکمه جدید", CmbCB(action="add", id=0)),
        blue(f"🧩 دکمه‌های سفارشی ({len(custom_top)})", CmbCB(action="list", id=0)),
    )
    for key, label, _ in menu_items.ITEMS:
        on = menu_items.is_on(off, key)
        mark = "✅" if on else "⛔️"
        button = (green if on else red)(f"{mark} {label}", MenuToggleCB(key=key))
        kb.row(button)
    return kb.back(AdminCB(section="home")).markup()


async def show(event: CallbackQuery, app: App, note: str = "") -> None:
    text = t.MENU_TOGGLE + (f"\n\n{note}" if note else "")
    await render(event, app, text, await _markup(app))


@router.callback_query(AdminCB.filter(F.section == "menu"))
async def cb_home(call: CallbackQuery, app: App) -> None:
    await show(call, app)


@router.callback_query(MenuToggleCB.filter())
async def cb_toggle(call: CallbackQuery, callback_data: MenuToggleCB, app: App) -> None:
    on = await menu_items.toggle(app, callback_data.key)
    label = menu_items.LABELS.get(callback_data.key, callback_data.key)
    await call.answer((t.MENU_TOGGLE_ON if on else t.MENU_TOGGLE_OFF).format(label=label))
    await show(call, app)
