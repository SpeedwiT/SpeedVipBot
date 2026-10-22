"""Premium emoji + button color transforms applied to every outgoing message (pure functions).

* Message text/captions (HTML parse mode): every mapped emoji outside tags/code becomes
  <tg-emoji emoji-id="...">🛒</tg-emoji>.
* Buttons: a mapped emoji in the label is removed from the text and set as the button's
  icon_custom_emoji_id (Telegram draws it before the text).
* Color mode "emoji"/"both": a 🟢/🔵/🔴 marker is prefixed according to the button style;
  "emoji" also drops the native style (for users on old Telegram apps).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

VS16 = "️"
COLOR_MARKERS = {"success": "🟢", "primary": "🔵", "danger": "🔴"}
COLOR_MODES = ("native", "emoji", "both")

_TAG_RE = re.compile(r"(<[^>]+>)")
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


def apply_to_html(text: str, emojis: EmojiMap) -> str:
    """Wrap mapped emojis in <tg-emoji> tags, skipping tag markup and code/pre/tg-emoji contents."""
    if not emojis or not text:
        return text
    out: list[str] = []
    skip_depth = 0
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
            emoji_id = emojis.lookup(match.group(0))
            if not emoji_id:
                return match.group(0)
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


def apply_to_markup(markup: object, emojis: EmojiMap, color_mode: str = "native") -> object:
    """Return a transformed deep copy of an inline/reply keyboard (other markups are returned as-is)."""
    if not isinstance(markup, (InlineKeyboardMarkup, ReplyKeyboardMarkup)):
        return markup
    if not emojis and color_mode == "native":
        return markup
    markup = markup.model_copy(deep=True)
    rows = markup.inline_keyboard if isinstance(markup, InlineKeyboardMarkup) else markup.keyboard
    for row in rows:
        for btn in row:
            if btn.icon_custom_emoji_id is None:
                text, icon = _button_icon(btn.text, emojis)
                if icon:
                    btn.text = text
                    btn.icon_custom_emoji_id = icon
            style = btn.style
            if color_mode in ("emoji", "both") and style in COLOR_MARKERS:
                marker = COLOR_MARKERS[style]
                if not btn.text.startswith(marker):
                    btn.text = f"{marker} {btn.text}"
                if color_mode == "emoji":
                    btn.style = None
    return markup
