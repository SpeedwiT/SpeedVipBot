"""Several professional monitoring-card styles to choose from. Each takes the same data:

    png = render(style, title, subtitle, reports, intl)

`style` ∈ STYLES. Original designs — Rajdhani (OFL) for techy numbers, Vazirmatn for Persian.
"""

from __future__ import annotations

import io
import math
from datetime import datetime, timezone

from PIL import Image, ImageDraw

from app.utils.monitorcard import _auto, _fa, _lat, _ms, raj, vaz

STYLES = ("pro", "intel", "cyber", "mono")

W = 1080
PAD = 48


def _ms_num(v) -> str:
    return f"{v:.0f}" if v is not None else "—"


def _bar(d, x0, y, x1, h, frac, col, track=(44, 44, 52)):
    r = h // 2
    d.rounded_rectangle((x0, y, x1, y + h), radius=r, fill=track)
    if frac > 0:
        w = max(h, (x1 - x0) * max(0.0, min(1.0, frac)))
        d.rounded_rectangle((x0, y, x0 + w, y + h), radius=r, fill=col)


def _barcode(d, x, y, h, col, seed=7):
    """Decorative barcode strip (not a real code)."""
    widths = [2, 5, 2, 3, 6, 2, 4, 2, 3, 5, 2, 2, 6, 3, 2, 4, 2, 5, 3, 2]
    cx = x
    for i, wdt in enumerate(widths):
        if i % 2 == 0:
            d.rectangle((cx, y, cx + wdt, y + h), fill=col)
        cx += wdt + 2


def _ring(d, cx, cy, r, frac, col, track, width=16):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=track, width=width)
    if frac > 0:
        bbox = (cx - r, cy - r, cx + r, cy + r)
        d.arc(bbox, -90, -90 + 360 * max(0.0, min(1.0, frac)), fill=col, width=width)


def _lat_color(ms, pal):
    if ms is None:
        return pal["red"]
    return pal["green"] if ms < 100 else (pal["amber"] if ms < 180 else pal["red"])


def _intl_pal(status, pal):
    return {"good": (pal["green"], "عالی"), "degraded": (pal["amber"], "متوسط"),
            "poor": (pal["red"], "ضعیف")}.get(status, (pal["dim"], "نامشخص"))


# ============================================================ style: INTEL (techy mono)

def _intel(title, subtitle, reports, intl):
    pal = dict(bg=(9, 9, 11), card=(19, 19, 23), card2=(26, 26, 31), line=(40, 40, 48),
               fg=(245, 245, 247), mute=(140, 140, 150), dim=(92, 92, 102),
               green=(74, 222, 128), amber=(250, 204, 21), red=(248, 113, 113), acc=(216, 255, 60))
    up = sum(1 for r in reports if r.up)
    head_h = 300
    row_h = 76
    H = head_h + 70 + max(1, len(reports)) * row_h + 90
    img = Image.new("RGB", (W, H), pal["bg"])
    d = ImageDraw.Draw(img)
    x0, x1 = PAD, W - PAD

    _lat(d, (x0, 40), "SERVER MONITOR · IRAN", 26, pal["dim"], False, "la")
    _barcode(d, x1 - 150, 40, 26, pal["mute"])
    _lat(d, (x1, 78), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), 22, pal["dim"], False, "ra")
    # big headline
    acc = pal["green"] if reports and up == len(reports) else (pal["amber"] if up else pal["red"])
    d.text((x0 - 4, 74), f"{up}/{len(reports)}", font=raj(118), fill=acc)
    _lat(d, (x0 + 6, 196), "ONLINE", 30, pal["mute"], True, "la")
    _auto(d, (x1, 110), title, 44, pal["fg"], True, "ra")
    if subtitle:
        _auto(d, (x1, 168), subtitle, 26, pal["mute"], False, "ra")
    d.line((x0, head_h - 20, x1, head_h - 20), fill=pal["line"], width=2)

    # 01 international
    y = head_h
    col, label = _intl_pal(intl.status, pal)
    _lat(d, (x0, y), "01", 30, pal["acc"], True, "la")
    _fa(d, (x1, y + 2), "اتصال بین‌الملل ایران", 28, pal["fg"], True, "ra")
    _bar(d, x0 + 66, y + 14, x0 + 66 + 360, 14, intl.ratio, col, pal["card2"])
    _lat(d, (x0 + 66 + 378, y + 12), f"{int(intl.ratio*100)}%", 24, pal["fg"], True, "la")
    _lat(d, (x0 + 66 + 470, y + 12), _ms(intl.avg_ms), 24, pal["mute"], False, "la")
    _fa(d, (x1, y + 42), label, 22, col, True, "ra")
    y += 70

    # 02 servers
    _lat(d, (x0, y - 6), "02", 26, pal["acc"], True, "la")
    _fa(d, (x1, y - 4), f"سرورها ({len(reports)})", 24, pal["mute"], False, "ra")
    y += 30
    for i, rep in enumerate(reports, 1):
        d.rounded_rectangle((x0, y, x1, y + row_h - 12), radius=10, fill=pal["card"], outline=pal["line"], width=1)
        cy = y + (row_h - 12) / 2
        _lat(d, (x0 + 20, cy), f"{i:02d}", 26, pal["dim"], True, "lm")
        dot = pal["green"] if rep.up else pal["red"]
        d.rectangle((x0 + 64, cy - 10, x0 + 70, cy + 10), fill=dot)
        _auto(d, (x1 - 20, y + 14), rep.label or rep.host, 26, pal["fg"] if rep.up else pal["mute"], True, "ra")
        _lat(d, (x1 - 20, y + 46), f"{rep.host}", 20, pal["dim"], False, "ra")
        ping = rep.iran_avg
        _lat(d, (x0 + 92, cy - 12), _ms_num(ping), 40, _lat_color(ping, pal) if rep.up else pal["red"], True, "lm")
        _lat(d, (x0 + 92 + (len(_ms_num(ping)) * 22), cy - 2), "ms" if ping is not None else "", 20, pal["dim"], False, "lm")
        up_s = f"{rep.uptime:.0f}%" if rep.uptime is not None else "—"
        _lat(d, (x0 + 230, cy - 12), up_s, 26, pal["mute"], True, "lm")
        _lat(d, (x0 + 230, cy + 14), "uptime", 17, pal["dim"], False, "lm")
        _bar(d, x0 + 350, cy - 7, x0 + 350 + 230, 14, 0 if ping is None else max(.06, 1 - min(ping, 300) / 300),
             _lat_color(ping, pal) if rep.up else pal["red"], pal["card2"])
        y += row_h
    _lat(d, (x0, H - 56), "SPEEDVIPBOT", 24, pal["dim"], True, "la")
    _barcode(d, x1 - 150, H - 62, 24, pal["dim"])
    return _png(img)


