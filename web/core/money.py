"""Formatting helpers: Toman amounts and Persian digits (the store is Persian/RTL)."""

from __future__ import annotations

from contextvars import ContextVar

_lang: ContextVar[str] = ContextVar("lang", default="fa")


def set_lang(lang: str) -> None:
    _lang.set(lang if lang in ("fa", "en") else "fa")


_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_digits(value: object) -> str:
    return str(value).translate(_FA)


def toman(amount: int | float | None) -> str:
    fa = _lang.get() == "fa"
    if amount is None:
        return "—"
    text = f"{int(amount):,}"
    return (fa_digits(text) if fa else text) + (" تومان" if fa else " T")


def gb(value: int) -> str:
    fa = _lang.get() == "fa"
    if not value:
        return "نامحدود" if fa else "Unlimited"
    return (fa_digits(value) + " گیگ") if fa else (f"{value} GB")


def days(value: int) -> str:
    fa = _lang.get() == "fa"
    if not value:
        return "نامحدود" if fa else "Unlimited"
    return (fa_digits(value) + " روز") if fa else (f"{value} days")


def fa_or_en(value: object) -> str:
    return fa_digits(value) if _lang.get() == "fa" else str(value)
