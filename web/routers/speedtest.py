"""Client-side Speedtest Telegram Mini App (`/webapp/speedtest`) and telemetry endpoints (`/api/speedtest/*`).

Runs directly in the user's own device/network inside Telegram, measures real Ping, Jitter,
Download and Upload Mbps, renders the Black & Gold Speedtest PNG (generic title — no config name),
and sends it to the user's Telegram chat with auto-detected bot name & @username.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from aiogram.types import BufferedInputFile
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.bot_setup import create_bot
from app.services import checkhost as ch
from app.services.speedtest_render import SPEEDTEST_HTML, SpeedtestReport, render_speedtest_png, verify_tg_init_data
from app.ui.buttons import Kb, blue, green
from app.utils.text import esc
from web.runtime import get_app

logger = logging.getLogger(__name__)
router = APIRouter()

_CHUNK = b"\x55" * 65536


def _client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri:
        return xri
    return request.client.host if request.client else ""


class SpeedtestSubmission(BaseModel):
    init_data: str = ""
    download_mbps: float = Field(ge=0.0, le=20000.0)
    upload_mbps: float = Field(ge=0.0, le=20000.0)
    ping_ms: float = Field(ge=0.0, le=10000.0)
    jitter_ms: float = Field(ge=0.0, le=5000.0)


@router.get("/api/speedtest/ping")
async def api_ping():
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@router.get("/api/speedtest/down")
async def api_down(bytes: int = 8_388_608):
    total = max(65_536, min(bytes, 16_777_216))

    async def _gen():
        rem = total
        while rem > 0:
            take = min(rem, len(_CHUNK))
            yield _CHUNK[:take]
            rem -= take

    return StreamingResponse(
        _gen(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "Content-Length": str(total)},
    )


@router.post("/api/speedtest/up")
async def api_up(request: Request):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 16_777_216:
            break
    return JSONResponse({"bytes": size}, headers={"Cache-Control": "no-store"})


@router.post("/api/speedtest/report")
async def api_report(payload: SpeedtestSubmission, request: Request):
    bot_app = get_app()
    token = bot_app.config.bot_token.get_secret_value()
    user_id = verify_tg_init_data(payload.init_data, token)
    if user_id is None:
        raise HTTPException(status_code=403, detail="Invalid Telegram WebApp signature")

    ip = _client_ip(request)
    info = await ch.fetch_host_info(ip, "IP") if ip else {}
    country_str = info.get("country") or "—"
    cc = country_str.split("·", 1)[0].strip()[:2] if "·" in country_str else ""

    bot = create_bot(bot_app)
    try:
        try:
            me = await bot.me()
            brand_name = (me.first_name or "Speed iT").strip()
            bot_handle = f"@{me.username}" if me.username else "@SpeediT_Bot"
        except Exception:
            brand_name, bot_handle = "Speed iT", "@SpeediT_Bot"

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC")
        report = SpeedtestReport(
            title="Client Network Speedtest",
            client_ip=ip,
            isp_name=info.get("network_name") or "—",
            country_cc=cc,
            country_label=country_str,
            download_mbps=round(payload.download_mbps, 1),
            upload_mbps=round(payload.upload_mbps, 1),
            ping_ms=round(payload.ping_ms, 1),
            jitter_ms=round(payload.jitter_ms, 1),
            timestamp_str=now_utc,
            brand_name=brand_name,
            bot_handle=bot_handle,
            config_label="User Device · Live",
        )
        png_bytes = await asyncio.to_thread(render_speedtest_png, report)

        base_url = str(request.base_url).rstrip("/")
        if base_url.startswith("http://") and not base_url.startswith("http://127."):
            base_url = "https://" + base_url[len("http://"):]
        kb = (
            Kb()
            .row(green("🔄 تست مجدد", web_app=f"{base_url}/webapp/speedtest"))
            .markup()
        )
        caption = (
            f"⚡️ <b>گزارش تست سرعت اینترنت شما</b>\n\n"
            f"📥 دانلود: <b>{report.download_mbps:.1f} Mbps</b>\n"
            f"📤 آپلود: <b>{report.upload_mbps:.1f} Mbps</b>\n"
            f"🏓 پینگ: <b>{report.ping_ms:.1f} ms</b> · جیتر: <b>{report.jitter_ms:.1f} ms</b>\n"
            f"🌐 آی‌پی فعلی: <code>{esc(ip or '—')}</code> ({esc(country_str)})\n\n"
            f"🤖 <b>Bot:</b> {esc(bot_handle)}"
        )
        await bot.send_photo(
            chat_id=user_id,
            photo=BufferedInputFile(png_bytes, filename="speedtest-report.png"),
            caption=caption,
            reply_markup=kb,
        )
    finally:
        await bot.session.close()

    return {"ok": True}


@router.get("/webapp/speedtest", response_class=HTMLResponse)
async def webapp_speedtest():
    return HTMLResponse(SPEEDTEST_HTML)
