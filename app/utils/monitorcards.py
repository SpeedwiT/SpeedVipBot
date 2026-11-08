"""The production monitoring card: a modern glass / gradient dashboard (one complete image).

    png = render("پنل اصلی", "مرزبان · ۶ سرور", reports, intl)

Every config/server is placed automatically by its country (code + Persian name) and its inbound
name, with live Iran ping, uptime and status. `render_aurora` is the implementation; `render`
is the public entry point. Original design — Rajdhani (OFL) for numbers, Vazirmatn for Persian.
"""

from __future__ import annotations

import io
import math
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFilter

from app.utils.monitorcard import _auto, _fa, _lat, _ms, raj, vaz

W = 1080
PAD = 48

# palette (vibrant glass on gradient)
GREEN = (62, 240, 170)
AMBER = (255, 206, 92)
RED = (255, 110, 128)
MUTE = (190, 200, 225)
DIM = (150, 160, 195)
FG = (245, 248, 255)


def _lat_color(ms):
    if ms is None:
        return RED
    return GREEN if ms < 100 else (AMBER if ms < 180 else RED)


def _intl_color(status):
    return {"good": GREEN, "degraded": AMBER, "poor": RED}.get(status, DIM)


def _status_fa(status):
    return {"good": "عالی", "degraded": "متوسط", "poor": "ضعیف"}.get(status, "نامشخص")


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _vgrad(size, top, bot):
    w, h = size
    grad = Image.new("RGB", (1, h))
    gp = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        gp[0, y] = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
    return grad.resize((w, h))


def _blob(img, cx, cy, r, color, alpha=90):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=color + (alpha,))
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(120)))


def _glass(img, box, radius=22, fill=(255, 255, 255, 20), outline=(255, 255, 255, 55)):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=2)
    img.alpha_composite(layer)


def _truncate(s, font, max_w):
    s = str(s or "")
    if font.getlength(s) <= max_w:
        return s
    while s and font.getlength(s + "…") > max_w:
        s = s[:-1]
    return (s + "…") if s else ""


def _server_name(rep):
    """What to headline the card with: Persian country name, else host."""
    return rep.country or rep.host