# ============================================================ style: CYBER (grid + ring gauge)

def _cyber(title, subtitle, reports, intl):
    pal = dict(bg=(7, 10, 14), card=(14, 20, 28), line=(30, 42, 54), fg=(233, 244, 255),
               mute=(126, 148, 168), dim=(80, 100, 118), green=(45, 226, 183), amber=(255, 196, 61),
               red=(255, 95, 109), acc=(34, 211, 238))
    img = Image.new("RGB", (W, 1), pal["bg"])
    head_h = 330
    row_h = 92
    H = head_h + max(1, len(reports)) * row_h + 90
    img = Image.new("RGB", (W, H), pal["bg"])
    d = ImageDraw.Draw(img)
    for gx in range(0, W, 48):
        d.line((gx, 0, gx, H), fill=(12, 17, 23), width=1)
    for gy in range(0, H, 48):
        d.line((0, gy, W, gy), fill=(12, 17, 23), width=1)
    x0, x1 = PAD, W - PAD

    _lat(d, (x0, 40), "// LIVE MONITOR · IRAN", 24, pal["acc"], True, "la")
    _lat(d, (x1, 42), datetime.now(timezone.utc).strftime("%H:%M UTC"), 22, pal["dim"], False, "ra")
    _auto(d, (x0, 74), title, 52, pal["fg"], True, "la")
    if subtitle:
        _auto(d, (x0, 142), subtitle, 26, pal["mute"], False, "la")

    # ring gauge (intl) on the right
    col, label = _intl_pal(intl.status, pal)
    cx, cy, r = x1 - 92, 180, 76
    _ring(d, cx, cy, r, intl.ratio, col, pal["line"], width=18)
    _lat(d, (cx, cy - 14), f"{int(intl.ratio*100)}%", 42, pal["fg"], True, "mm")
    _lat(d, (cx, cy + 24), _ms(intl.avg_ms), 20, pal["mute"], False, "mm")
    _fa(d, (cx, cy + r + 24), "اینترنت بین‌الملل", 22, pal["mute"], False, "mm")
    _fa(d, (cx, cy + r + 52), label, 22, col, True, "mm")

    up = sum(1 for r in reports if r.up)
    d.rounded_rectangle((x0, 232, x0 + 300, 232 + 72), radius=16, fill=pal["card"], outline=pal["line"], width=2)
    _lat(d, (x0 + 24, 268), f"{up}/{len(reports)}", 44, pal["acc"], True, "lm")
    _fa(d, (x0 + 150, 252), "سرور آنلاین", 22, pal["mute"], False, "la")
    _fa(d, (x0 + 150, 282), "از ایران", 20, pal["dim"], False, "la")

    y = head_h
    for rep in reports:
        d.rounded_rectangle((x0, y, x1, y + row_h - 14), radius=16, fill=pal["card"], outline=pal["line"], width=2)
        cy2 = y + (row_h - 14) / 2
        dot = pal["green"] if rep.up else pal["red"]
        d.ellipse((x0 + 24, cy2 - 8, x0 + 40, cy2 + 8), fill=dot)
        if rep.up:
            d.ellipse((x0 + 20, cy2 - 12, x0 + 44, cy2 + 12), outline=dot, width=2)
        _auto(d, (x1 - 24, y + 18), rep.label or rep.host, 28, pal["fg"] if rep.up else pal["mute"], True, "ra")
        _lat(d, (x1 - 24, y + 52), rep.host, 20, pal["dim"], False, "ra")
        ping = rep.iran_avg
        _lat(d, (x0 + 62, cy2 - 14), _ms(ping), 38, _lat_color(ping, pal) if rep.up else pal["red"], True, "lm")
        up_s = f"UP {rep.uptime:.0f}%" if rep.uptime is not None else ("UP" if rep.up else "DOWN")
        _lat(d, (x0 + 62, cy2 + 20), up_s, 20, pal["mute"], False, "lm")
        _bar(d, x0 + 250, cy2 - 7, x0 + 250 + 250, 14, 0 if ping is None else max(.06, 1 - min(ping, 300) / 300),
             _lat_color(ping, pal) if rep.up else pal["red"], (20, 28, 36))
        y += row_h
    _lat(d, (x0, H - 54), "SPEEDVIPBOT", 22, pal["dim"], True, "la")
    _lat(d, (x1, H - 54), "check-host.net · live", 20, pal["dim"], False, "ra")
    return _png(img)


