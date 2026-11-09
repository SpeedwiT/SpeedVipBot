"""The production monitoring card: a modern glass / gradient dashboard (one complete image).

    png = render("پنل اصلی", "مرزبان · ۶ سرور", reports, intl)

Every config/server is placed automatically by its country (code + Persian name) and its inbound
name, with live Iran ping, uptime and status. `render_aurora` is the implementation; `render`
is the public entry point. Original design — Rajdhani (OFL) for numbers, Vazirmatn for Persian.
"""

from __future__ import annotations

import io
import math
import os
import unicodedata
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from app.utils.monitorcard import _auto, _fa, _lat, _ms, raj, vaz

# Color flag emojis come from a system Noto Color Emoji font (installed in the Docker image). When it
# is missing (e.g. a bare-metal run), the card falls back to a country-code pill, so it never breaks.
_EMOJI_PATHS = (
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/google-noto-color-emoji/NotoColorEmoji.ttf",
    "/usr/share/fonts/truetype/noto-color-emoji/NotoColorEmoji.ttf",
    "/usr/share/fonts/NotoColorEmoji.ttf",
)
_EMOJI_STRIKE = 109  # Noto Color Emoji ships fixed-size bitmap strikes at 109px


@lru_cache(maxsize=1)
def _emoji_font():
    # Flag emojis are sequences of two regional indicators; combining them into one flag glyph needs
    # complex text shaping (libraqm). Without it PIL draws two separate letter tiles, so we only use
    # the emoji font when raqm is present and otherwise fall back to a clean country-code pill.
    try:
        if not features.check("raqm"):
            return None
    except Exception:
        return None
    for p in _EMOJI_PATHS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, _EMOJI_STRIKE, layout_engine=ImageFont.Layout.RAQM)
            except Exception:
                continue
    return None


def _norm(s) -> str:
    """Normalize fancy Unicode letters (Telegram 'fonts' = mathematical alphanumeric symbols) back to
    plain characters so they render in our fonts instead of showing as empty boxes."""
    try:
        return unicodedata.normalize("NFKC", str(s or ""))
    except Exception:
        return str(s or "")


