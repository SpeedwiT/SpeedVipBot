"""Text helpers: HTML escaping, digit normalisation, money and size formatting."""

from __future__ import annotations

import html
import re

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_SEPARATORS_RE = re.compile(r"[,\s٬،_]")


def esc(value: object) -> str:
    """Escape any value for Telegram HTML parse mode."""
    return html.escape(str(value), quote=False)


def to_en_digits(text: str) -> str:
    """Convert Persian/Arabic digits to ASCII digits."""
    return text.translate(_DIGITS)


def parse_int(text: str | None) -> int | None:
    """Parse a user-typed integer ("۱۰۰٬۰۰۰", "100,000", " 50000 ") -> int, or None if not a number."""
    if text is None:
        return None
    cleaned = _SEPARATORS_RE.sub("", to_en_digits(text.strip()))
    if not cleaned or not re.fullmatch(r"-?\d+", cleaned):
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def money(amount: int) -> str:
    """50000 -> '50,000 تومان'."""
    return f"{amount:,} تومان"


def num(value: int) -> str:
    return f"{value:,}"


def gb(value: int | float) -> str:
    """Size in GB for display; 0 means unlimited."""
    if not value:
        return "نامحدود"
    if float(value).is_integer():
        return f"{int(value)} گیگ"
    return f"{value:.2f} گیگ"


def bytes_to_gb(value: int) -> float:
    return round(value / 1024**3, 2)


def gb_to_bytes(value: int | float) -> int:
    return int(value * 1024**3)


def fit(text: str, limit: int) -> str:
    """Shorten text to at most `limit` characters (adds an ellipsis)."""
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def mask(secret: str, keep: int = 4) -> str:
    if not secret:
        return ""
    return "•" * max(len(secret) - keep, 3) + secret[-keep:]


def card_format(card_number: str) -> str:
    """'6219861988624481' -> '6219-8619-8862-4481'."""
    digits = re.sub(r"\D", "", to_en_digits(card_number))
    return "-".join(digits[i : i + 4] for i in range(0, len(digits), 4))
