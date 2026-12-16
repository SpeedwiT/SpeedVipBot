"""Branded Speedtest report image renderer (Pillow).

Matches the Black & Gold Check-Host theme: fixed twin-chevron speed crest,
Outfit + Plus Jakarta Sans + IBM Plex Mono fonts, Green/Yellow/Red status system,
full-color country flags, and automatic bot name & @username branding.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlparse

from PIL import Image, ImageDraw

from app.services.checkhost_render import (
    _clean_brand,
    _draw_brand_text,
    _draw_fixed_emblem,
    _draw_pill,
    _draw_rrect,
    _flag_icon,
    _font,
)


async def resolve_speedtest_url(app) -> str | None:
    """Resolve the best live HTTPS `/webapp/speedtest` URL for both cPanel hosting and Linux."""
    from app.services.settings import K

    candidates: list[str] = []
    if getattr(app.config, "webhook_base_url", None):
        candidates.append(str(app.config.webhook_base_url))
    site_url = str(await app.settings.get(K.SITE_URL) or "").strip()
    if site_url:
        candidates.append(site_url)
    lic_srv = str(getattr(app.config, "license_server", "") or "").strip()
    if lic_srv:
        p = urlparse(lic_srv)
        if p.scheme == "https" and p.netloc:
            candidates.append(f"{p.scheme}://{p.netloc}")

    import time as _time

    has_own_webhook = bool(str(getattr(app.config, "webhook_base_url", "") or "").strip())
    bot_user = ""
    if not has_own_webhook:
        bot_user = str(await app.settings.get(K.BOT_USERNAME) or "").strip().lstrip("@")

    ver = str(int(_time.time() // 60))
    for raw in candidates:
        p = urlparse(raw.strip())
        if p.scheme == "https" and p.netloc:
            host_low = p.netloc.lower()
            # Skip known dead tunnel domains
            if host_low.endswith(".web.id") or host_low.endswith(".trycloudflare.com"):
                continue
            qs = f"v={ver}" + (f"&bot={bot_user}" if bot_user else "")
            return f"https://{p.netloc}/webapp/speedtest?{qs}"
    return None


def verify_tg_init_data(init_data: str, bot_token: str) -> int | None:
    """Verify Telegram WebApp `initData` signature and return `user.id` or None."""
    if not init_data or not bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        return None
    try:
        user_obj = json.loads(pairs.get("user") or "{}")
        uid = int(user_obj.get("id") or 0)
        return uid if uid > 0 else None
    except Exception:
        return None


@dataclass(slots=True)
class SpeedtestReport:
    title: str               # e.g. "Client Network Speedtest" or config title
    client_ip: str           # e.g. "91.107.142.18"
    isp_name: str            # e.g. "Hetzner Online GmbH" or "MCI (Hamrah-e Aval)"
    country_cc: str          # 2-letter ISO code e.g. "DE", "IR"
    country_label: str       # e.g. "DE · Germany"
    download_mbps: float
    upload_mbps: float
    ping_ms: float
    jitter_ms: float
    timestamp_str: str
    brand_name: str
    bot_handle: str
    config_label: str = "User Device · Live"


def _grade(dl: float, ping: float) -> tuple[str, str, str, str]:
    """Return `(grade_label, color_hex, pill_bg, pill_fg)` using Green/Yellow/Red (light theme)."""
    if dl >= 25.0 and ping < 120.0:
        return "EXCELLENT", "#10B981", "#ECFDF5", "#047857"
    if dl >= 8.0 and ping < 250.0:
        return "MODERATE", "#F59E0B", "#FFFBEB", "#B45309"
    return "POOR", "#EF4444", "#FEF2F2", "#B91C1C"


def _draw_arc_gauge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    r: int,
    ratio: float,
    color: str,
    value_str: str,
    unit_str: str,
    f_val,
    f_unit,
) -> None:
    ratio = max(0.0, min(1.0, ratio))
    draw.arc((cx - r, cy - r, cx + r, cy + r), start=135, end=405, fill="#E2E8F0", width=14)
    if ratio > 0:
        end_ang = 135 + int(270 * ratio)
        draw.arc((cx - r, cy - r, cx + r, cy + r), start=135, end=end_ang, fill=color, width=14)
    vb = draw.textbbox((0, 0), value_str, font=f_val)
    draw.text((cx - (vb[2] - vb[0]) // 2, cy - 22), value_str, font=f_val, fill="#0F172A")
    ub = draw.textbbox((0, 0), unit_str, font=f_unit)
    draw.text((cx - (ub[2] - ub[0]) // 2, cy + 16), unit_str, font=f_unit, fill="#64748B")


def render_speedtest_png(report: SpeedtestReport) -> bytes:
    """Render a high-resolution (1440x860) Black & Gold Speedtest report card to PNG bytes."""
    W, H = 1440, 860
    PAD = 36
    HEADER_H = 228
    FOOTER_H = 52

    f_brand = _font("Outfit-Bold.ttf", 20, 700)
    f_sub = _font("PlusJakartaSans.ttf", 12, 600)
    f_title = _font("Outfit-Bold.ttf", 40, 700)
    f_pill = _font("PlusJakartaSans.ttf", 12, 700)
    f_card_lbl = _font("PlusJakartaSans.ttf", 11, 700)
    f_card_val = _font("Outfit-Bold.ttf", 16, 700)
    f_sec = _font("Outfit-Bold.ttf", 16, 700)
    f_gauge_val = _font("Outfit-Bold.ttf", 36, 700)
    f_gauge_unit = _font("IBMPlexMono-Bold.ttf", 14)
    f_stat_big = _font("Outfit-Bold.ttf", 28, 700)
    f_stat_sub = _font("PlusJakartaSans.ttf", 12, 500)
    f_badge = _font("PlusJakartaSans.ttf", 13, 600)

    img = Image.new("RGBA", (W, H), "#F1F5F9")
    draw = ImageDraw.Draw(img)

    # ------------------------------------------------------------ 1. Bright Light Header
    for y in range(HEADER_H):
        t = y / max(HEADER_H - 1, 1)
        r = int(255 + (239 - 255) * t)
        g = int(255 + (246 - 255) * t)
        b = int(255 + (255 - 255) * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b))

    draw.rectangle((0, 0, W, 5), fill="#2563EB")
    draw.line([(0, HEADER_H - 1), (W, HEADER_H - 1)], fill="#BFDBFE", width=2)

    _draw_fixed_emblem(draw, PAD, 20, size=40)
    bt_w = _draw_brand_text(draw, (PAD + 52, 22), report.brand_name, 20, "#1D4ED8", uppercase=True)
    draw.text((PAD + 52 + bt_w + 16, 27), "SPEEDTEST REPORT  ·  CLIENT NETWORK", font=f_sub, fill="#64748B")

    ts_b = draw.textbbox((0, 0), report.timestamp_str, font=f_sub)
    draw.text((W - PAD - (ts_b[2] - ts_b[0]), 27), report.timestamp_str, font=f_sub, fill="#475569")

    draw.text((PAD, 78), report.title[:34], font=f_title, fill="#0F172A")

    grade, g_col, g_bg, g_fg = _grade(report.download_mbps, report.ping_ms)
    px, py = PAD, 148
    px = _draw_pill(draw, px, py, "LIVE SPEEDTEST", f_pill, bg="#EFF6FF", fg="#1D4ED8", border="#93C5FD") + 10
    px = _draw_pill(draw, px, py, f"● {grade}", f_pill, bg=g_bg, fg=g_fg, border=g_col) + 10
    if report.client_ip:
        _draw_pill(draw, px, py, f"IP  {report.client_ip}", f_pill, bg="#FFFFFF", fg="#334155", border="#CBD5E1")

    # Right 2x2 Light info cards
    cw1, cw2, ch = 310, 210, 64
    gx2 = W - PAD - cw2
    gx1 = gx2 - 14 - cw1
    gy1, gy2 = 68, 68 + ch + 12

    cards = [
        (gx1, gy1, cw1, "ISP / OPERATOR", report.isp_name[:28] or "—", "#0F172A"),
        (gx2, gy1, cw2, "QUALITY GRADE", grade, g_col),
        (gx1, gy2, cw1, "EXIT LOCATION", report.country_label[:26] or "—", "#0F172A"),
        (gx2, gy2, cw2, "SOURCE", report.config_label[:20], "#2563EB"),
    ]
    for cx, cy, cw, lbl, val, vcol in cards:
        _draw_rrect(draw, (cx, cy, cx + cw, cy + ch), radius=12, fill="#FFFFFF", outline="#CBD5E1", width=1)
        draw.text((cx + 14, cy + 11), lbl, font=f_card_lbl, fill="#64748B")
        if lbl == "EXIT LOCATION":
            flag_im = _flag_icon(report.country_cc, 22, 16)
            if flag_im is not None:
                img.alpha_composite(flag_im, (cx + 14, cy + 33))
                draw.text((cx + 44, cy + 31), val, font=f_card_val, fill=vcol)
                continue
        draw.text((cx + 14, cy + 31), val, font=f_card_val, fill=vcol)

    # ------------------------------------------------------------ 2. 3 Speed & Latency Bento Cards
    by = HEADER_H + 22
    gap = 20
    card_w = (W - PAD * 2 - gap * 2) // 3
    card_h = 330

    # Card 1: Download
    x1 = PAD
    _draw_rrect(draw, (x1, by, x1 + card_w, by + card_h), radius=16, fill="#FFFFFF", outline="#E2E8F0", width=1)
    draw.text((x1 + 24, by + 20), "DOWNLOAD SPEED", font=f_sec, fill="#0F172A")
    dl_col = "#10B981" if report.download_mbps >= 25 else ("#F59E0B" if report.download_mbps >= 8 else "#EF4444")
    _draw_arc_gauge(
        draw, x1 + card_w // 2, by + 168, 84,
        min(report.download_mbps / 150.0, 1.0), dl_col,
        f"{report.download_mbps:.1f}", "Mbps", f_gauge_val, f_gauge_unit,
    )
    _draw_rrect(draw, (x1 + 24, by + 266, x1 + card_w - 24, by + 306), radius=10, fill="#F8FAFC", outline="#E2E8F0", width=1)
    dl_status = "Fast (4K / Streaming Ready)" if report.download_mbps >= 25 else ("Moderate (HD Ready)" if report.download_mbps >= 8 else "Slow Connection")
    sb = draw.textbbox((0, 0), dl_status, font=f_badge)
    draw.text((x1 + (card_w - (sb[2] - sb[0])) // 2, by + 277), dl_status, font=f_badge, fill=dl_col)

    # Card 2: Upload
    x2 = x1 + card_w + gap
    _draw_rrect(draw, (x2, by, x2 + card_w, by + card_h), radius=16, fill="#FFFFFF", outline="#E2E8F0", width=1)
    draw.text((x2 + 24, by + 20), "UPLOAD SPEED", font=f_sec, fill="#0F172A")
    ul_col = "#10B981" if report.upload_mbps >= 15 else ("#F59E0B" if report.upload_mbps >= 5 else "#EF4444")
    _draw_arc_gauge(
        draw, x2 + card_w // 2, by + 168, 84,
        min(report.upload_mbps / 100.0, 1.0), ul_col,
        f"{report.upload_mbps:.1f}", "Mbps", f_gauge_val, f_gauge_unit,
    )
    _draw_rrect(draw, (x2 + 24, by + 266, x2 + card_w - 24, by + 306), radius=10, fill="#F8FAFC", outline="#E2E8F0", width=1)
    ul_status = "Optimal (Video & Calls)" if report.upload_mbps >= 15 else ("Moderate Upload" if report.upload_mbps >= 5 else "Limited Upload")
    sb = draw.textbbox((0, 0), ul_status, font=f_badge)
    draw.text((x2 + (card_w - (sb[2] - sb[0])) // 2, by + 277), ul_status, font=f_badge, fill=ul_col)

    # Card 3: Ping & Jitter
    x3 = x2 + card_w + gap
    _draw_rrect(draw, (x3, by, x3 + card_w, by + card_h), radius=16, fill="#FFFFFF", outline="#E2E8F0", width=1)
    draw.text((x3 + 24, by + 20), "LATENCY & STABILITY", font=f_sec, fill="#0F172A")

    p_col = "#10B981" if report.ping_ms < 100 else ("#F59E0B" if report.ping_ms < 220 else "#EF4444")
    j_col = "#10B981" if report.jitter_ms < 20 else ("#F59E0B" if report.jitter_ms < 60 else "#EF4444")

    _draw_rrect(draw, (x3 + 24, by + 64, x3 + card_w - 24, by + 148), radius=12, fill="#F8FAFC", outline="#E2E8F0", width=1)
    draw.text((x3 + 40, by + 76), "PING (ROUND-TRIP)", font=f_card_lbl, fill="#64748B")
    draw.text((x3 + 40, by + 98), f"{report.ping_ms:.1f} ms", font=f_stat_big, fill=p_col)

    _draw_rrect(draw, (x3 + 24, by + 162, x3 + card_w - 24, by + 246), radius=12, fill="#F8FAFC", outline="#E2E8F0", width=1)
    draw.text((x3 + 40, by + 174), "JITTER (VARIATION)", font=f_card_lbl, fill="#64748B")
    draw.text((x3 + 40, by + 196), f"{report.jitter_ms:.1f} ms", font=f_stat_big, fill=j_col)

    # 3-color status pill bar at bottom of Card 3
    _draw_rrect(draw, (x3 + 24, by + 266, x3 + card_w - 24, by + 306), radius=10, fill="#ECFDF5" if p_col == "#10B981" else ("#FFFBEB" if p_col == "#F59E0B" else "#FEF2F2"), outline=p_col, width=1)
    st_lbl = "● OPTIMAL LATENCY" if p_col == "#10B981" else ("● MODERATE LATENCY" if p_col == "#F59E0B" else "● HIGH LATENCY")
    sb = draw.textbbox((0, 0), st_lbl, font=f_badge)
    draw.text((x3 + (card_w - (sb[2] - sb[0])) // 2, by + 277), st_lbl, font=f_badge, fill=p_col)

    # ------------------------------------------------------------ 3. Readiness Strip
    ry = by + card_h + 18
    _draw_rrect(draw, (PAD, ry, W - PAD, ry + 186), radius=14, fill="#FFFFFF", outline="#E2E8F0", width=1)
    draw.text((PAD + 24, ry + 18), "EXPERIENCE & READINESS", font=f_sec, fill="#0F172A")

    # Green / Yellow / Red 3-segment visual bar
    bar_x1, bar_x2 = PAD + 24, W - PAD - 24
    bar_y = ry + 52
    seg_w = (bar_x2 - bar_x1 - 16) // 3
    _draw_rrect(draw, (bar_x1, bar_y, bar_x1 + seg_w, bar_y + 10), radius=5, fill="#10B981")
    _draw_rrect(draw, (bar_x1 + seg_w + 8, bar_y, bar_x1 + seg_w * 2 + 8, bar_y + 10), radius=5, fill="#F59E0B")
    _draw_rrect(draw, (bar_x1 + seg_w * 2 + 16, bar_y, bar_x2, bar_y + 10), radius=5, fill="#EF4444")

    # 4 readiness cards
    r_gap = 16
    r_w = (W - PAD * 2 - 48 - r_gap * 3) // 4
    r_y = ry + 80
    items = [
        ("WEB & TELEGRAM", "Instant" if report.ping_ms < 180 else "Moderate", "#10B981" if report.ping_ms < 180 else "#F59E0B"),
        ("4K STREAMING", "Smooth" if report.download_mbps >= 25 else ("HD Only" if report.download_mbps >= 8 else "Buffering"), dl_col),
        ("GAMING / VOIP", "Low Lag" if report.ping_ms < 100 and report.jitter_ms < 25 else ("Playable" if report.ping_ms < 180 else "High Ping"), p_col),
        ("LARGE FILES", f"~{report.download_mbps / 8:.1f} MB/s", dl_col),
    ]
    for idx, (lbl, val, col) in enumerate(items):
        rx = PAD + 24 + idx * (r_w + r_gap)
        _draw_rrect(draw, (rx, r_y, rx + r_w, r_y + 82), radius=10, fill="#F8FAFC", outline="#E2E8F0", width=1)
        draw.ellipse((rx + 14, r_y + 17, rx + 22, r_y + 25), fill=col)
        draw.text((rx + 30, r_y + 14), lbl, font=f_card_lbl, fill="#64748B")
        draw.text((rx + 14, r_y + 40), val, font=_font("Outfit-Bold.ttf", 20, 700), fill="#0F172A")

    # ------------------------------------------------------------ 4. Footer
    fy = H - FOOTER_H + 10
    draw.line([(PAD, fy - 8), (W - PAD, fy - 8)], fill="#CBD5E1", width=1)
    handle = report.bot_handle if report.bot_handle.startswith("@") else f"@{report.bot_handle}"
    _draw_brand_text(draw, (PAD, fy + 4), f"{handle}  ·  {_clean_brand(report.brand_name)}", 12, "#334155")
    r_txt = "Measured directly from user device internet   ·   Green = Optimal  |  Yellow = Moderate  |  Red = Poor"
    rb = draw.textbbox((0, 0), r_txt, font=f_sub)
    draw.text((W - PAD - (rb[2] - rb[0]), fy + 4), r_txt, font=f_sub, fill="#64748B")

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


SPEEDTEST_HTML = """<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>اسپید تست هوشمند</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@600;800&family=Outfit:wght@700;800;900&family=Vazirmatn:wght@400;600;700;800;900&display=swap" rel="stylesheet" />
<style>
  :root {
    --bg:#eef4fc; --card:#ffffff; --card2:#f8fbff;
    --blue:#2563eb; --sky:#0ea5e9; --indigo:#4f46e5;
    --green:#10b981; --amber:#f59e0b; --red:#ef4444;
    --txt:#0f172a; --muted:#64748b; --line:#e2e8f0;
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  body {
    font-family:'Vazirmatn',system-ui,-apple-system,sans-serif;
    background:
      radial-gradient(circle at 12% 14%, rgba(37,99,235,.15), transparent 44%),
      radial-gradient(circle at 88% 18%, rgba(14,165,233,.16), transparent 42%),
      radial-gradient(circle at 75% 88%, rgba(16,185,129,.12), transparent 45%),
      var(--bg);
    color:var(--txt); min-height:100vh; display:flex; align-items:center; justify-content:center;
    padding:14px; overflow-x:hidden; perspective:1200px;
  }
  .orb {
    position:fixed; border-radius:50%; opacity:.38; pointer-events:none; z-index:0;
  }
  .orb.a { width:260px; height:260px; background:radial-gradient(circle,#93c5fd,transparent 70%); top:-70px; left:-60px; }
  .orb.b { width:240px; height:240px; background:radial-gradient(circle,#6ee7b7,transparent 70%); bottom:-60px; right:-50px; }

  .shell {
    position:relative; z-index:1; width:100%; max-width:430px; border-radius:30px; padding:2px;
    background: linear-gradient(145deg, rgba(37,99,235,.40), rgba(255,255,255,.98) 46%, rgba(14,165,233,.38));
    box-shadow:
      0 30px 65px rgba(15,23,42,.13),
      0 10px 24px rgba(37,99,235,.10),
      inset 0 2px 3px rgba(255,255,255,.9);
    transform-style:preserve-3d;
    animation:cardEnter .7s cubic-bezier(.16,1,.3,1);
  }
  @keyframes cardEnter {
    from { opacity:0; transform:translateY(28px) rotateX(10deg) scale(.95); }
    to   { opacity:1; transform:translateY(0) rotateX(0) scale(1); }
  }
  .wrap {
    background: linear-gradient(180deg, #ffffff 0%, #f4f8ff 100%);
    border-radius:28px; padding:20px 18px 18px; position:relative; overflow:hidden;
  }
  .wrap::before {
    content:""; position:absolute; inset:0;
    background-image:radial-gradient(rgba(37,99,235,.06) 1px, transparent 1px);
    background-size:18px 18px; pointer-events:none; opacity:.7;
  }
  .top { position:relative; display:flex; align-items:center; justify-content:space-between; margin-bottom:10px; padding-bottom:12px; border-bottom:1px solid var(--line); }
  .brand-row { display:flex; align-items:center; gap:10px; }
  .crest {
    width:38px; height:38px; border-radius:13px;
    background:linear-gradient(145deg,#3b82f6,#1d4ed8);
    display:grid; place-items:center; color:#fff;
    box-shadow:0 8px 18px rgba(37,99,235,.32), inset 0 1px 2px rgba(255,255,255,.55);
  }
  .brand { font-weight:900; font-size:16px; color:var(--txt); letter-spacing:-.2px; }
  .badge {
    font-size:11px; font-weight:800; padding:6px 12px; border-radius:999px;
    background:#eff6ff; border:1px solid #bfdbfe; color:#1d4ed8;
    display:flex; align-items:center; gap:6px;
    box-shadow:0 4px 10px rgba(37,99,235,.08);
  }
  .dot { width:8px; height:8px; border-radius:50%; background:var(--green); animation:pulseRing 1.6s infinite; }
  @keyframes pulseRing {
    0%   { box-shadow:0 0 0 0 rgba(16,185,129,.55); }
    70%  { box-shadow:0 0 0 7px rgba(16,185,129,0); }
    100% { box-shadow:0 0 0 0 rgba(16,185,129,0); }
  }

  /* 3D Animated SVG Speedometer (GPU-light for 60fps mobile) */
  .gauge-box { position:relative; width:256px; height:204px; margin:2px auto 0; display:grid; place-items:center; }
  .gauge-svg { width:256px; height:220px; overflow:visible; }
  .orbit-ring {
    fill:none; stroke:#bfdbfe; stroke-width:1.6; stroke-dasharray:5 7;
    transform-box:view-box; transform-origin:120px 120px;
    will-change:transform;
    animation:spinOrbit 24s linear infinite;
  }
  @keyframes spinOrbit { from{transform:rotate(0deg)} to{transform:rotate(360deg)} }
  .arc-bg { fill:none; stroke:#e2e8f0; stroke-width:14; stroke-linecap:round; }
  .arc-fg { fill:none; stroke:url(#skyGrad); stroke-width:14; stroke-linecap:round; transition:stroke-dashoffset .12s linear; }
  .needle-wrap {
    transform-box:view-box; transform-origin:120px 120px;
    transform:rotate(-125deg);
    will-change:transform;
    transition:transform .14s ease-out;
  }
  .gauge-center { position:absolute; top:60%; left:50%; transform:translate(-50%,-50%); text-align:center; }
  .speed {
    font-family:'Outfit',sans-serif; font-size:44px; font-weight:900; line-height:1; letter-spacing:-1px;
    background:linear-gradient(135deg,#0f172a 15%,#2563eb 70%,#0ea5e9 100%);
    -webkit-background-clip:text; -webkit-text-fill-color:transparent;
  }
  .unit { font-family:'JetBrains Mono',monospace; font-size:11px; font-weight:800; color:var(--muted); margin-top:3px; letter-spacing:1.6px; }

  /* Live Animated Equalizer */
  .wave { display:flex; align-items:flex-end; justify-content:center; gap:4px; height:18px; margin:0 auto 10px; }
  .wbar { width:4px; height:4px; border-radius:4px; background:#cbd5e1; transition:height .15s ease, background .2s ease; }
  .wave.active .wbar { background:linear-gradient(180deg,#0ea5e9,#2563eb); animation:wavePulse .75s ease-in-out infinite alternate; }
  .wave.active .wbar:nth-child(2n) { animation-delay:.15s; }
  .wave.active .wbar:nth-child(3n) { animation-delay:.3s; }
  .wave.active .wbar:nth-child(4n) { animation-delay:.45s; }
  @keyframes wavePulse { from{height:4px;opacity:.55} to{height:17px;opacity:1} }

  /* Stepper with crisp SVG icons (no emojis) */
  .steps { position:relative; display:grid; grid-template-columns:repeat(4,1fr); gap:7px; margin:2px 0 10px; }
  .step {
    display:flex; align-items:center; justify-content:center; gap:5px;
    font-size:11px; font-weight:800; padding:8px 4px; border-radius:12px;
    background:#ffffff; border:1px solid var(--line); color:var(--muted);
    box-shadow:0 4px 10px rgba(15,23,42,.04);
    transition:all .24s cubic-bezier(.16,1,.3,1);
  }
  .step svg { width:13px; height:13px; flex-shrink:0; stroke:currentColor; fill:none; stroke-width:2.2; stroke-linecap:round; stroke-linejoin:round; }
  .step.active { border-color:#60a5fa; color:#1d4ed8; background:#eff6ff; box-shadow:0 8px 18px rgba(37,99,235,.16); transform:translateY(-3px); }
  .step.done { border-color:#6ee7b7; color:#047857; background:#ecfdf5; }
  .phase { position:relative; text-align:center; font-size:13px; font-weight:700; color:#1e40af; min-height:20px; margin-bottom:12px; }

  /* 3D Raised Metric Tiles */
  .grid { position:relative; display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:14px; }
  .box {
    background:linear-gradient(180deg,#ffffff 0%,#f8fbff 100%);
    border:1px solid var(--line); border-top:1.5px solid #ffffff;
    border-radius:16px; padding:12px 10px; text-align:center;
    box-shadow:0 8px 18px rgba(15,23,42,.06), 0 2px 4px rgba(15,23,42,.03);
    transition:transform .22s ease, border-color .22s ease, box-shadow .22s ease;
  }
  .box.lit { border-color:#93c5fd; transform:translateY(-3px); box-shadow:0 12px 24px rgba(37,99,235,.14); }
  .lbl { display:flex; align-items:center; justify-content:center; gap:5px; font-size:11px; color:var(--muted); margin-bottom:5px; font-weight:700; }
  .lbl svg { width:12px; height:12px; stroke:currentColor; fill:none; stroke-width:2.2; stroke-linecap:round; stroke-linejoin:round; }
  .val { font-family:'JetBrains Mono',monospace; font-size:18px; font-weight:800; color:var(--txt); }

  .btn {
    position:relative; overflow:hidden; width:100%; padding:15px; border:0; border-radius:16px; cursor:pointer;
    display:flex; align-items:center; justify-content:center; gap:8px;
    background:linear-gradient(135deg,#2563eb 0%,#0ea5e9 100%);
    color:#fff; font-family:'Vazirmatn',sans-serif; font-weight:900; font-size:15px;
    box-shadow:0 14px 28px rgba(37,99,235,.30), inset 0 1.5px 1px rgba(255,255,255,.45);
    transition:transform .16s ease, box-shadow .16s ease, opacity .2s ease;
  }
  .btn svg { width:18px; height:18px; stroke:currentColor; fill:none; stroke-width:2.4; stroke-linecap:round; stroke-linejoin:round; }
  .btn::after {
    content:""; position:absolute; top:0; left:-75%; width:50%; height:100%;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.38),transparent);
    transform:skewX(-20deg); animation:shine 2.6s infinite;
  }
  @keyframes shine { 0%{left:-75%} 45%,100%{left:130%} }
  .btn:active { transform:translateY(2px) scale(.99); box-shadow:0 6px 14px rgba(37,99,235,.22); }
  .btn:disabled { opacity:.65; cursor:wait; }
  .note { position:relative; text-align:center; font-size:11px; color:var(--muted); margin-top:10px; font-weight:600; }
</style>
</head>
<body>
<div class="orb a"></div>
<div class="orb b"></div>
<div class="shell">
  <div class="wrap">
    <div class="top">
      <div class="brand-row">
        <div class="crest">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
        </div>
        <div class="brand">اسپید تست هوشمند</div>
      </div>
      <div class="badge"><span class="dot" id="dot"></span><span id="statusBadge">آماده</span></div>
    </div>

    <div class="gauge-box">
      <svg class="gauge-svg" viewBox="0 0 240 210">
        <defs>
          <linearGradient id="skyGrad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#10b981" />
            <stop offset="50%" stop-color="#0ea5e9" />
            <stop offset="100%" stop-color="#2563eb" />
          </linearGradient>
        </defs>
        <circle class="orbit-ring" cx="120" cy="120" r="106" />
        <path class="arc-bg" d="M 45 173 A 92 92 0 1 1 195 173" />
        <path class="arc-fg" id="arcFg" d="M 45 173 A 92 92 0 1 1 195 173" stroke-dasharray="405" stroke-dashoffset="405" />
        <g class="needle-wrap" id="needle">
          <line x1="120" y1="120" x2="120" y2="44" stroke="#2563eb" stroke-width="3.4" stroke-linecap="round" />
          <circle cx="120" cy="120" r="7.5" fill="#2563eb" stroke="#ffffff" stroke-width="2.5" />
        </g>
      </svg>
      <div class="gauge-center">
        <div class="speed" id="mainSpeed">0.0</div>
        <div class="unit">MBPS</div>
      </div>
    </div>

    <div class="wave" id="wave">
      <div class="wbar"></div><div class="wbar"></div><div class="wbar"></div><div class="wbar"></div>
      <div class="wbar"></div><div class="wbar"></div><div class="wbar"></div><div class="wbar"></div>
      <div class="wbar"></div><div class="wbar"></div><div class="wbar"></div><div class="wbar"></div>
    </div>

    <div class="steps">
      <div class="step" id="st-ping">
        <svg viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        <span>پینگ</span>
      </div>
      <div class="step" id="st-dl">
        <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
        <span>دانلود</span>
      </div>
      <div class="step" id="st-ul">
        <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
        <span>آپلود</span>
      </div>
      <div class="step" id="st-send">
        <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>
        <span>گزارش</span>
      </div>
    </div>

    <div class="phase" id="phaseText">برای تست سرعت واقعی با نت خودتان دکمه زیر را بزنید</div>

    <div class="grid">
      <div class="box" id="boxDl">
        <div class="lbl"><svg viewBox="0 0 24 24"><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>دانلود (Download)</div>
        <div class="val" id="dlVal">—</div>
      </div>
      <div class="box" id="boxUl">
        <div class="lbl"><svg viewBox="0 0 24 24"><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>آپلود (Upload)</div>
        <div class="val" id="ulVal">—</div>
      </div>
      <div class="box" id="boxPing">
        <div class="lbl"><svg viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>پینگ (Ping)</div>
        <div class="val" id="pingVal">—</div>
      </div>
      <div class="box" id="boxJit">
        <div class="lbl"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>جیتر (Jitter)</div>
        <div class="val" id="jitVal">—</div>
      </div>
    </div>

    <button class="btn" id="startBtn" onclick="runTest()">
      <svg viewBox="0 0 24 24"><polygon points="5 3 19 12 5 21 5 3"/></svg>
      <span>شروع اسپید تست</span>
    </button>
    <div class="note">تصویر گزارش پس از پایان تست به‌صورت خودکار در چت ارسال می‌شود.</div>
  </div>
</div>

<script>
const tg = window.Telegram && window.Telegram.WebApp;
if (tg) { tg.ready(); tg.expand(); }

const ARC_LEN = 405;
let _lastGaugeAt = 0;
function setGauge(mbps, force) {
  const now = performance.now();
  if (!force && now - _lastGaugeAt < 70) return;
  _lastGaugeAt = now;
  document.getElementById('mainSpeed').textContent = mbps.toFixed(1);
  const ratio = Math.max(0, Math.min(1, mbps / 150));
  document.getElementById('arcFg').style.strokeDashoffset = (ARC_LEN * (1 - ratio)).toFixed(1);
  const deg = -125 + ratio * 250;
  document.getElementById('needle').style.transform = 'rotate(' + deg.toFixed(1) + 'deg)';
}
function setStep(id, cls) {
  const el = document.getElementById(id);
  el.classList.remove('active', 'done');
  if (cls) el.classList.add(cls);
}

async function measurePing() {
  const times = [];
  for (let i = 0; i < 4; i++) {
    const t0 = performance.now();
    await fetch('/api/speedtest/ping?t=' + Date.now() + '_' + i, { cache: 'no-store' });
    const dt = performance.now() - t0;
    if (i > 0) times.push(dt);
  }
  const avg = times.reduce((a, b) => a + b, 0) / Math.max(times.length, 1);
  let jit = 0;
  for (let i = 1; i < times.length; i++) jit += Math.abs(times[i] - times[i - 1]);
  jit = times.length > 1 ? jit / (times.length - 1) : 0;
  return { ping: avg, jitter: jit };
}

async function measureDownload() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 2200);
  const t0 = performance.now();
  let received = 0;
  try {
    const resp = await fetch('/api/speedtest/down?bytes=4194304&t=' + Date.now(), { cache: 'no-store', signal: ctrl.signal });
    const reader = resp.body.getReader();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.length;
      const sec = Math.max((performance.now() - t0) / 1000, 0.04);
      const mbps = (received * 8) / (sec * 1e6);
      setGauge(mbps);
      document.getElementById('dlVal').textContent = mbps.toFixed(1) + ' Mbps';
    }
  } catch (e) {
    if (e.name !== 'AbortError' && received === 0) throw e;
  } finally {
    clearTimeout(timer);
  }
  const sec = Math.max((performance.now() - t0) / 1000, 0.04);
  return (received * 8) / (sec * 1e6);
}

function measureUpload() {
  return new Promise((resolve, reject) => {
    const buf = new Uint8Array(1024 * 1024);
    const xhr = new XMLHttpRequest();
    const t0 = performance.now();
    let loadedBytes = 0;
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      const sec = Math.max((performance.now() - t0) / 1000, 0.04);
      const bytes = loadedBytes > 0 ? loadedBytes : buf.byteLength;
      resolve((bytes * 8) / (sec * 1e6));
    };
    const timer = setTimeout(() => {
      xhr.abort();
      finish();
    }, 2000);
    xhr.upload.onprogress = (ev) => {
      if (ev.loaded > 0) {
        loadedBytes = ev.loaded;
        const sec = Math.max((performance.now() - t0) / 1000, 0.04);
        const mbps = (loadedBytes * 8) / (sec * 1e6);
        setGauge(mbps);
        document.getElementById('ulVal').textContent = mbps.toFixed(1) + ' Mbps';
      }
    };
    xhr.onload = () => { clearTimeout(timer); loadedBytes = buf.byteLength; finish(); };
    xhr.onerror = () => { clearTimeout(timer); if (loadedBytes > 0) finish(); else reject(new Error('ul_err')); };
    xhr.open('POST', '/api/speedtest/up?t=' + Date.now(), true);
    xhr.send(buf);
  });
}

async function runTest() {
  const btn = document.getElementById('startBtn');
  const wave = document.getElementById('wave');
  btn.disabled = true;
  wave.classList.add('active');
  document.getElementById('statusBadge').textContent = 'در حال تست...';
  ['st-ping','st-dl','st-ul','st-send'].forEach(s => setStep(s, ''));
  try {
    setStep('st-ping', 'active');
    document.getElementById('boxPing').classList.add('lit');
    document.getElementById('boxJit').classList.add('lit');
    document.getElementById('phaseText').textContent = 'در حال اندازه‌گیری پینگ و جیتر...';
    const { ping, jitter } = await measurePing();
    document.getElementById('pingVal').textContent = ping.toFixed(1) + ' ms';
    document.getElementById('jitVal').textContent = jitter.toFixed(1) + ' ms';
    setStep('st-ping', 'done');

    setStep('st-dl', 'active');
    document.getElementById('boxDl').classList.add('lit');
    document.getElementById('phaseText').textContent = 'در حال تست سرعت دانلود...';
    const dl = await measureDownload();
    document.getElementById('dlVal').textContent = dl.toFixed(1) + ' Mbps';
    setStep('st-dl', 'done');

    setStep('st-ul', 'active');
    document.getElementById('boxUl').classList.add('lit');
    document.getElementById('phaseText').textContent = 'در حال تست سرعت آپلود...';
    const ul = await measureUpload();
    document.getElementById('ulVal').textContent = ul.toFixed(1) + ' Mbps';
    setGauge(dl);
    setStep('st-ul', 'done');

    setStep('st-send', 'active');
    document.getElementById('phaseText').textContent = 'در حال ساخت و ارسال گزارش تصویری...';
    const botParam = new URLSearchParams(location.search).get('bot') || '';
    if (botParam && tg && tg.openTelegramLink) {
      const stArg = 'st_' + Math.round(dl * 10) + '_' + Math.round(ul * 10) + '_' + Math.round(ping * 10) + '_' + Math.round(jitter * 10);
      setStep('st-send', 'done');
      document.getElementById('statusBadge').textContent = 'تکمیل شد';
      document.getElementById('phaseText').textContent = 'تصویر گزارش در حال ارسال در چت است';
      tg.openTelegramLink('https://t.me/' + encodeURIComponent(botParam) + '?start=' + stArg);
      setTimeout(() => tg.close(), 600);
      return;
    }
    const initData = (tg && tg.initData) ? tg.initData : '';
    const r = await fetch('/api/speedtest/report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ init_data: initData, download_mbps: dl, upload_mbps: ul, ping_ms: ping, jitter_ms: jitter })
    });
    if (!r.ok) {
      let errMsg = 'HTTP ' + r.status;
      try { const j = await r.json(); if (j && j.error) errMsg += ' (' + j.error + ')'; } catch (_) {}
      throw new Error(errMsg);
    }
    setStep('st-send', 'done');
    document.getElementById('statusBadge').textContent = 'تکمیل شد';
    document.getElementById('phaseText').textContent = 'تصویر گزارش با موفقیت در چت ارسال شد';
    if (tg) setTimeout(() => tg.close(), 1100);
  } catch (e) {
    document.getElementById('statusBadge').textContent = 'خطا';
    document.getElementById('phaseText').textContent = 'خطا در اجرای تست: ' + (e && e.message ? e.message : 'لطفاً دوباره تلاش کنید.');
  } finally {
    wave.classList.remove('active');
    btn.disabled = false;
  }
}
</script>
</body>
</html>"""
