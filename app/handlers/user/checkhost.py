"""Auto Check-Host handler: detects standalone IPs/domains in private chats and groups
(for both users and admins), replies with '🔄 گرفتمش، درحال بررسی...', renders a branded
Black & Gold report PNG, and provides interactive probe/details buttons."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message

from app.core.context import App
from app.services import checkhost as ch
from app.services.checkhost_render import render_report_png
from app.ui.buttons import Kb, blue, green
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="user.checkhost")


class ChCB(CallbackData, prefix="ch"):
    action: str  # ping | http | dns | tcp | udp | links | full | info
    token: str


class IsHostTarget(BaseFilter):
    """Match messages whose text is a standalone IPv4/IPv6 address, domain, or URL."""

    async def __call__(self, message: Message) -> bool | dict[str, tuple[str, str]]:
        if not message.text:
            return False
        parsed = ch.extract_target(message.text)
        if parsed is None:
            return False
        return {"host_target": parsed}


def _kb(token: str, active: str = "ping") -> InlineKeyboardMarkup:
    def _btn(label: str, action: str):
        return green(label, ChCB(action=action, token=token)) if active == action else blue(label, ChCB(action=action, token=token))

    return (
        Kb()
        .row(_btn("🏓 Ping", "ping"), _btn("🌐 HTTP", "http"), _btn("🔎 DNS", "dns"))
        .row(_btn("🔌 TCP · 443", "tcp"), _btn("📡 UDP · 53", "udp"))
        .row(blue("🌐 اتصال‌های شبکه", ChCB(action="links", token=token)))
        .row(blue("👀 گزارش کامل", ChCB(action="full", token=token)), blue("👀 اطلاعات میزبان", ChCB(action="info", token=token)))
        .markup()
    )


_BOT_IDENTITY_CACHE: dict[int, tuple[str, str]] = {}


async def _bot_identity(bot: Bot) -> tuple[str, str]:
    """Auto-detect and cache the bot's display name and @username."""
    cached = _BOT_IDENTITY_CACHE.get(bot.id)
    if cached is not None:
        return cached
    try:
        me = await bot.me()
        name = (me.first_name or "Speed iT").strip()
        handle = f"@{me.username}" if me.username else "@SpeediT_Bot"
        _BOT_IDENTITY_CACHE[bot.id] = (name, handle)
        return name, handle
    except Exception:
        return "Speed iT", "@SpeediT_Bot"


def _caption(probe_label: str, target: str, info: dict[str, str], bot_handle: str) -> str:
    isp_full = info.get("isp_full") or info.get("network_name") or "—"
    country = info.get("country") or "—"
    return (
        f"📊 <b>{esc(probe_label)}</b> · <code>{esc(target)}</code>\n"
        f"🏢 <b>ASN:</b> {esc(isp_full)}\n"
        f"📍 <b>Location:</b> {esc(country)}\n\n"
        f"🤖 <b>Bot:</b> {esc(bot_handle)}"
    )


@router.message(StateFilter(None), F.text, IsHostTarget())
async def msg_auto_checkhost(message: Message, app: App, bot: Bot, host_target: tuple[str, str]) -> None:
    target, kind = host_target
    status_msg = await message.reply("🔄 گرفتمش، درحال بررسی...")

    brand_name, bot_handle = await _bot_identity(bot)
    try:
        report, detail_lines, raw = await ch.run_check(
            app, target, kind, mode="ping", brand_name=brand_name, bot_handle=bot_handle
        )
        png_bytes = await asyncio.to_thread(render_report_png, report)
        token = await ch.save_session_cache(app, target, kind, raw["info"], detail_lines)
        photo = BufferedInputFile(png_bytes, filename=f"checkhost-{target}.png")
        await message.reply_photo(
            photo=photo,
            caption=_caption(report.probe_label, target, raw["info"], bot_handle),
            reply_markup=_kb(token, "ping"),
        )
        with contextlib.suppress(Exception):
            await status_msg.delete()
    except Exception as exc:
        logger.warning("Check-Host failed for %s: %s", target, exc)
        with contextlib.suppress(Exception):
            await status_msg.edit_text(f"❗️ خطا در بررسی <code>{esc(target)}</code>. لطفاً چند لحظه دیگر دوباره تلاش کنید.")


