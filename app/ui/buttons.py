"""Inline button kit: colored buttons (Telegram button styles) with short labels.

Color rules (also applied as 🟢/🔵/🔴 prefixes when the admin picks the "emoji" color mode):
  * GREEN  (success) - actions: buy, confirm, pay, create
  * BLUE   (primary) - navigation: lists, details, next page, stats
  * RED    (danger)  - back, cancel, close, delete
Labels are at most 32 characters, so they never overflow the button. Put the button's emoji at the
end of the label ("کیف پول 💳"); when the admin maps that emoji to a premium emoji, VipBot turns it
into the button's custom icon automatically.
"""

from __future__ import annotations

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.utils.text import fit

MAX_LABEL = 32


class Style(StrEnum):
    GREEN = "success"
    BLUE = "primary"
    RED = "danger"


def button(
    text: str,
    callback: CallbackData | str | None = None,
    *,
    style: Style | None = Style.BLUE,
    url: str | None = None,
    copy_text: str | None = None,
) -> InlineKeyboardButton:
    """One inline button. Exactly one of `callback`, `url` or `copy_text` must be given."""
    if sum(x is not None for x in (callback, url, copy_text)) != 1:
        raise ValueError("button() needs exactly one of callback, url, copy_text")
    kwargs: dict = {"text": fit(text, MAX_LABEL)}
    if style is not None:
        kwargs["style"] = style.value
    if callback is not None:
        kwargs["callback_data"] = callback.pack() if isinstance(callback, CallbackData) else callback
    elif url is not None:
        kwargs["url"] = url
    else:
        from aiogram.types import CopyTextButton

        kwargs["copy_text"] = CopyTextButton(text=copy_text)
    return InlineKeyboardButton(**kwargs)


def green(text: str, callback: CallbackData | str | None = None, **kw) -> InlineKeyboardButton:
    return button(text, callback, style=Style.GREEN, **kw)


def blue(text: str, callback: CallbackData | str | None = None, **kw) -> InlineKeyboardButton:
    return button(text, callback, style=Style.BLUE, **kw)


def red(text: str, callback: CallbackData | str | None = None, **kw) -> InlineKeyboardButton:
    return button(text, callback, style=Style.RED, **kw)


class Kb:
    """Tiny keyboard builder: Kb().row(a, b).row(c).back(cb).markup()."""

    def __init__(self) -> None:
        self._rows: list[list[InlineKeyboardButton]] = []

    def row(self, *buttons: InlineKeyboardButton | None) -> Kb:
        items = [b for b in buttons if b is not None]
        if items:
            self._rows.append(items)
        return self

    def rows(self, buttons: list[InlineKeyboardButton], width: int = 1) -> Kb:
        """Add many buttons, `width` per row."""
        for i in range(0, len(buttons), width):
            self.row(*buttons[i : i + width])
        return self

    def back(self, callback: CallbackData | str, text: str | None = None) -> Kb:
        from app.texts import common

        return self.row(red(text or common.BTN_BACK, callback))

    def cancel(self, callback: CallbackData | str, text: str | None = None) -> Kb:
        from app.texts import common

        return self.row(red(text or common.BTN_CANCEL, callback))

    def markup(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=self._rows)

    def __len__(self) -> int:
        return len(self._rows)
