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
from app.services import updater
from app.services.settings import K
from app.states.botlicense import WebsiteForm
from app.texts import website as t
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.text import esc, money, parse_int

router = Router(name="admin.website")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
Event = Message | CallbackQuery


class WebCB(CallbackData, prefix="web"):
    action: str  # home|price|info|code|gencode|url|buy|up|down|cert|setdomain|setport|settunnel|setcf|panel|google


async def _site_url(app: App) -> str:
    return str(await app.settings.get(K.SITE_URL) or "").strip()


async def _enabled(app: App) -> bool:
    if bl.is_vendor(app):
        return True
    return bool(await app.settings.get(K.BOT_SITE_ENABLED))


def _cert_block(app: App) -> str:
    """What the host last reported about the TLS certificate, in plain words.

    Starting the web server is not the same as holding a certificate: when the ACME challenge
    fails the site answers on http and not on https, which is exactly how this used to go unnoticed.
    """
    status = updater.last_web_status(app)
    if status is None:
        return ""
    cert = updater.parse_cert_line(status.message)
    body = ""
    if status.state == "failed":
        detail = "\n".join(
            line for line in status.message.splitlines() if not line.strip().startswith("cert=")
        ).strip()
        body += t.CERT_FAILED_OP.format(error=esc(detail[:500])) + "\n"
    if not cert.known:
        return ("\n\n" + body) if body else ""
    reason = t.CERT_REASON.format(reason=esc(cert.reason)) if cert.reason else ""
    if cert.state == "ok":
        body += t.CERT_OK.format(issuer=esc(cert.issuer or "—"), until=esc(cert.until or "—"))
    elif cert.state == "tunnel":
        body += t.CERT_TUNNEL
    elif cert.state == "internal":
        body += t.CERT_INTERNAL.format(reason=reason)
    elif cert.state == "unknown":
        body += t.CERT_UNKNOWN
    else:
        body += t.CERT_NONE.format(reason=reason)
    return t.CERT_TITLE + body


async def show_home(event: Event, app: App, note: str = "") -> None:
    url = await _site_url(app)
    code = str(await app.settings.get(K.SITE_ADMIN_CODE) or "")
    vendor = bl.is_vendor(app)
    enabled = await _enabled(app)
    kb = Kb()
    if url:
        kb.row(blue(t.BTN_OPEN, url=url), blue(t.BTN_PANEL, WebCB(action="panel")))
    if vendor:
        price = int(await app.settings.get(K.SITE_LICENSE_PRICE) or 0)
        text = t.HOME_SELLER.format(
            state=t.STATE_VENDOR, url=esc(url) or t.NONE,
            price=money(price) if price else t.NOT_SET,
            code=esc(code) or t.NOT_SET,
            install=esc(licserver.install_command(app) or t.INSTALL_DEFAULT),
        ) + t.AI_NOTE
        kb.row(blue(t.BTN_PRICE, WebCB(action="price")), blue(t.BTN_INFO, WebCB(action="info")))
        kb.row(blue(t.BTN_CODE, WebCB(action="code")), blue(t.BTN_URL, WebCB(action="url")))
        kb.row(blue(t.BTN_GOOGLE, WebCB(action="google")))
    elif enabled:
        text = t.HOME_CUSTOMER_ON.format(url=esc(url) or t.NONE, code=esc(code) or t.NOT_SET, install=t.INSTALL_DEFAULT) + t.AI_NOTE
        kb.row(blue(t.BTN_CODE, WebCB(action="code")), blue(t.BTN_URL, WebCB(action="url")))
        kb.row(blue(t.BTN_GOOGLE, WebCB(action="google")))
    else:
        info = str(await app.settings.get(K.SITE_LICENSE_INFO) or "")
        vendor_bot = str(await app.settings.get(K.BOT_VENDOR_BOT) or "")
        text = t.HOME_CUSTOMER_OFF.format(info=info, vendor=f"@{vendor_bot}" if vendor_bot else t.NONE)
        if vendor_bot:
            kb.row(green(t.BTN_BUY, url=f"https://t.me/{vendor_bot}"))
    # Deploy controls (bring the site up / domain / port / tunnel) when the website is available here.
    if (vendor or enabled) and updater.agent_installed(app):
        kb.row(green(t.BTN_DEPLOY_UP, WebCB(action="up")), blue(t.BTN_DEPLOY_DOWN, WebCB(action="down")))
        kb.row(blue(t.BTN_DOMAIN, WebCB(action="setdomain")), blue(t.BTN_PORT, WebCB(action="setport")))
        kb.row(blue(t.BTN_CF, WebCB(action="setcf")))
        kb.row(blue(t.BTN_TUNNEL, WebCB(action="settunnel")))
        kb.row(blue(t.BTN_CERT, WebCB(action="cert")))
        text += _cert_block(app)
    if vendor or enabled:
        bn = await app.settings.get(K.SITE_BOTTOM_NAV)
        bn = True if bn is None else bool(bn)
        kb.row(blue(t.BTN_BOTTOMNAV_ON if bn else t.BTN_BOTTOMNAV_OFF, WebCB(action="bottomnav")))
    kb.row(blue(t.BTN_REFRESH, WebCB(action="home")))
    kb.back(AdminCB(section="home"))
    body = f"{note}\n\n{text}" if note else text
    await render(event, app, body, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "website"))
