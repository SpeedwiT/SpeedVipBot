"""Telegram contact phone verification: normalization, Iran-only validation, and verified registry."""

from __future__ import annotations

import re

from app.core.context import App
from app.services.settings import K

_NON_DIGIT_RE = re.compile(r"[^\d+]")


def normalize_phone(raw: str | None) -> str:
    """Normalize a phone string to E.164-like `+<digits>` (handles 09..., 989..., 0098...)."""
    if not raw:
        return ""
    s = _NON_DIGIT_RE.sub("", str(raw).strip())
    if not s:
        return ""
    if s.startswith("00"):
        s = "+" + s[2:]
    digits = s.lstrip("+")
    if not digits.isdigit():
        return ""
    if digits.startswith("09") and len(digits) == 11:
        return "+98" + digits[1:]
    if digits.startswith("98") and len(digits) == 12:
        return "+" + digits
    return "+" + digits


def is_iran_phone(phone: str | None) -> bool:
    """True iff normalized phone is an Iranian (+98) number."""
    norm = normalize_phone(phone)
    return norm.startswith("+98") and len(norm) >= 12


async def get_phone(app: App, user_id: int) -> str | None:
    data = await app.settings.get(K.PHONE_VERIFIED_USERS) or {}
    val = data.get(str(user_id))
    return str(val) if val else None


async def is_verified(app: App, user_id: int) -> bool:
    return bool(await get_phone(app, user_id))


async def save_phone(app: App, user_id: int, phone: str) -> str:
    norm = normalize_phone(phone)
    data = dict(await app.settings.get(K.PHONE_VERIFIED_USERS) or {})
    data[str(user_id)] = norm
    await app.settings.set(K.PHONE_VERIFIED_USERS, data)
    return norm


async def clear_phone(app: App, user_id: int) -> None:
    data = dict(await app.settings.get(K.PHONE_VERIFIED_USERS) or {})
    if str(user_id) in data:
        data.pop(str(user_id), None)
        await app.settings.set(K.PHONE_VERIFIED_USERS, data)
