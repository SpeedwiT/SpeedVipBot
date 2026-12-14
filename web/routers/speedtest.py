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
from app.services.speedtest_render import SpeedtestReport, render_speedtest_png, verify_tg_init_data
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


_HTML = """<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>تست سرعت اینترنت</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  :root { --bg:#09090b; --card:#141210; --gold:#f59e0b; --gold2:#fde68a; --green:#10b981; --red:#ef4444; --txt:#fafaf9; --muted:#a8a29e; }
  * { box-sizing:border-box; margin:0; padding:0; font-family:system-ui,-apple-system,sans-serif; }
  body { background:var(--bg); color:var(--txt); min-height:100vh; display:flex; align-items:center; justify-content:center; padding:18px; }
  .wrap { width:100%; max-width:420px; background:var(--card); border:1px solid #78350f; border-radius:20px; padding:22px; box-shadow:0 20px 50px rgba(0,0,0,.6); }
  .top { display:flex; align-items:center; justify-content:space-between; margin-bottom:18px; border-bottom:1px solid #292524; padding-bottom:12px; }
  .brand { font-weight:800; font-size:17px; color:var(--gold2); letter-spacing:.5px; }
  .badge { font-size:11px; padding:4px 10px; border-radius:999px; background:#1c1917; border:1px solid #78350f; color:var(--gold); }
  .gauge { text-align:center; padding:18px 0; }
  .speed { font-size:52px; font-weight:800; color:var(--gold2); line-height:1; }
  .unit { font-size:13px; color:var(--muted); margin-top:6px; }
  .phase { font-size:14px; color:var(--gold); margin-top:10px; min-height:20px; }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin:16px 0; }
  .box { background:#1c1917; border:1px solid #292524; border-radius:12px; padding:12px; text-align:center; }
  .lbl { font-size:11px; color:var(--muted); margin-bottom:4px; }
  .val { font-size:19px; font-weight:700; color:#fff; }
  .btn { width:100%; padding:14px; border:0; border-radius:12px; background:linear-gradient(135deg,#f59e0b,#d97706); color:#111; font-weight:800; font-size:15px; cursor:pointer; }
  .btn:disabled { opacity:.55; cursor:wait; }
  .note { text-align:center; font-size:12px; color:var(--muted); margin-top:12px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="brand">⚡ LIVE SPEEDTEST</div>
    <div class="badge" id="statusBadge">آماده تست</div>
  </div>
  <div class="gauge">
    <div class="speed" id="mainSpeed">0.0</div>
    <div class="unit" id="mainUnit">Mbps</div>
    <div class="phase" id="phaseText">برای تست سرعت واقعی با نت خودتان دکمه زیر را بزنید</div>
  </div>
  <div class="grid">
    <div class="box"><div class="lbl">دانلود (Download)</div><div class="val" id="dlVal">—</div></div>
    <div class="box"><div class="lbl">آپلود (Upload)</div><div class="val" id="ulVal">—</div></div>
    <div class="box"><div class="lbl">پینگ (Ping)</div><div class="val" id="pingVal">—</div></div>
    <div class="box"><div class="lbl">جیتر (Jitter)</div><div class="val" id="jitVal">—</div></div>
  </div>
  <button class="btn" id="startBtn" onclick="runTest()">🚀 شروع تست سرعت</button>
  <div class="note" id="noteText">پس از پایان تست، تصویر گزارش به‌صورت خودکار در چت ربات ارسال می‌شود.</div>
</div>
<script>
const tg = window.Telegram && window.Telegram.WebApp;
if (tg) { tg.ready(); tg.expand(); }

async function measurePing() {
  const times = [];
  for (let i = 0; i < 7; i++) {
    const t0 = performance.now();
    await fetch('/api/speedtest/ping?t=' + Date.now() + '_' + i, { cache: 'no-store' });
    const dt = performance.now() - t0;
    if (i > 0) times.push(dt);
  }
  const avg = times.reduce((a, b) => a + b, 0) / times.length;
  let jit = 0;
  for (let i = 1; i < times.length; i++) jit += Math.abs(times[i] - times[i - 1]);
  jit = times.length > 1 ? jit / (times.length - 1) : 0;
  return { ping: avg, jitter: jit };
}

async function measureDownload() {
  const t0 = performance.now();
  const resp = await fetch('/api/speedtest/down?bytes=8388608&t=' + Date.now(), { cache: 'no-store' });
  const reader = resp.body.getReader();
  let received = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    received += value.length;
    const sec = Math.max((performance.now() - t0) / 1000, 0.05);
    const mbps = (received * 8) / (sec * 1e6);
    document.getElementById('mainSpeed').textContent = mbps.toFixed(1);
    document.getElementById('dlVal').textContent = mbps.toFixed(1) + ' Mbps';
  }
  const sec = Math.max((performance.now() - t0) / 1000, 0.05);
  return (received * 8) / (sec * 1e6);
}

async function measureUpload() {
  const buf = new Uint8Array(3 * 1024 * 1024);
  const t0 = performance.now();
  await fetch('/api/speedtest/up?t=' + Date.now(), { method: 'POST', body: buf, cache: 'no-store' });
  const sec = Math.max((performance.now() - t0) / 1000, 0.05);
  return (buf.byteLength * 8) / (sec * 1e6);
}

async function runTest() {
  const btn = document.getElementById('startBtn');
  btn.disabled = true;
  document.getElementById('statusBadge').textContent = 'در حال تست...';
  try {
    document.getElementById('phaseText').textContent = '🏓 در حال اندازه‌گیری پینگ و جیتر...';
    const { ping, jitter } = await measurePing();
    document.getElementById('pingVal').textContent = ping.toFixed(1) + ' ms';
    document.getElementById('jitVal').textContent = jitter.toFixed(1) + ' ms';

    document.getElementById('phaseText').textContent = '📥 در حال تست سرعت دانلود...';
    const dl = await measureDownload();
    document.getElementById('dlVal').textContent = dl.toFixed(1) + ' Mbps';

    document.getElementById('phaseText').textContent = '📤 در حال تست سرعت آپلود...';
    const ul = await measureUpload();
    document.getElementById('ulVal').textContent = ul.toFixed(1) + ' Mbps';
    document.getElementById('mainSpeed').textContent = dl.toFixed(1);

    document.getElementById('phaseText').textContent = '🖼 در حال ارسال تصویر گزارش به ربات...';
    const initData = (tg && tg.initData) ? tg.initData : '';
    const r = await fetch('/api/speedtest/report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ init_data: initData, download_mbps: dl, upload_mbps: ul, ping_ms: ping, jitter_ms: jitter })
    });
    if (!r.ok) throw new Error('report_failed');
    document.getElementById('statusBadge').textContent = 'تکمیل شد ✅';
    document.getElementById('phaseText').textContent = '✅ تصویر گزارش در چت ربات ارسال شد!';
    if (tg) setTimeout(() => tg.close(), 1200);
  } catch (e) {
    document.getElementById('statusBadge').textContent = 'خطا ❌';
    document.getElementById('phaseText').textContent = '❗️ خطا در اجرای تست. دوباره تلاش کنید.';
  } finally {
    btn.disabled = false;
  }
}
</script>
</body>
</html>"""


@router.get("/webapp/speedtest", response_class=HTMLResponse)
async def webapp_speedtest():
    return HTMLResponse(_HTML)
