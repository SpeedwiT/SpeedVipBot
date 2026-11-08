"""Professional dark monitoring card (PNG): Iran-only reachability for one or many servers.

    png = render_card("پنل اصلی", "مرزبان", reports, intl)

Original design. Rajdhani (techy, OFL) for Latin/numbers, Vazirmatn for Persian. The caller renders in
a thread. `reports` is a list of monitor.HostReport; `intl` is an optional monitor.Intl gauge.
"""

from __future__ import annotations

import base64
import io
from datetime import datetime, timezone
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from app.utils.qrcard import _printable, _rtl

_FONTS = __import__("pathlib").Path(__file__).resolve().parents[1] / "assets" / "fonts"

# palette
BG = (10, 10, 12)
CARD = (21, 21, 26)
CARD2 = (27, 27, 33)
LINE = (42, 42, 50)
FG = (244, 244, 246)
MUTE = (138, 138, 148)
DIM = (96, 96, 106)
GREEN = (52, 211, 153)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
IRAN = (99, 179, 255)

W = 1080
PAD = 48


@lru_cache(maxsize=8)
def _f(name: str, size: int) -> ImageFont.FreeTypeFont:
    data = base64.b64decode((_FONTS / f"{name}.ttf.b64").read_text(encoding="ascii"))
    return ImageFont.truetype(io.BytesIO(data), size, layout_engine=ImageFont.Layout.BASIC)


def raj(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return _f("Rajdhani-Bold" if bold else "Rajdhani-SemiBold", size)


def vaz(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return _f("Vazirmatn-Bold" if bold else "Vazirmatn-Regular", size)


def _is_fa(s: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in s)


def _fa(d, xy, s, size, fill, bold=True, anchor="la", spacing=0):
    s = _printable(s)
    d.text(xy, _rtl(s), font=vaz(size, bold), fill=fill, anchor=anchor)


def _lat(d, xy, s, size, fill, bold=True, anchor="la"):
    """Latin/number text in Rajdhani (techy)."""
    d.text(xy, _printable(s), font=raj(size, bold), fill=fill, anchor=anchor)


def _auto(d, xy, s, size, fill, bold=True, anchor="la"):
    (_fa if _is_fa(s) else _lat)(d, xy, s, size, fill, bold, anchor)


def _ms(v) -> str:
    return f"{v:.0f}ms" if v is not None else "—"


def _intl_colors(status: str):
    return {"good": (GREEN, "عالی"), "degraded": (AMBER, "متوسط"), "poor": (RED, "ضعیف")}.get(status, (DIM, "نامشخص"))


def _bar(d, x0, y, x1, h, frac, col):
    r = h // 2
    d.rounded_rectangle((x0, y, x1, y + h), radius=r, fill=(46, 46, 54))
    w = max(h, (x1 - x0) * max(0.0, min(1.0, frac)))
    if frac > 0:
        d.rounded_rectangle((x0, y, x0 + w, y + h), radius=r, fill=col)


def _lat_color(ms):
    if ms is None:
        return RED
    return GREEN if ms < 100 else (AMBER if ms < 180 else RED)


def render_card(title: str, subtitle: str, reports: list, intl=None, *, brand: str = "SPEEDVIPBOT") -> bytes:
    reports = reports or []
    head_h = 196
    intl_h = 150 if intl is not None else 0
    sec_h = 56
    row_h = 104
    foot_h = 74
    H = head_h + intl_h + sec_h + max(1, len(reports)) * row_h + foot_h + PAD

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    x0, x1 = PAD, W - PAD

    # ---- header ----
    _lat(d, (x0, 44), f"{brand} · MONITOR", 26, DIM, False, "la")
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d  %H:%M UTC")
    _lat(d, (x1, 46), when, 24, DIM, False, "ra")
    _lat(d, (x1, 118), "IR", 24, IRAN, True, "rm")
    d.ellipse((x1 - 92, 104, x1 - 64, 132), outline=IRAN, width=2)
    _auto(d, (x0, 78), title or (reports[0].host if reports else "—"), 56, FG, True, "la")
    if subtitle:
        _auto(d, (x0, 146), subtitle, 28, MUTE, False, "la")
    d.line((x0, head_h - 14, x1, head_h - 14), fill=LINE, width=2)

    y = head_h

    # ---- international connectivity gauge ----
    if intl is not None:
        d.rounded_rectangle((x0, y, x1, y + intl_h - 20), radius=22, fill=CARD, outline=LINE, width=2)
        col, label = _intl_colors(intl.status)
        _fa(d, (x1 - 28, y + 30), "اتصال بین‌الملل ایران", 30, FG, True, "ra")
        _fa(d, (x1 - 28, y + 74), "دسترسی ایران به اینترنت جهانی (لحظه‌ای)", 22, MUTE, False, "ra")
        # status pill
        pw = 150
        d.rounded_rectangle((x0 + 28, y + 30, x0 + 28 + pw, y + 30 + 48), radius=14, fill=col)
        _fa(d, (x0 + 28 + pw / 2, y + 30 + 24), label, 26, BG, True, "mm")
        # bar + metrics
        _bar(d, x0 + 28, y + 96, x0 + 28 + 420, 14, intl.ratio, col)
        _lat(d, (x0 + 28 + 440, y + 95), f"{int(intl.ratio * 100)}%", 26, FG, True, "la")
        _lat(d, (x0 + 28 + 440 + 110, y + 95), _ms(intl.avg_ms), 26, MUTE, False, "la")
        y += intl_h

    # ---- servers section ----
    _fa(d, (x1, y + 10), f"سرورها — از داخل ایران ({len(reports)})", 26, MUTE, False, "ra")
    y += sec_h

    for rep in reports:
        d.rounded_rectangle((x0, y, x1, y + row_h - 16), radius=18, fill=CARD, outline=LINE, width=2)
        cy = y + (row_h - 16) / 2
        up = rep.up
        d.ellipse((x0 + 26, cy - 9, x0 + 44, cy + 9), fill=GREEN if up else RED)
        name = (rep.label or rep.host or "—")
        _auto(d, (x1 - 28, y + 24), name, 30, FG if up else MUTE, True, "ra")
        _lat(d, (x1 - 28, y + 60), f"{rep.host}:{rep.port}", 22, DIM, False, "ra")
        # left block: big Iran ping + uptime + bar
        ping = rep.iran_avg
        _lat(d, (x0 + 70, cy - 16), _ms(ping), 40, _lat_color(ping) if up else RED, True, "lm")
        up_s = f"UP {rep.uptime:.0f}%" if rep.uptime is not None else ("UP" if up else "DOWN")
        _lat(d, (x0 + 70, cy + 22), up_s, 22, MUTE, False, "lm")
        frac = 0.0 if ping is None else max(0.06, 1 - min(ping, 300) / 300)
        _bar(d, x0 + 270, cy - 7, x0 + 270 + 300, 14, frac, _lat_color(ping) if up else RED)
        _lat(d, (x0 + 270 + 316, cy), f"{rep.reached}/{rep.total}", 22, DIM, False, "lm")
        y += row_h

    # ---- footer ----
    _lat(d, (x0, H - foot_h + 18), brand, 24, DIM, False, "la")
    _lat(d, (x1, H - foot_h + 18), "check-host.net · live · Iran nodes", 22, DIM, False, "ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_monitor_card(report, *, title: str = "", subtitle: str = "", intl=None, brand: str = "SPEEDVIPBOT") -> bytes:
    """Single-host convenience wrapper (customer config card)."""
    rep = report
    if not rep.label:
        rep.label = title or rep.host
    return render_card(title or rep.host, subtitle, [rep], intl, brand=brand)