@router.callback_query(WebCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app)


@router.callback_query(WebCB.filter(F.action == "bottomnav"))
async def cb_bottomnav(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """Toggle the website's glassy mobile bottom navigation bar."""
    await state.clear()
    current = await app.settings.get(K.SITE_BOTTOM_NAV)
    current = True if current is None else bool(current)
    await app.settings.set(K.SITE_BOTTOM_NAV, not current)
    await show_home(call, app, note=t.BOTTOMNAV_SAVED)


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
    await show_home(event, app, t.CODE_SET.format(code=esc(code), url=esc(url) or "https://..."))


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


@router.callback_query(WebCB.filter(F.action == "panel"))
async def cb_panel(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    url = await _site_url(app)
    code = str(await app.settings.get(K.SITE_ADMIN_CODE) or "")
    if not url:
        await call.answer(t.PANEL_NO_URL, show_alert=True)
        return
    if not code:
        await call.answer(t.PANEL_NO_CODE, show_alert=True)
        return
    kb = Kb().row(blue(t.BTN_PANEL, url=f"{url}/panel/{code}")).back(WebCB(action="home"))
    await render(call, app, t.PANEL_LINK.format(url=esc(url), code=esc(code)), kb.markup())


@router.callback_query(WebCB.filter(F.action == "google"))
async def cb_google(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(WebsiteForm.google_id)
    url = await _site_url(app) or "https://<site>"
    redirect = f"{url}/auth/google/callback"
    await render(call, app, t.ASK_GOOGLE_ID.format(redirect=esc(redirect)), Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.google_id, F.text, NOT_COMMAND)
async def msg_google_id(message: Message, app: App, state: FSMContext) -> None:
    val = (message.text or "").strip()
    if val in ("حذف", "delete", "-"):
        await app.settings.set(K.SITE_GOOGLE_CLIENT_ID, "")
        await app.settings.set(K.SITE_GOOGLE_SECRET, "")
        await state.clear()
        await show_home(message, app, t.GOOGLE_CLEARED)
        return
    if len(val) < 10:
        await message.answer(t.BAD_GOOGLE)
        return
    await state.update_data(google_id=val)
    await state.set_state(WebsiteForm.google_secret)
    await render(message, app, t.ASK_GOOGLE_SECRET, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.google_secret, F.text, NOT_COMMAND)
async def msg_google_secret(message: Message, app: App, state: FSMContext) -> None:
    secret = (message.text or "").strip()
    if len(secret) < 10:
        await message.answer(t.BAD_GOOGLE)
        return
    cid = str((await state.get_data()).get("google_id") or "")
    await app.settings.set(K.SITE_GOOGLE_CLIENT_ID, cid)
    await app.settings.set(K.SITE_GOOGLE_SECRET, secret)
    await state.clear()
    with __import__("contextlib").suppress(Exception):
        await message.delete()  # the message carried the secret
    await show_home(message, app, t.GOOGLE_SAVED)


# -------------------------------------------------- deploy controls (run `vipbot web` on the host)

def _web_send(app: App, cmd: str, arg: str = "") -> bool:
    if not updater.agent_installed(app):
        return False
    try:
        updater.send_web(app, cmd, arg)
    except (OSError, ValueError):
        return False
    return True


@router.callback_query(WebCB.filter(F.action.in_({"up", "down"})))
async def cb_deploy(call: CallbackQuery, callback_data: WebCB, app: App, state: FSMContext) -> None:
    await state.clear()
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    if updater.request_pending(app):
        await call.answer(t.DEPLOY_BUSY, show_alert=True)
        return
    _web_send(app, callback_data.action)
    await show_home(call, app, t.DEPLOY_SENT)


@router.callback_query(WebCB.filter(F.action == "cert"))
async def cb_cert(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """Ask the host to re-check the certificate and report back."""
    await state.clear()
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    if updater.request_pending(app):
        await call.answer(t.DEPLOY_BUSY, show_alert=True)
        return
    _web_send(app, "cert")
    await show_home(call, app, t.CERT_SENT)


@router.callback_query(WebCB.filter(F.action == "setdomain"))
async def cb_setdomain(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    await state.set_state(WebsiteForm.domain)
    await render(call, app, t.ASK_DOMAIN, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.domain, F.text, NOT_COMMAND)
async def msg_domain(message: Message, app: App, state: FSMContext) -> None:
    domain = (message.text or "").strip().lower().removeprefix("http://").removeprefix("https://").split("/")[0]
    if not domain or " " in domain or "." not in domain:
        await message.answer(t.BAD_DOMAIN)
        return
    await state.clear()
    _web_send(app, "domain", domain)
    await show_home(message, app, t.DEPLOY_SENT)


@router.callback_query(WebCB.filter(F.action == "setport"))
async def cb_setport(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    await state.set_state(WebsiteForm.port)
    await render(call, app, t.ASK_PORT, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.port, F.text, NOT_COMMAND)
async def msg_port(message: Message, app: App, state: FSMContext) -> None:
    value = parse_int(message.text or "")
    if value is None or not (1 <= value <= 65535):
        await message.answer(t.BAD_PORT)
        return
    await state.clear()
    _web_send(app, "port", str(value))
    await show_home(message, app, t.DEPLOY_SENT)


@router.callback_query(WebCB.filter(F.action == "setcf"))
async def cb_setcf(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    await state.set_state(WebsiteForm.cf_domain)
    await render(call, app, t.ASK_CF_DOMAIN, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.cf_domain, F.text, NOT_COMMAND)
async def msg_cf_domain(message: Message, app: App, state: FSMContext) -> None:
    domain = (message.text or "").strip().lower().removeprefix("http://").removeprefix("https://").split("/")[0]
    if not domain or " " in domain or "." not in domain:
        await message.answer(t.BAD_CF_DOMAIN)
        return
    await state.update_data(cf_domain=domain)
    await state.set_state(WebsiteForm.cf_token)
    await render(message, app, t.ASK_CF_TOKEN, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.cf_token, F.text, NOT_COMMAND)
async def msg_cf_token(message: Message, app: App, state: FSMContext) -> None:
    token = (message.text or "").strip()
    if len(token) < 20:
        await message.answer(t.BAD_CF_TOKEN)
        return
    domain = str((await state.get_data()).get("cf_domain") or "")
    await state.clear()
    # delete the message carrying the secret token, then run it on the host.
    with __import__("contextlib").suppress(Exception):
        await message.delete()
    if updater.agent_installed(app):
        try:
            updater.send_web(app, "cf", domain, token)
        except (OSError, ValueError):
            pass
    await show_home(message, app, t.DEPLOY_SENT)


@router.callback_query(WebCB.filter(F.action == "settunnel"))
async def cb_settunnel(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not updater.agent_installed(app):
        await render(call, app, t.NO_AGENT, Kb().back(WebCB(action="home")).markup())
        return
    await state.set_state(WebsiteForm.tunnel)
    await render(call, app, t.ASK_TUNNEL, Kb().back(WebCB(action="home")).markup())


@router.message(WebsiteForm.tunnel, F.text, NOT_COMMAND)
async def msg_tunnel(message: Message, app: App, state: FSMContext) -> None:
    token = (message.text or "").strip()
    if len(token) < 10:
        await message.answer(t.BAD_TUNNEL)
        return
    await state.clear()
    _web_send(app, "tunnel", token)
    await show_home(message, app, t.DEPLOY_SENT)


@router.message(WebsiteForm.url, F.text, NOT_COMMAND)
async def msg_url(message: Message, app: App, state: FSMContext) -> None:
    url = (message.text or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        await message.answer(t.BAD_URL)
        return
    await app.settings.set(K.SITE_URL, url)
    await state.clear()
    await show_home(message, app, t.SAVED)
