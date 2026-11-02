"""Admin «وب‌سایت» section (AdminCB section='website').

Manage the SpeedShop website from inside the bot:
- seller (vendor) bot: set the website-license price and description, the admin entry code, the public URL,
  and open the site. Enabling the website per customer is done on each license card (see vendor.py).
- customer bot: when the website add-on is enabled, open the site and set its admin entry code / URL;
  when it is not, see how to obtain a license and reach the seller.

The website process is independent; this screen only reads/writes shared settings, which the website and
the `vipbot web` CLI both use.
"""

from __future__ import annotations

import secrets
import string

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import licserver
from app.services.settings import K
from app.states.botlicense import WebsiteForm
from app.texts import website as t
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.text import money, parse_int

router = Router(name="admin.website")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
Event = Message | CallbackQuery


class WebCB(CallbackData, prefix="web"):
    action: str  # home | price | info | code | gencode | url | buy


async def _site_url(app: App) -> str:
    return str(await app.settings.get(K.SITE_URL) or "").strip()


async def _enabled(app: App) -> bool:
    if bl.is_vendor(app):
        return True
    return bool(await app.settings.get(K.BOT_SITE_ENABLED))


async def show_home(event: Event, app: App, note: str = "") -> None:
    url = await _site_url(app)
    code = str(await app.settings.get(K.SITE_ADMIN_CODE) or "")
    vendor = bl.is_vendor(app)
    enabled = await _enabled(app)
    kb = Kb()
    if url:
        kb.row(blue(t.BTN_OPEN, url=url))
    if vendor:
        price = int(await app.settings.get(K.SITE_LICENSE_PRICE) or 0)
        text = t.HOME_SELLER.format(
            state=t.STATE_VENDOR, url=url or t.NONE,
            price=money(price) if price else t.NOT_SET,
            code=code or t.NOT_SET, install=licserver.install_command(app) or t.INSTALL_DEFAULT,
        )
        kb.row(blue(t.BTN_PRICE, WebCB(action="price")), blue(t.BTN_INFO, WebCB(action="info")))
        kb.row(blue(t.BTN_CODE, WebCB(action="code")), blue(t.BTN_URL, WebCB(action="url")))
    elif enabled:
        text = t.HOME_CUSTOMER_ON.format(url=url or t.NONE, code=code or t.NOT_SET, install=t.INSTALL_DEFAULT)
        kb.row(blue(t.BTN_CODE, WebCB(action="code")), blue(t.BTN_URL, WebCB(action="url")))
    else:
        info = str(await app.settings.get(K.SITE_LICENSE_INFO) or "")
        vendor_bot = str(await app.settings.get(K.BOT_VENDOR_BOT) or "")
        text = t.HOME_CUSTOMER_OFF.format(info=info, vendor=f"@{vendor_bot}" if vendor_bot else t.NONE)
        if vendor_bot:
            kb.row(green(t.BTN_BUY, url=f"https://t.me/{vendor_bot}"))
    kb.row(blue(t.BTN_REFRESH, WebCB(action="home")))
    kb.back(AdminCB(section="home"))
    body = f"{note}\n\n{text}" if note else text
    await render(event, app, body, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "website"))
@router.callback_query(WebCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app)


@router.callback_query(WebCB.filter(F.action == "price"))
async def cb_price(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not bl.is_vendor(app):
        await call.answer()
        return
    await state.set_state(WebsiteForm.price)
    await render(call, app, t.ASK_PRICE, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.price, F.text, NOT_COMMAND)
async def msg_price(message: Message, app: App, state: FSMContext) -> None:
    value = parse_int(message.text or "")
    if value is None or value < 0:
        await message.answer(t.BAD_PRICE)
        return
    await app.settings.set(K.SITE_LICENSE_PRICE, value)
    await state.clear()
    await show_home(message, app, t.SAVED)


@router.callback_query(WebCB.filter(F.action == "info"))
async def cb_info(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not bl.is_vendor(app):
        await call.answer()
        return
    await state.set_state(WebsiteForm.info)
    await render(call, app, t.ASK_INFO, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.info, F.text, NOT_COMMAND)
async def msg_info(message: Message, app: App, state: FSMContext) -> None:
    await app.settings.set(K.SITE_LICENSE_INFO, (message.text or "").strip()[:2000])
    await state.clear()
    await show_home(message, app, t.SAVED)


@router.callback_query(WebCB.filter(F.action == "code"))
async def cb_code(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(WebsiteForm.admin_code)
    kb = Kb().row(green(t.BTN_GEN_CODE, WebCB(action="gencode"))).back(WebCB(action="home"))
    await render(call, app, t.ASK_CODE, kb.markup())


def _random_code(n: int = 12) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


async def _save_code(event: Event, app: App, state: FSMContext, code: str) -> None:
    await app.settings.set(K.SITE_ADMIN_CODE, code)
    await state.clear()
    url = await _site_url(app)
    await show_home(event, app, t.CODE_SET.format(code=code, url=url or "https://<site>"))


@router.callback_query(WebsiteForm.admin_code, WebCB.filter(F.action == "gencode"))
async def cb_gencode(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _save_code(call, app, state, _random_code())


@router.message(WebsiteForm.admin_code, F.text, NOT_COMMAND)
async def msg_code(message: Message, app: App, state: FSMContext) -> None:
    code = (message.text or "").strip()
    if len(code) < 6:
        await message.answer(t.BAD_CODE)
        return
    await _save_code(message, app, state, code)


@router.callback_query(WebCB.filter(F.action == "url"))
async def cb_url(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(WebsiteForm.url)
    await render(call, app, t.ASK_URL, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.url, F.text, NOT_COMMAND)
async def msg_url(message: Message, app: App, state: FSMContext) -> None:
    url = (message.text or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        await message.answer(t.BAD_URL)
        return
    await app.settings.set(K.SITE_URL, url)
    await state.clear()
    await show_home(message, app, t.SAVED)