def render_aurora(title: str, subtitle: str, reports: list, intl=None, *, brand: str = "SPEEDVIPBOT") -> bytes:
    reports = reports or []
    rows = max(1, math.ceil(len(reports) / 2))
    hero_h = 250
    ch, cgap = 150, 18
    H = 200 + (hero_h + 40) + rows * (ch + cgap) + 70

    base = _vgrad((W, H), (26, 20, 54), (10, 12, 30)).convert("RGBA")
    _blob(base, 180, 160, 320, (120, 70, 230), 120)
    _blob(base, 960, 440, 360, (40, 120, 220), 110)
    _blob(base, 560, H - 150, 420, (30, 180, 160), 80)
    d = ImageDraw.Draw(base)
    x0, x1 = PAD, W - PAD

    # header
    _lat(d, (x0, 42), f"{brand} · LIVE MONITOR · IRAN", 26, (200, 205, 235), True, "la")
    _lat(d, (x1, 46), datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC"), 22, DIM, False, "ra")
    _auto(d, (x0, 74), title or (reports[0].country if reports else "—"), 52, FG, True, "la")
    if subtitle:
        _auto(d, (x0, 140), subtitle, 26, MUTE, False, "la")

    up = sum(1 for r in reports if r.up)
    best = min((r.iran_avg for r in reports if r.iran_avg is not None), default=None)
    ci = _intl_color(intl.status if intl else "unknown")
    ratio = intl.ratio if intl else 0.0

    # ---- hero glass: intl ring + online + best ping ----
    hy = 200
    _glass(base, (x0, hy, x1, hy + hero_h), radius=28, fill=(255, 255, 255, 20))
    cx, cy, r = x0 + 160, hy + 125, 96
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 255, 255, 45), width=22)
    if ratio > 0:
        d.arc((cx - r, cy - r, cx + r, cy + r), -90, -90 + 360 * ratio, fill=ci, width=22)
    _lat(d, (cx, cy - 18), f"{int(ratio*100)}%", 54, FG, True, "mm")
    _fa(d, (cx, cy + 30), "بین‌الملل", 22, MUTE, False, "mm")
    _fa(d, (x1 - 40, hy + 36), "اینترنت بین‌الملل ایران", 30, FG, True, "ra")
    _fa(d, (x1 - 40, hy + 80), f"{_status_fa(intl.status if intl else 'unknown')} · میانگین {_ms(intl.avg_ms if intl else None)}",
        24, ci, True, "ra")
    _lat(d, (cx + r + 70, hy + 140), f"{up}/{len(reports)}", 58, GREEN if reports and up == len(reports) else AMBER, True, "la")
    _fa(d, (cx + r + 74, hy + 206), "سرور آنلاین", 22, MUTE, False, "la")
    _lat(d, (x1 - 60, hy + 140), _ms(best), 58, _lat_color(best), True, "ra")
    _fa(d, (x1 - 60, hy + 206), "بهترین پینگ ایران", 22, MUTE, False, "ra")

    # ---- server cards (2 cols) ----
    gy = hy + hero_h + 40
    cols = 2
    gw = (x1 - x0 - 20) / cols
    for i, rep in enumerate(reports):
        rr, cc = divmod(i, cols)
        tx = x0 + cc * (gw + 20)
        ty = gy + rr * (ch + cgap)
        _glass(base, (tx, ty, tx + gw, ty + ch), radius=22, fill=(255, 255, 255, 16))
        dot = GREEN if rep.up else RED
        # status dot + country-code pill (left)
        d.ellipse((tx + 24, ty + 26, tx + 42, ty + 44), fill=dot)
        if rep.cc:
            pill = rep.cc.upper()
            pw = raj(22, True).getlength(pill) + 26
            _glass(base, (tx + 56, ty + 24, tx + 56 + pw, ty + 50), radius=9,
                   fill=(13, 16, 38, 210), outline=(255, 255, 255, 70))
            _lat(d, (tx + 56 + pw / 2, ty + 37), pill, 22, (255, 255, 255), True, "mm")
        # country name (top-right) + inbound name (below, muted)
        _auto(d, (tx + gw - 24, ty + 22), _server_name(rep), 28, FG if rep.up else MUTE, True, "ra")
        sub = rep.inbound or rep.host
        if rep.count:
            sub = f"{sub} · {rep.count} کانفیگ" if sub else f"{rep.count} کانفیگ"
        _auto(d, (tx + gw - 24, ty + 60), _truncate(sub, vaz(19, False), gw - 48), 19, DIM, False, "ra")
        # big ping + uptime
        ping = rep.iran_avg
        _lat(d, (tx + 24, ty + 82), _ms(ping), 44, _lat_color(ping) if rep.up else RED, True, "la")
        up_s = f"uptime {rep.uptime:.0f}%" if rep.uptime is not None else ("online" if rep.up else "offline")
        _lat(d, (tx + 26, ty + 126), up_s, 18, MUTE, False, "lm")
        # uptime bar (bottom-right)
        upf = (rep.uptime or (100 if rep.up else 0)) / 100
        bx0, bx1 = tx + gw - 210, tx + gw - 24
        d.rounded_rectangle((bx0, ty + 118, bx1, ty + 130), radius=6, fill=(255, 255, 255, 40))
        if upf > 0:
            d.rounded_rectangle((bx0, ty + 118, bx0 + (bx1 - bx0) * max(0.05, min(1, upf)), ty + 130),
                                radius=6, fill=dot)

    out = base.convert("RGB")
    d2 = ImageDraw.Draw(out)
    _lat(d2, (x0, H - 44), brand, 22, DIM, True, "la")
    _lat(d2, (x1, H - 44), "check-host.net · from Iran only", 20, DIM, False, "ra")
    return _png(out)


# Public entry point (what handlers call).
def render(title: str, subtitle: str, reports: list, intl=None) -> bytes:
    return render_aurora(title, subtitle, reports, intl)