@lru_cache(maxsize=256)
def _flag_img(cc: str, h: int):
    """An RGBA image of a country's flag emoji at height `h`, or None when unavailable."""
    cc = (cc or "").strip().lower()
    font = _emoji_font()
    if font is None or len(cc) != 2 or not cc.isascii() or not cc.isalpha():
        return None
    try:
        glyph = chr(0x1F1E6 + ord(cc[0]) - 97) + chr(0x1F1E6 + ord(cc[1]) - 97)
        tmp = Image.new("RGBA", (_EMOJI_STRIKE * 2, _EMOJI_STRIKE * 2), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((4, 4), glyph, font=font, embedded_color=True)
        bbox = tmp.getbbox()
        if not bbox:
            return None
        crop = tmp.crop(bbox)
        w = max(1, round(crop.width * h / crop.height))
        return crop.resize((w, h), Image.LANCZOS)
    except Exception:
        return None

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


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa_digits(s: str) -> str:
    return str(s).translate(_FA_DIGITS)


def _tehran_now() -> datetime:
    """Current time in Iran. Iran has had no DST since 2022, so a fixed +03:30 is always correct and
    needs no tz database; fall back to it if zoneinfo is unavailable."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Tehran"))
    except Exception:
        return datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=3, minutes=30)))


def _jalali_stamp() -> str:
    """Precise Jalali (Shamsi) date + Iran clock, e.g. ۱۴۰۵/۰۸/۱۹ · ۱۵:۳۴ (Persian digits)."""
    now = _tehran_now()
    try:
        import jdatetime
        jd = jdatetime.datetime.fromgregorian(datetime=now)
        return _fa_digits(jd.strftime("%Y/%m/%d · %H:%M"))
    except Exception:
        return _fa_digits(now.strftime("%Y/%m/%d · %H:%M"))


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
    ch, cgap = 158, 18
    H = 200 + (hero_h + 40) + rows * (ch + cgap) + 70

    base = _vgrad((W, H), (26, 20, 54), (10, 12, 30)).convert("RGBA")
    _blob(base, 180, 160, 320, (120, 70, 230), 120)
    _blob(base, 960, 440, 360, (40, 120, 220), 110)
    _blob(base, 560, H - 150, 420, (30, 180, 160), 80)
    d = ImageDraw.Draw(base)
    x0, x1 = PAD, W - PAD

    # header — brand (admin's bot name) + Jalali date & Iran time
    brand = _norm(brand)
    _auto(d, (x0, 40), brand, 26, (205, 210, 240), True, "la")
    _fa(d, (x1, 40), _jalali_stamp(), 24, (205, 210, 240), True, "ra")
    _fa(d, (x1, 74), "به‌وقت ایران · مانیتورینگ زنده", 18, DIM, False, "ra")
    _auto(d, (x0, 74), _norm(title) or (reports[0].country if reports else "—"), 52, FG, True, "la")
    if subtitle:
        _auto(d, (x0, 140), _norm(subtitle), 26, MUTE, False, "la")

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
        # status dot + flag (color emoji) or country-code pill (left)
        d.ellipse((tx + 24, ty + 26, tx + 42, ty + 44), fill=dot)
        flag = _flag_img(rep.cc, 30)
        if flag is not None:
            base.alpha_composite(flag, (int(tx + 56), int(ty + 22)))
        elif rep.cc:
            pill = rep.cc.upper()
            pw = raj(22, True).getlength(pill) + 26
            _glass(base, (tx + 56, ty + 24, tx + 56 + pw, ty + 50), radius=9,
                   fill=(13, 16, 38, 210), outline=(255, 255, 255, 70))
            _lat(d, (tx + 56 + pw / 2, ty + 37), pill, 22, (255, 255, 255), True, "mm")
        # country name (top-right) + inbound name (below, muted) — the inbound is what matters
        _auto(d, (tx + gw - 24, ty + 22), _norm(_server_name(rep)), 28, FG if rep.up else MUTE, True, "ra")
        sub = _norm(rep.inbound or rep.host)
        _auto(d, (tx + gw - 24, ty + 60), _truncate(sub, vaz(19, False), gw - 48), 19, DIM, False, "ra")
        # big ping + uptime (uptime sits lower so it never touches the inbound name above)
        ping = rep.iran_avg
        _lat(d, (tx + 24, ty + 80), _ms(ping), 40, _lat_color(ping) if rep.up else RED, True, "la")
        up_s = f"uptime {rep.uptime:.0f}%" if rep.uptime is not None else ("online" if rep.up else "offline")
        _lat(d, (tx + 26, ty + 138), up_s, 18, MUTE, False, "lm")
        # uptime bar (bottom-right, aligned with the uptime label)
        upf = (rep.uptime or (100 if rep.up else 0)) / 100
        bx0, bx1 = tx + gw - 210, tx + gw - 24
        d.rounded_rectangle((bx0, ty + 132, bx1, ty + 144), radius=6, fill=(255, 255, 255, 40))
        if upf > 0:
            d.rounded_rectangle((bx0, ty + 132, bx0 + (bx1 - bx0) * max(0.05, min(1, upf)), ty + 144),
                                radius=6, fill=dot)

    out = base.convert("RGB")
    d2 = ImageDraw.Draw(out)
    _auto(d2, (x0, H - 44), brand, 22, DIM, True, "la")
    _lat(d2, (x1, H - 44), "check-host.net · from Iran only", 20, DIM, False, "ra")
    return _png(out)


# Public entry point (what handlers call). `brand` is the admin's bot/shop name.
def render(title: str, subtitle: str, reports: list, intl=None, *, brand: str = "SPEEDVIPBOT") -> bytes:
    return render_aurora(title, subtitle, reports, intl, brand=brand or "SPEEDVIPBOT")