@router.callback_query(ChCB.filter(F.action.in_({"ping", "http", "dns", "tcp", "udp"})))
async def cb_probe_switch(call: CallbackQuery, callback_data: ChCB, app: App, bot: Bot) -> None:
    cached = await ch.load_session_cache(app, callback_data.token)
    if not cached:
        await call.answer("⏳ اطلاعات این گزارش منقضی شده؛ دوباره IP یا دامنه را ارسال کنید.", show_alert=True)
        return

    mode = callback_data.action
    await call.answer(f"🔄 در حال اجرای تست {ch.MODE_LABELS.get(mode, mode.upper())}...")

    target = str(cached["target"])
    kind = str(cached["kind"])
    info = dict(cached.get("info") or {})
    brand_name, bot_handle = await _bot_identity(bot)

    try:
        report, detail_lines, raw = await ch.run_check(
            app, target, kind, mode=mode, brand_name=brand_name, bot_handle=bot_handle, host_info=info
        )
        png_bytes = await asyncio.to_thread(render_report_png, report)
        new_token = await ch.save_session_cache(app, target, kind, raw["info"], detail_lines)
        photo = BufferedInputFile(png_bytes, filename=f"checkhost-{mode}-{target}.png")
        if call.message:
            await call.message.edit_media(
                media=InputMediaPhoto(media=photo, caption=_caption(report.probe_label, target, raw["info"], bot_handle)),
                reply_markup=_kb(new_token, mode),
            )
    except Exception as exc:
        logger.warning("Check-Host switch %s failed for %s: %s", mode, target, exc)
        await call.answer("❗️ خطا در دریافت نتیجه؛ دوباره تلاش کنید.", show_alert=True)


@router.callback_query(ChCB.filter(F.action == "links"))
async def cb_network_links(call: CallbackQuery, callback_data: ChCB, app: App) -> None:
    cached = await ch.load_session_cache(app, callback_data.token)
    if not cached:
        await call.answer("⏳ منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    target = str(cached["target"])
    info = dict(cached.get("info") or {})
    ip = info.get("resolved_ip") or target
    await call.answer()
    if call.message:
        await call.message.reply(
            f"🌐 <b>اتصال‌های شبکه برای</b> <code>{esc(target)}</code>\n\n"
            f"• <b>IP رزالوشده:</b> <code>{esc(ip)}</code>\n"
            f"• <b>Check-Host:</b> https://check-host.net/ip-info?host={esc(target)}\n"
            f"• <b>BGP / ASN:</b> https://bgp.he.net/ip/{esc(ip)}\n"
            f"• <b>AbuseIPDB:</b> https://www.abuseipdb.com/check/{esc(ip)}",
            disable_web_page_preview=True,
        )


@router.callback_query(ChCB.filter(F.action == "info"))
async def cb_host_info(call: CallbackQuery, callback_data: ChCB, app: App) -> None:
    cached = await ch.load_session_cache(app, callback_data.token)
    if not cached:
        await call.answer("⏳ منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    target = str(cached["target"])
    info = dict(cached.get("info") or {})
    await call.answer()
    if call.message:
        await call.message.reply(
            f"👀 <b>اطلاعات میزبان</b> · <code>{esc(target)}</code>\n\n"
            f"• <b>IP:</b> <code>{esc(info.get('resolved_ip') or '—')}</code>\n"
            f"• <b>کشور / شهر:</b> {esc(info.get('country') or '—')} ({esc(info.get('city') or '—')})\n"
            f"• <b>شبکه / ISP:</b> {esc(info.get('network_name') or '—')}\n"
            f"• <b>ASN:</b> <code>{esc(info.get('asn') or '—')}</code>\n"
            f"• <b>رنج IP (Prefix):</b> <code>{esc(info.get('prefix') or '—')}</code>\n"
            f"• <b>دیتاسنتر / هاستینگ:</b> {esc(info.get('hosting') or 'No')}\n"
            f"• <b>امتیاز ریسک:</b> <code>{esc(info.get('risk_label') or 'LOW')}</code>"
        )


@router.callback_query(ChCB.filter(F.action == "full"))
async def cb_full_report(call: CallbackQuery, callback_data: ChCB, app: App) -> None:
    cached = await ch.load_session_cache(app, callback_data.token)
    if not cached:
        await call.answer("⏳ منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    target = str(cached["target"])
    lines = list(cached.get("details") or [])
    await call.answer()
    if call.message:
        body = "\n".join(lines[:45]) if lines else "داده‌ای ثبت نشده است."
        if len(lines) > 45:
            body += f"\n\n… و {len(lines) - 45} نود دیگر در تصویر گزارش."
        await call.message.reply(f"👀 <b>گزارش کامل نودها</b> · <code>{esc(target)}</code>\n\n{body}")
