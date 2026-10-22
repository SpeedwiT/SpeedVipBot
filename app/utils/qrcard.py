"""Designed QR cards for subscription links (PNG), with Persian text and an optional custom background.

    png = render_qr_card(sub_url, title="SpeedVipBot", lines=["حجم: 50 گیگ", "انقضا: 1405/09/01"])
"""

from __future__ import annotations

import base64
import io
import unicodedata
from functools import lru_cache
from pathlib import Path

import arabic_reshaper
import segno
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
WIDTH, HEIGHT = 1080, 1350
QR_BOX = 640


@lru_cache(maxsize=2)
def _font_bytes(name: str) -> bytes:
    """Fonts ship base64-encoded (text files keep the repository text-only)."""
    return base64.b64decode((FONTS / f"{name}.ttf.b64").read_text(encoding="ascii"))


@lru_cache(maxsize=16)
def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    data = _font_bytes("Vazirmatn-Bold" if bold else "Vazirmatn-Regular")
    # BASIC layout + our own shaping/bidi gives the same result whether or not Pillow has libraqm.
    return ImageFont.truetype(io.BytesIO(data), size, layout_engine=ImageFont.Layout.BASIC)


def _printable(text: str) -> str:
    """Drop emoji/pictographs (the card font has no glyphs for them) and tidy spaces."""
    kept = "".join(ch for ch in text if unicodedata.category(ch) not in ("So", "Cs", "Co") and ch != "\ufe0f")
    return " ".join(kept.split())


def _rtl(text: str) -> str:
    """Shape Persian/Arabic letters and reorder for left-to-right drawing."""
    return get_display(arabic_reshaper.reshape(_printable(text)))


def _gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    base = Image.new("RGB", (1, height))
    for y in range(height):
        t = y / max(1, height - 1)
        base.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return base.resize(size)


def _background(custom: bytes | None) -> Image.Image:
    if custom:
        try:
            image = Image.open(io.BytesIO(custom)).convert("RGB")
            scale = max(WIDTH / image.width, HEIGHT / image.height)
            image = image.resize((int(image.width * scale) + 1, int(image.height * scale) + 1))
            left, top = (image.width - WIDTH) // 2, (image.height - HEIGHT) // 2
            image = image.crop((left, top, left + WIDTH, top + HEIGHT)).filter(ImageFilter.GaussianBlur(2))
            shade = Image.new("RGB", image.size, (8, 10, 30))
            return Image.blend(image, shade, 0.45)
        except Exception:  # unreadable upload: fall back to the default design
            pass
    image = _gradient((WIDTH, HEIGHT), (14, 18, 54), (88, 28, 135))
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    for (cx, cy, r, color) in (
        (180, 220, 260, (56, 189, 248, 90)),
        (930, 300, 220, (236, 72, 153, 80)),
        (860, 1180, 300, (34, 197, 94, 70)),
        (120, 1150, 200, (250, 204, 21, 50)),
    ):
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    image = Image.alpha_composite(image.convert("RGBA"), glow)
    return image.convert("RGB")


def _qr_image(data: str, box: int) -> Image.Image:
    """QR code drawn with an integer module size (crisp, reliably scannable), centered in a box."""
    # High error correction for short links; medium for long config URIs keeps modules large enough.
    qr = segno.make(data, error="h" if len(data) <= 120 else "m")
    modules = qr.symbol_size(scale=1, border=2)[0]
    scale = max(1, box // modules)
    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=scale, border=2, dark="#0f172a", light="#ffffff")
    buffer.seek(0)
    code = Image.open(buffer).convert("RGB")
    canvas = Image.new("RGB", (box, box), "#ffffff")
    canvas.paste(code, ((box - code.width) // 2, (box - code.height) // 2))
    return canvas


def _centered(draw: ImageDraw.ImageDraw, y: int, text: str, font: ImageFont.FreeTypeFont, fill: str) -> int:
    shaped = _rtl(text)
    left, top, right, bottom = draw.textbbox((0, 0), shaped, font=font)
    draw.text(((WIDTH - (right - left)) / 2, y), shaped, font=font, fill=fill)
    return y + (bottom - top)


def render_qr_card(
    data: str,
    *,
    title: str = "SpeedVipBot",
    subtitle: str = "اسکن کنید و متصل شوید",
    lines: list[str] | None = None,
    background: bytes | None = None,
) -> bytes:
    """Return a 1080x1350 PNG with a branded background, the QR code on a white rounded card,
    a title on top and up to four info lines below."""
    image = _background(background).convert("RGBA")
    draw = ImageDraw.Draw(image)

    title_font = _font(64 if len(title) <= 20 else 48)
    _centered(draw, 70, title[:40], title_font, "#ffffff")
    if subtitle:
        _centered(draw, 165, subtitle[:60], _font(34, bold=False), "#cbd5f5")

    card_size = QR_BOX + 80
    card_x, card_y = (WIDTH - card_size) // 2, 250
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (card_x + 10, card_y + 18, card_x + card_size + 10, card_y + card_size + 18), radius=48, fill=(0, 0, 0, 120)
    )
    image = Image.alpha_composite(image, shadow.filter(ImageFilter.GaussianBlur(18)))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((card_x, card_y, card_x + card_size, card_y + card_size), radius=48, fill="#ffffff")
    image.paste(_qr_image(data, QR_BOX), (card_x + 40, card_y + 40))

    y = card_y + card_size + 50
    for line in (lines or [])[:4]:
        y = _centered(draw, y, line, _font(40), "#f8fafc") + 26

    output = io.BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()
