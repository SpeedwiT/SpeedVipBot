"""A professional dark monitoring card (PNG) for a host: status, latency per probe, Iran ping, uptime.

    png = render_monitor_card(report, title="سرور آلمان", subtitle="پنل اصلی")

Original design (not a copy of any infographic). Reuses the Vazirmatn fonts + Persian shaping from
`app.utils.qrcard`. All drawing is offloaded to a thread by the caller.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone

from PIL import Image, ImageDraw

from app.utils.qrcard import _font, _printable, _rtl

W = 1080
BG = (11, 11, 12)
CARD = (20, 20, 22)
LINE = (38, 38, 42)
FG = (245, 245, 245)
MUTE = (141, 141, 150)
GREEN = (74, 222, 128)
RED = (248, 113, 113)
AMBER = (251, 191, 36)
IRAN = (96, 165, 250)


def _is_rtl(s: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in s)


def _text(draw: ImageDraw.ImageDraw, xy, s: str, font, fill, anchor="la") -> None:
    s = _printable(s)
    draw.text(xy, _rtl(s) if _is_rtl(s) else s, font=font, fill=fill, anchor=anchor)


def _ms(v) -> str:
    return f"{v:.0f}ms" if v is not None else "—"


def render_monitor_card(report, *, title: str = "", subtitle: str = "", brand: str = "SpeedVipBot") -> bytes:
    probes = report.probes or []
    rows = len(probes)
    head_h = 470
    row_h = 60
    foot_h = 92
    H = head_h + max(1, rows) * row_h + foot_h

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    pad = 56
    inner = W - pad * 2

    # ---- header card ----
    d.rounded_rectangle((pad, 40, W - pad, head_h - 24), radius=28, fill=CARD, outline=LINE, width=2)
    up = report.up
    status_col = GREEN if up else RED
    # top line: label + timestamp
    _text(d, (pad + 34, 70), "مانیتورینگ سرور", _font(26), MUTE, anchor="la")
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _text(d, (W - pad - 34, 72), when, _font(22, False), MUTE, anchor="ra")
    # title (name) + subtitle
    _text(d, (W - pad - 34, 108), title or report.host, _font(52), FG, anchor="ra")
    if subtitle:
        _text(d, (W - pad - 34, 176), subtitle, _font(26, False), MUTE, anchor="ra")
    # host / ip (LTR)
    _text(d, (W - pad - 34, 212), f"{report.host}:{report.port}", _font(26, False), MUTE, anchor="ra")
    if report.ip:
        _text(d, (W - pad - 34, 248), report.ip, _font(24, False), MUTE, anchor="ra")
    # status pill (left)
    pill_w = 150
    d.rounded_rectangle((pad + 34, 150, pad + 34 + pill_w, 150 + 56), radius=16, fill=status_col)
    _text(d, (pad + 34 + pill_w / 2, 150 + 28), "UP" if up else "DOWN", _font(30), BG, anchor="mm")

    # ---- metric tiles ----
    tiles = [
        ("پینگ ایران", _ms(report.iran_avg), IRAN),
        ("بهترین", _ms(report.best.latency_ms) if report.best else "—", GREEN),
        ("بدترین", _ms(report.worst.latency_ms) if report.worst else "—", AMBER),
        ("آپ‌تایم", f"{report.uptime:.0f}%" if report.uptime is not None else "—", FG),
        ("دسترسی", f"{report.reached}/{report.total}", FG),
    ]
    tw = (inner - 4 * 16) / 5
    ty = 296
    for i, (label, value, col) in enumerate(tiles):
        tx = pad + i * (tw + 16)
        d.rounded_rectangle((tx, ty, tx + tw, ty + 120), radius=18, fill=(26, 26, 30), outline=LINE, width=1)
        _text(d, (tx + tw / 2, ty + 34), value, _font(34), col, anchor="mm")
        _text(d, (tx + tw / 2, ty + 86), label, _font(22, False), MUTE, anchor="mm")

    # ---- probe rows ----
    y = head_h + 6
    _text(d, (W - pad, head_h - 36), "اتصال از نقاط مختلف (ایران اول)", _font(22, False), MUTE, anchor="ra")
    cap = 300.0
    for p in probes:
        d.rounded_rectangle((pad, y, W - pad, y + row_h - 10), radius=14,
                            fill=(23, 23, 26) if not p.is_iran else (18, 26, 40), outline=LINE, width=1)
        cy = y + (row_h - 10) / 2
        dot = GREEN if p.ok else RED
        d.ellipse((pad + 22, cy - 7, pad + 36, cy + 7), fill=dot)
        name = (p.city or p.country or p.node).strip() or p.node
        tag = f"{p.cc.upper()} · {name}" if p.cc else name
        _text(d, (W - pad - 24, cy), tag, _font(26, p.is_iran), FG if p.ok else MUTE, anchor="rm")
        # latency bar + value (left side, LTR area)
        bar_x0, bar_x1 = pad + 54, pad + 54 + 340
        d.rounded_rectangle((bar_x0, cy - 7, bar_x1, cy + 7), radius=7, fill=(40, 40, 46))
        if p.ok and p.latency_ms is not None:
            frac = max(0.06, 1 - min(p.latency_ms, cap) / cap)  # lower latency = longer bar
            col = GREEN if p.latency_ms < 100 else (AMBER if p.latency_ms < 180 else RED)
            d.rounded_rectangle((bar_x0, cy - 7, bar_x0 + (bar_x1 - bar_x0) * frac, cy + 7), radius=7, fill=col)
        val = _ms(p.latency_ms) if p.ok else _printable(p.error or "قطع")
        _text(d, (bar_x1 + 18, cy), val, _font(24, False), FG if p.ok else RED, anchor="lm")
        y += row_h

    # ---- footer ----
    _text(d, (pad, H - foot_h + 30), brand, _font(26), MUTE, anchor="la")
    _text(d, (W - pad, H - foot_h + 30), "check-host.net · live", _font(22, False), MUTE, anchor="ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
