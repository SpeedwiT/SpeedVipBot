"""Jalali (Solar Hijri) date formatting. All dates shown to users go through these helpers."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import jdatetime

DEFAULT_TZ = ZoneInfo("Asia/Tehran")

MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)


def _local(value: datetime, tz: ZoneInfo | None) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz or DEFAULT_TZ)


def to_jalali(value: datetime, tz: ZoneInfo | None = None) -> jdatetime.datetime:
    return jdatetime.datetime.fromgregorian(datetime=_local(value, tz).replace(tzinfo=None))


def jdate(value: datetime | None, tz: ZoneInfo | None = None) -> str:
    """'1405/08/01'"""
    if value is None:
        return "—"
    return to_jalali(value, tz).strftime("%Y/%m/%d")


def jdatetime_str(value: datetime | None, tz: ZoneInfo | None = None) -> str:
    """'1405/08/01 - 14:30'"""
    if value is None:
        return "—"
    return to_jalali(value, tz).strftime("%Y/%m/%d - %H:%M")


def jdate_long(value: datetime | None, tz: ZoneInfo | None = None) -> str:
    """'1 آبان 1405'"""
    if value is None:
        return "—"
    j = to_jalali(value, tz)
    return f"{j.day} {MONTHS[j.month - 1]} {j.year}"


def remaining_days(expires_at: datetime | None, now: datetime | None = None) -> int | None:
    """Whole days left (0 when expired); None for no expiry."""
    if expires_at is None:
        return None
    now = now or datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    seconds = (expires_at - now).total_seconds()
    return 0 if seconds <= 0 else math.ceil(seconds / 86400)