# ============================================================ style: MONO (clean black & white)

def _mono(title, subtitle, reports, intl):
    pal = dict(bg=(246, 246, 247), card=(255, 255, 255), line=(224, 224, 228), fg=(14, 14, 16),
               mute=(110, 110, 120), dim=(150, 150, 160), green=(22, 163, 74), amber=(202, 138, 4),
               red=(220, 38, 38), acc=(14, 14, 16))
    head_h = 250
    tile_h = 120
    row_h = 84
    H = head_h + tile_h + 40 + max(1, len(reports)) * row_h + 80
    img = Image.new("RGB", (W, H), pal["bg"])
    d = ImageDraw.Draw(img)
    x0, x1 = PAD, W - PAD

    _lat(d, (x0, 44), "SERVER MONITOR — IRAN", 24, pal["dim"], True, "la")
    _lat(d, (x1, 46), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), 22, pal["dim"], False, "ra")
    _auto(d, (x0, 78), title, 56, pal["fg"], True, "la")
    if subtitle:
        _auto(d, (x0, 150), subtitle, 26, pal["mute"], False, "la")
    d.line((x0, head_h - 20, x1, head_h - 20), fill=pal["line"], width=2)

    # KPI tiles
    up = sum(1 for r in reports if r.up)
    best = min((r.iran_avg for r in reports if r.iran_avg is not None), default=None)
    col, label = _intl_pal(intl.status, pal)
    tiles = [(f"{up}/{len(reports)}", "آنلاین", pal["fg"]),
             (_ms(best), "بهترین پینگ", pal["fg"]),
             (f"{int(intl.ratio*100)}%", "بین‌الملل", col),
             (label, "وضعیت بین‌الملل", col)]
    y = head_h
    tw = (x1 - x0 - 3 * 16) / 4
    for i, (val, lab, c) in enumerate(tiles):
        tx = x0 + i * (tw + 16)
        d.rounded_rectangle((tx, y, tx + tw, y + tile_h - 10), radius=18, fill=pal["card"], outline=pal["line"], width=2)
        _auto(d, (tx + tw / 2, y + 36), val, 40, c, True, "mm")
        _fa(d, (tx + tw / 2, y + 86), lab, 22, pal["mute"], False, "mm")
    y += tile_h + 30

    for rep in reports:
        d.rounded_rectangle((x0, y, x1, y + row_h - 14), radius=16, fill=pal["card"], outline=pal["line"], width=2)
        cy = y + (row_h - 14) / 2
        dot = pal["green"] if rep.up else pal["red"]
        d.ellipse((x0 + 24, cy - 8, x0 + 40, cy + 8), fill=dot)
        _auto(d, (x1 - 24, y + 16), rep.label or rep.host, 28, pal["fg"] if rep.up else pal["mute"], True, "ra")
        _lat(d, (x1 - 24, y + 48), rep.host, 20, pal["dim"], False, "ra")
        ping = rep.iran_avg
        _lat(d, (x0 + 62, cy - 12), _ms(ping), 34, pal["fg"] if rep.up else pal["red"], True, "lm")
        up_s = f"{rep.uptime:.0f}%" if rep.uptime is not None else "—"
        _lat(d, (x0 + 210, cy), up_s, 24, pal["mute"], True, "lm")
        _bar(d, x0 + 300, cy - 6, x0 + 300 + 240, 12, 0 if ping is None else max(.06, 1 - min(ping, 300) / 300),
             pal["fg"] if rep.up else pal["red"], (228, 228, 232))
        y += row_h
    _lat(d, (x0, H - 50), "SPEEDVIPBOT", 22, pal["dim"], True, "la")
    _lat(d, (x1, H - 50), "check-host.net · live", 20, pal["dim"], False, "ra")
    return _png(img)


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_RENDERERS = {"intel": _intel, "cyber": _cyber, "mono": _mono}


def render(style: str, title: str, subtitle: str, reports: list, intl) -> bytes:
    if style in _RENDERERS:
        return _RENDERERS[style](title, subtitle, reports, intl)
    from app.utils.monitorcard import render_card
    return render_card(title, subtitle, reports, intl)
