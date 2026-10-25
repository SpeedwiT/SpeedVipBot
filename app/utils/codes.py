"""Unique codes and random names."""

from __future__ import annotations

import io
import re
import secrets
import string

import segno

TXN_PREFIX = "TXN-"
TXN_RE = re.compile(r"^TXN-[0-9a-f]{10}$")
USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}[a-z0-9]$")


def new_txn_code() -> str:
    """'TXN-8d0f2b8147' (10 hex chars). Uniqueness is enforced by the DB; callers retry on conflict."""
    return TXN_PREFIX + secrets.token_hex(5)


def normalize_txn(text: str) -> str | None:
    """Accept 'txn-8D0F2B8147', '8d0f2b8147', etc. -> canonical code, or None."""
    value = text.strip().lower()
    if not value.startswith("txn-"):
        value = "txn-" + value
    value = "TXN-" + value[4:]
    return value if TXN_RE.match(value) else None


def random_username(length: int = 8) -> str:
    """Panel-safe username: lowercase letter followed by letters/digits."""
    first = secrets.choice(string.ascii_lowercase)
    rest = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(length - 1))
    return first + rest


def valid_username(value: str) -> bool:
    """Lowercase English letters, digits and inner underscores; starts with a letter, 3-32 chars.

    Valid: ali12, mahdi, ws1_ksdf. Invalid: ali_, tele@, _mahdi, محسن, "a b".
    """
    return bool(USERNAME_RE.match(value)) and "__" not in value


_PASSWORD_SYMBOLS = "@#%+=_-"


def random_password(length: int = 16) -> str:
    """Strong random password (meets strict panel policies such as Pasarguard's: >= 12 chars, 2 upper,
    2 lower, 2 digits, 1 symbol). Symbols are shell/URL friendly."""
    length = max(length, 12)
    required = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(string.digits),
        secrets.choice(_PASSWORD_SYMBOLS),
    ]
    alphabet = string.ascii_letters + string.digits
    chars = required + [secrets.choice(alphabet) for _ in range(length - len(required))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def qr_png(data: str, scale: int = 8) -> bytes:
    buffer = io.BytesIO()
    segno.make(data, error="m").save(buffer, kind="png", scale=scale, border=2)
    return buffer.getvalue()
