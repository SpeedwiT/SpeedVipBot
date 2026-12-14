"""Premium emoji + button theme transforms applied to every outgoing message (pure functions).

* Message text/captions (HTML parse mode): every mapped emoji outside tags/code becomes
  <tg-emoji emoji-id="...">🛒</tg-emoji>.
* Button theme: the admin can override any button (matched by its label without emojis) with a
  new color, label and/or premium icon.
* Buttons: a mapped emoji in the label is removed from the text and set as the button's
  icon_custom_emoji_id (Telegram draws it before the text).
* Color mode "emoji"/"both": a 🟢/🔵/🔴 marker is prefixed according to the button style;
  "emoji" also drops the native style (for users on old Telegram apps).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

VS16 = "️"
COLOR_MARKERS = {"success": "🟢", "primary": "🔵", "danger": "🔴"}
COLOR_MODES = ("native", "emoji", "both")

_TAG_RE = re.compile(r"(<[^>]+>)")
# Telegram refuses a message with too many custom emojis; the rest of a long text keeps normal emojis.
MAX_CUSTOM_EMOJIS = 100
_SKIP_TAGS = ("code", "pre", "tg-emoji")


def normalize_emoji(value: str) -> str:
    return value.replace(VS16, "").strip()


@dataclass(frozen=True)
class EmojiMap:
    """Compiled emoji -> custom_emoji_id mapping."""

    mapping: dict[str, str]  # normalized emoji -> custom emoji id
    pattern: re.Pattern[str] | None

    @classmethod
    def build(cls, mapping: dict[str, str]) -> EmojiMap:
        normalized = {normalize_emoji(k): v for k, v in mapping.items() if normalize_emoji(k) and v}
        if not normalized:
            return cls({}, None)
        # Longest first so multi-codepoint emojis (👨‍💻) win over their parts; VS16 is optional.
        alternatives = [
            "".join(re.escape(ch) + f"{VS16}?" for ch in key)
            for key in sorted(normalized, key=len, reverse=True)
        ]
        return cls(normalized, re.compile("|".join(alternatives)))

    def __bool__(self) -> bool:
        return self.pattern is not None

    def lookup(self, matched: str) -> str | None:
        return self.mapping.get(normalize_emoji(matched))


EMPTY = EmojiMap({}, None)

STYLES = ("success", "primary", "danger")

COLOR_SCHEMES: dict[str, tuple[str, dict[str, str | None]]] = {
    "modern_clean": ("مدرن (منوی آبی/سبز + داخلی کلاسیک) ✨", {}),
    "default": ("استاندارد (آبی / سبز / قرمز)", {}),
    "all_blue": ("آبی یکدست 🔵", {"success": "primary", "primary": "primary", "danger": "primary"}),
    "all_green": ("سبز یکدست 🟢", {"success": "success", "primary": "success", "danger": "success"}),
    "blue_green": ("آبی و سبز 🔵🟢", {"success": "success", "primary": "primary", "danger": "primary"}),
    "green_red": ("سبز و قرمز 🟢🔴", {"success": "success", "primary": "success", "danger": "danger"}),
    "classic": ("کلاسیک (بدون رنگ) ⚪️", {"success": None, "primary": None, "danger": None}),
}

_MAIN_MENU_GREEN_CB = {"m:tutorials:0", "m:botlic:0", "adm:home"}
_MAIN_MENU_CORE_CB = {"m:buy:0", "m:services:0", "m:wallet:0", "m:support:0"}


def normalize_label(text: str) -> str:
    """Button identity for theming: letters/digits/marks only (emojis, symbols and markers dropped)."""
    kept = []
    for ch in text:
        if ch in "\u200c ":
            kept.append(ch)
        elif unicodedata.category(ch)[0] in "LMN":
            kept.append(ch)
        else:
            kept.append(" ")
    return " ".join("".join(kept).replace("\u200c ", "\u200c").split())


@dataclass(frozen=True)
class UiStyle:
    """Everything the outgoing transform needs: premium emojis, color mode and per-button theme."""

    emojis: EmojiMap = EMPTY
    color_mode: str = "native"
    theme: dict[str, dict[str, Any]] = field(default_factory=dict)
    rich_ui: bool = False
    colored_buttons: bool = True
    color_scheme: str = "default"

    @property
    def is_noop(self) -> bool:
        return (
            not self.emojis
            and self.color_mode == "native"
            and not self.theme
            and not self.rich_ui
            and self.colored_buttons
            and self.color_scheme == "default"
        )


def _strip_edge_emojis(text: str) -> str:
    """Remove emoji/symbol characters at the start and end of a label."""
    chars = list(text.strip())
    while chars and unicodedata.category(chars[-1])[0] not in "LMN":
        chars.pop()
    while chars and unicodedata.category(chars[0])[0] not in "LMN":
        chars.pop(0)
    return "".join(chars).strip() or text


def apply_to_html(text: str, emojis: EmojiMap) -> str:
    """Wrap mapped emojis in <tg-emoji> tags, skipping tag markup and code/pre/tg-emoji contents."""
    if not emojis or not text:
        return text
    out: list[str] = []
    skip_depth = 0
    used = 0
    for part in _TAG_RE.split(text):
        if not part:
            continue
        if part.startswith("<") and part.endswith(">"):
            name = part[1:-1].strip().lstrip("/").split()[0].lower() if len(part) > 2 else ""
            if name in _SKIP_TAGS:
                if part.startswith("</"):
                    skip_depth = max(0, skip_depth - 1)
                elif not part.endswith("/>"):
                    skip_depth += 1
            out.append(part)
            continue
        if skip_depth:
            out.append(part)
            continue

        def repl(match: re.Match[str]) -> str:
            nonlocal used
            emoji_id = emojis.lookup(match.group(0))
            if not emoji_id or used >= MAX_CUSTOM_EMOJIS:
                return match.group(0)
            used += 1
            return f'<tg-emoji emoji-id="{emoji_id}">{match.group(0)}</tg-emoji>'

        out.append(emojis.pattern.sub(repl, part))  # type: ignore[union-attr]
    return "".join(out)


def _button_icon(text: str, emojis: EmojiMap) -> tuple[str, str | None]:
    """Move the first mapped emoji at the start or end of a label into an icon id."""
    if not emojis:
        return text, None
    stripped = text.strip()
    for match in emojis.pattern.finditer(stripped):  # type: ignore[union-attr]
        at_start = match.start() == 0
        at_end = match.end() == len(stripped)
        if at_start or at_end:
            emoji_id = emojis.lookup(match.group(0))
            if emoji_id:
                new_text = (stripped[: match.start()] + stripped[match.end() :]).strip()
                return (new_text or stripped), emoji_id if new_text else None
    return text, None


def apply_to_markup(
    markup: object,
    emojis: EmojiMap,
    color_mode: str = "native",
    theme: dict[str, dict[str, Any]] | None = None,
    *,
    colored_buttons: bool = True,
    color_scheme: str = "default",
) -> object:
    """Return a transformed deep copy of an inline/reply keyboard (other markups are returned as-is)."""
    if not isinstance(markup, (InlineKeyboardMarkup, ReplyKeyboardMarkup)):
        return markup
    if not emojis and color_mode == "native" and not theme and colored_buttons and color_scheme == "default":
        return markup
    markup = markup.model_copy(deep=True)
    scheme_map = COLOR_SCHEMES.get(color_scheme, ("", {}))[1]
    rows = markup.inline_keyboard if isinstance(markup, InlineKeyboardMarkup) else markup.keyboard
    is_main_menu = False
    if color_scheme == "modern_clean" and isinstance(markup, InlineKeyboardMarkup):
        cbs = {getattr(b, "callback_data", None) or "" for r in rows for b in r}
        is_main_menu = bool(cbs & _MAIN_MENU_CORE_CB) and not any("بازگشت" in b.text or "لغو" in b.text for r in rows for b in r)

    for row in rows:
        for btn in row:
            override = (theme or {}).get(normalize_label(btn.text)) if theme else None
            if override:
                if override.get("text"):
                    btn.text = str(override["text"])[:64]
                if override.get("style") in STYLES:
                    btn.style = override["style"]
                if override.get("icon"):
                    btn.icon_custom_emoji_id = str(override["icon"])
                    btn.text = _strip_edge_emojis(btn.text)
            if btn.icon_custom_emoji_id is None:
                text, icon = _button_icon(btn.text, emojis)
                if icon:
                    btn.text = text
                    btn.icon_custom_emoji_id = icon
            if not colored_buttons or color_scheme == "classic":
                btn.style = None
            elif color_scheme == "modern_clean" and isinstance(markup, InlineKeyboardMarkup):
                if is_main_menu:
                    cb = getattr(btn, "callback_data", None) or ""
                    is_bottom = bool(getattr(btn, "url", None) or getattr(btn, "web_app", None) or cb in _MAIN_MENU_GREEN_CB)
                    btn.style = "success" if is_bottom else "primary"
                else:
                    btn.style = None
            elif scheme_map and btn.style in scheme_map:
                btn.style = scheme_map[btn.style]
            style = btn.style
            if color_mode in ("emoji", "both") and style in COLOR_MARKERS:
                marker = COLOR_MARKERS[style]
                if not btn.text.startswith(marker):
                    btn.text = f"{marker} {btn.text}"
                if color_mode == "emoji":
                    btn.style = None
    return markup
