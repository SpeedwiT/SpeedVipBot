"""Telegram Bot API 10.x Rich Message (`sendRichMessage` / `InputRichMessage`) helpers.

Converts existing SpeedVipBot HTML screens into structured Rich HTML and native
`InputRichBlock*` objects (`is_bordered=True`, `is_striped=True` tables, headings,
blockquotes, preformatted blocks, bullet lists, dividers, and `is_rtl=True`):

- Leading title lines (`EMOJI <b>Title</b>`) -> `<h2>...</h2>` (`InputRichBlockSectionHeading`)
- Standalone subheadings (bold headings or `Label:` section headers) -> `<h3>...</h3>`
- Two or more consecutive `Key: Value` lines -> bordered, striped 2-column `<table>`
- Explicit `<table>` HTML -> native `InputRichBlockTable(is_bordered=True, is_striped=True)`
- Divider lines (`━━━━━`, `-----`) -> `<hr/>` (`InputRichBlockDivider`)
- Bullet lists (`• item`) -> `<ul><li>...</li></ul>` (`InputRichBlockList`)
- Warnings, tips, notes and selection prompts (`⚠️`, `💡`, `ℹ️`, `📌`, `👇`) -> `<blockquote>...</blockquote>`

`<pre>...</pre>`, existing `<blockquote>...</blockquote>` and explicit `<table>...</table>`
blocks are preserved cleanly. Short status alerts stay plain classic messages.
"""

from __future__ import annotations

import re
from html import escape, unescape
from html.parser import HTMLParser
from typing import Any

from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockDivider,
    InputRichBlockList,
    InputRichBlockListItem,
    InputRichBlockParagraph,
    InputRichBlockPreformatted,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
    RichTextBold,
    RichTextCode,
    RichTextCustomEmoji,
    RichTextItalic,
    RichTextSpoiler,
    RichTextStrikethrough,
    RichTextUnderline,
    RichTextUrl,
)

_PROTECTED_RE = re.compile(
    r"(<pre\b[^>]*>.*?</pre>|<blockquote\b[^>]*>.*?</blockquote>|<table\b[^>]*>.*?</table>|<details\b[^>]*>.*?</details>)",
    re.IGNORECASE | re.DOTALL,
)
_DIVIDER_RE = re.compile(r"^[\s━─═\-_—]{4,}$")
_BOLD_LINE_RE = re.compile(r"^\s*(?P<prefix>(?:<tg-emoji\b[^>]*>.*?</tg-emoji>|[^\w<\s])*\s*)?<b>(?P<title>.+?)</b>\s*$")
_BULLET_RE = re.compile(r"^\s*(?:•|▪︎?|▫︎?|🔹|🔸|▫️|▪️|\*|-)\s+(?P<body>.+)$")
_RICH_TAG_RE = re.compile(r"<(?:h[1-6]|table|ul|ol|hr|details)\b", re.IGNORECASE)
_PLAIN_TAG_RE = re.compile(r"<[^>]+>")
_EMOJI_ID_RE = re.compile(r'emoji-id="([^"]+)"')
_TOKEN_RE = re.compile(r"(<[^>]+>|[^<]+)")

_CALLOUT_PREFIXES = ("⚠️", "⚠", "💡", "ℹ️", "ℹ", "📌", "🔔", "📢", "🔒", "🛡")
_URL_SCHEME_BEFORE_RE = re.compile(r"(?:https?|tg|ftp|mailto|vless|vmess|trojan|ss)$", re.IGNORECASE)


def _strip_tags(text: str) -> str:
    return unescape(_PLAIN_TAG_RE.sub("", text)).strip()


def _tags_balanced(html: str) -> bool:
    """Quick tag balance check so multi-line formatted blocks stay intact as one paragraph."""
    stack: list[str] = []
    for match in re.finditer(r"<(/?)([a-zA-Z0-9-]+)([^>]*)>", html):
        closing, tag, attrs = match.group(1), match.group(2).lower(), match.group(3)
        if tag in {"br", "hr", "img"} or attrs.rstrip().endswith("/"):
            continue
        if closing:
            if stack and stack[-1] == tag:
                stack.pop()
            else:
                return False
        else:
            stack.append(tag)
    return not stack


def _split_key_value(line: str) -> tuple[str, str] | None:
    """Split a balanced HTML line like `👤 نام: <b>Ali</b>` into `(key, value)`."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("•", "-", "*", "⚠️", "⚠", "💡", "ℹ️", "ℹ", "📌", "❗️", "❌")):
        return None
    if re.match(r"^\d+[\.)️⃣]\s", stripped):
        return None

    tag_stack: list[str] = []
    pos = 0
    for token in _TOKEN_RE.findall(stripped):
        if token.startswith("<"):
            if token.startswith("</"):
                tag_name = token[2:].split()[0].rstrip(">").lower()
                if tag_stack and tag_stack[-1] == tag_name:
                    tag_stack.pop()
            elif not token.rstrip().endswith("/>"):
                tag_name = token[1:].split()[0].rstrip(">").lower()
                if tag_name not in {"br", "hr", "img"}:
                    tag_stack.append(tag_name)
            pos += len(token)
            continue

        if not all(t in {"b", "strong", "i", "em", "u", "s", "span"} for t in tag_stack):
            pos += len(token)
            continue

        for idx, ch in enumerate(token):
            if ch not in {":", "："}:
                continue
            abs_idx = pos + idx
            before = stripped[:abs_idx]
            after = stripped[abs_idx + 1 :]
            if after.startswith("//"):
                continue
            plain_before = _strip_tags(before)
            if _URL_SCHEME_BEFORE_RE.search(plain_before):
                continue
            if not after.strip():
                continue
            if not (after[0].isspace() or after[0] == "<"):
                continue
            clean_key = before.strip()
            clean_val = after.strip()
            if clean_val.startswith("</b>") and "<b>" in clean_key and "</b>" not in clean_key:
                clean_key += "</b>"
                clean_val = clean_val[4:].strip()
            if not (_tags_balanced(clean_key) and _tags_balanced(clean_val)):
                continue
            plain_key = _strip_tags(clean_key)
            plain_val = _strip_tags(clean_val)
            if not plain_key or not plain_val or len(plain_key) > 48:
                continue
            return clean_key, clean_val
        pos += len(token)
    return None


def _is_heading_candidate(line: str, *, allow_colon: bool = False) -> str | None:
    """Return heading inner HTML if `line` is a standalone bold heading."""
    s = line.strip()
    if not s or "<a " in s.lower() or "<code>" in s.lower():
        return None
    match = _BOLD_LINE_RE.match(s)
    if not match:
        return None
    prefix = (match.group("prefix") or "").strip()
    title = match.group("title").strip()
    plain = _strip_tags(title)
    if not plain or len(plain) > 80:
        return None
    if plain.endswith((".", "؟", "!", "?")) and not allow_colon:
        return None
    if not allow_colon and plain.endswith(":"):
        return None
    return f"{prefix} {title}".strip() if prefix else title


def _is_callout_paragraph(lines: list[str]) -> bool:
    joined = "\n".join(lines).strip()
    plain = _strip_tags(joined)
    if not plain:
        return False
    if any(plain.startswith(p) for p in _CALLOUT_PREFIXES):
        return True
    if len(lines) <= 2 and len(plain) <= 140 and ("👇" in joined or joined.startswith("<i>") and joined.endswith("</i>")):
        return True
    return False


def _render_chunk(lines: list[str], *, allow_first_h2: bool) -> tuple[list[str], bool]:
    """Convert non-empty paragraph lines into Rich HTML blocks. Returns (blocks, used_h2)."""
    blocks: list[str] = []
    used_h2 = False
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        if line.startswith("__RICH_PROTECTED_") and line.endswith("__"):
            blocks.append(line)
            i += 1
            continue

        if _DIVIDER_RE.match(_strip_tags(line)):
            blocks.append("<hr/>")
            i += 1
            continue

        kv_rows: list[tuple[str, str]] = []
        j = i
        while j < n:
            kv = _split_key_value(lines[j])
            if kv is None:
                break
            kv_rows.append(kv)
            j += 1
        if len(kv_rows) >= 2:
            rows_html = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in kv_rows)
            blocks.append(f"<table>{rows_html}</table>")
            i = j
            continue

        bullet_items: list[str] = []
        j = i
        while j < n:
            bm = _BULLET_RE.match(lines[j])
            if not bm:
                break
            bullet_items.append(bm.group("body").strip())
            j += 1
        if len(bullet_items) >= 2:
            items_html = "".join(f"<li>{item}</li>" for item in bullet_items)
            blocks.append(f"<ul>{items_html}</ul>")
            i = j
            continue

        heading = _is_heading_candidate(line, allow_colon=False)
        if heading and allow_first_h2 and not used_h2 and i == 0:
            blocks.append(f"<h2>{heading}</h2>")
            used_h2 = True
            i += 1
            continue

        subheading = _is_heading_candidate(line, allow_colon=True)
        if subheading and i + 1 < n and _split_key_value(lines[i + 1]) is not None:
            blocks.append(f"<h3>{subheading.rstrip(':').strip()}</h3>")
            i += 1
            continue

        para_lines: list[str] = [line]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if not nxt:
                break
            if nxt.startswith("__RICH_PROTECTED_") and nxt.endswith("__"):
                break
            if _DIVIDER_RE.match(_strip_tags(nxt)):
                break
            if i + 1 < n and _split_key_value(nxt) is not None and _split_key_value(lines[i + 1]) is not None:
                break
            if i + 1 < n and _BULLET_RE.match(nxt) and _BULLET_RE.match(lines[i + 1]):
                break
            if i + 1 < n and _is_heading_candidate(nxt, allow_colon=True) and _split_key_value(lines[i + 1]) is not None:
                break
            para_lines.append(nxt)
            i += 1

        joined = "<br/>".join(para_lines)
        if _is_callout_paragraph(para_lines):
            blocks.append(f"<blockquote>{joined}</blockquote>")
        else:
            blocks.append(f"<p>{joined}</p>")

    return blocks, used_h2


def html_to_rich_html(text: str) -> str | None:
    """Transform Telegram HTML into structured Rich HTML, or return None if plain text suffices."""
    if not text or not text.strip():
        return None
    stripped = text.strip()
    if len(stripped) > 30000:
        return None

    has_explicit_rich = bool(_RICH_TAG_RE.search(stripped))
    protected: dict[str, str] = {}

    def _stash(match: re.Match[str]) -> str:
        token = f"__RICH_PROTECTED_{len(protected)}__"
        protected[token] = match.group(1).strip()
        return f"\n\n{token}\n\n"

    stashed = _PROTECTED_RE.sub(_stash, stripped)

    raw_lines = stashed.splitlines()
    chunks: list[list[str]] = []
    current: list[str] = []
    for raw in raw_lines:
        if not raw.strip() and (not current or _tags_balanced("\n".join(current))):
            if current:
                chunks.append(current)
                current = []
        else:
            current.append(raw)
    if current:
        chunks.append(current)

    all_blocks: list[str] = []
    used_h2 = False
    for idx, chunk in enumerate(chunks):
        non_empty = [ln for ln in chunk if ln.strip()]
        if not non_empty:
            continue
        rendered, chunk_used_h2 = _render_chunk(non_empty, allow_first_h2=(idx == 0 and not used_h2))
        if chunk_used_h2:
            used_h2 = True
        all_blocks.extend(rendered)

    if not all_blocks:
        return None

    restored_blocks: list[str] = []
    for blk in all_blocks:
        for token, original in protected.items():
            if token in blk:
                blk = blk.replace(token, original)
        restored_blocks.append(blk)

    rich_html = "".join(restored_blocks)
    if not has_explicit_rich and not any(
        tag in rich_html.lower()
        for tag in ("<table>", "<ul>", "<ol>", "<hr/>", "<blockquote>", "<pre>", "<h3>", "<h4>", "<h5>", "<h6>")
    ):
        if not (used_h2 and len(restored_blocks) >= 3):
            return None

    return rich_html


# ================================================================ HTML -> native Rich blocks


def _collapse_rich_text(nodes: list[Any]) -> Any:
    """Simplify a list of RichText nodes into a string or compact list for Telegram Bot API."""
    cleaned = [n for n in nodes if n != ""]
    if not cleaned:
        return ""
    merged: list[Any] = []
    for node in cleaned:
        if isinstance(node, str) and merged and isinstance(merged[-1], str):
            merged[-1] += node
        else:
            merged.append(node)
    if len(merged) == 1:
        return merged[0]
    return merged


def _wrap_inline(tag: str, attrs: dict[str, str | None], inner: Any) -> Any:
    if inner == "":
        return ""
    if tag in {"b", "strong"}:
        return RichTextBold(text=inner)
    if tag in {"i", "em"}:
        return RichTextItalic(text=inner)
    if tag == "u":
        return RichTextUnderline(text=inner)
    if tag in {"s", "del", "strike"}:
        return RichTextStrikethrough(text=inner)
    if tag == "code":
        return RichTextCode(text=inner)
    if tag == "tg-spoiler":
        return RichTextSpoiler(text=inner)
    if tag == "a":
        url = (attrs.get("href") or "").strip()
        return RichTextUrl(text=inner, url=url) if url else inner
    if tag == "tg-emoji":
        cid = (attrs.get("emoji-id") or "").strip()
        alt = _rich_text_to_plain(inner) or "✨"
        return RichTextCustomEmoji(custom_emoji_id=cid, alternative_text=alt) if cid else alt
    return inner


class _RichHtmlParser(HTMLParser):
    """Parses Rich HTML fragments into native Telegram `InputRichBlock*` objects."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[Any] = []
        self._inline_stack: list[tuple[str, dict[str, str | None], list[Any]]] = [("root", {}, [])]
        self._block_kind: str | None = None
        self._heading_size: int = 2
        self._in_pre: bool = False
        self._pre_buf: list[str] = []
        self._list_items: list[InputRichBlockListItem] | None = None
        self._table_rows: list[list[RichBlockTableCell]] | None = None
        self._current_row: list[RichBlockTableCell] | None = None
        self._cell_is_header: bool = False
        self._in_cell: bool = False

    def _emit_inline(self, item: Any) -> None:
        self._inline_stack[-1][2].append(item)

    def _drain_inline(self) -> Any:
        nodes = list(self._inline_stack[-1][2])
        self._inline_stack[-1][2].clear()
        return _collapse_rich_text(nodes)

    def _flush_inline_frames_if_unclosed(self) -> Any:
        while len(self._inline_stack) > 1:
            tag, attrs, nodes = self._inline_stack.pop()
            wrapped = _wrap_inline(tag, attrs, _collapse_rich_text(nodes))
            if wrapped != "":
                self._emit_inline(wrapped)
        return self._drain_inline()

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs = dict(attrs_list)

        if self._in_pre:
            if tag == "code":
                return
            if tag == "br":
                self._pre_buf.append("\n")
            return

        if tag == "br":
            self._emit_inline("\n")
            return

        if tag == "hr":
            self._flush_current_text_block()
            self.blocks.append(InputRichBlockDivider())
            return

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush_current_text_block()
            self._block_kind = "heading"
            self._heading_size = int(tag[1])
            return

        if tag == "p":
            self._flush_current_text_block()
            self._block_kind = "paragraph"
            return

        if tag == "blockquote":
            self._flush_current_text_block()
            self._block_kind = "blockquote"
            return

        if tag == "pre":
            self._flush_current_text_block()
            self._in_pre = True
            self._pre_buf = []
            return

        if tag in {"ul", "ol"}:
            self._flush_current_text_block()
            self._list_items = []
            return

        if tag == "li":
            self._drain_inline()
            self._block_kind = "li"
            return

        if tag == "table":
            self._flush_current_text_block()
            self._table_rows = []
            return

        if tag == "tr" and self._table_rows is not None:
            self._current_row = []
            return

        if tag in {"td", "th"} and self._current_row is not None:
            self._flush_inline_frames_if_unclosed()
            self._cell_is_header = tag == "th"
            self._in_cell = True
            return

        if tag in {"b", "strong", "i", "em", "u", "s", "del", "strike", "code", "a", "tg-emoji", "tg-spoiler"}:
            self._inline_stack.append((tag, attrs, []))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if self._in_pre:
            if tag == "pre":
                text = unescape("".join(self._pre_buf)).strip("\n")
                if text:
                    self.blocks.append(InputRichBlockPreformatted(text=text))
                self._in_pre = False
                self._pre_buf = []
            return

        if tag in {"b", "strong", "i", "em", "u", "s", "del", "strike", "code", "a", "tg-emoji", "tg-spoiler"}:
            for idx in range(len(self._inline_stack) - 1, 0, -1):
                if self._inline_stack[idx][0] == tag:
                    while len(self._inline_stack) - 1 >= idx:
                        popped_tag, attrs, nodes = self._inline_stack.pop()
                        wrapped = _wrap_inline(popped_tag, attrs, _collapse_rich_text(nodes))
                        if wrapped != "":
                            self._emit_inline(wrapped)
                    break
            return

        if tag in {"td", "th"} and self._current_row is not None and self._in_cell:
            cell_text = self._flush_inline_frames_if_unclosed()
            # Add balanced non-breaking padding inside table cells so Telegram sizes bordered tables
            # proportionally to the inline keyboard underneath (`.strip()` removes NBSP in plain previews).
            pad = "\u00a0\u00a0"
            if cell_text == "":
                padded: Any = pad
            elif isinstance(cell_text, str):
                padded = f"{pad}{cell_text}{pad}"
            elif isinstance(cell_text, list):
                padded = [pad, *cell_text, pad]
            else:
                padded = [pad, cell_text, pad]
            self._current_row.append(
                RichBlockTableCell(
                    align="center",
                    valign="middle",
                    text=padded,
                    is_header=True if self._cell_is_header else None,
                )
            )
            self._in_cell = False
            self._cell_is_header = False
            return

        if tag == "tr" and self._table_rows is not None and self._current_row is not None:
            if self._current_row:
                self._table_rows.append(self._current_row)
            self._current_row = None
            return

        if tag == "table" and self._table_rows is not None:
            if self._table_rows:
                max_cols = max(len(r) for r in self._table_rows)
                for row in self._table_rows:
                    while len(row) < max_cols:
                        row.append(RichBlockTableCell(align="center", valign="middle", text=" "))
                self.blocks.append(
                    InputRichBlockTable(
                        cells=self._table_rows,
                        is_bordered=True,
                        is_striped=True,
                        is_compact=False,
                    )
                )
            self._table_rows = None
            return

        if tag == "li" and self._list_items is not None:
            item_text = self._flush_inline_frames_if_unclosed()
            if item_text != "":
                self._list_items.append(
                    InputRichBlockListItem(blocks=[InputRichBlockParagraph(text=item_text)])
                )
            self._block_kind = None
            return

        if tag in {"ul", "ol"} and self._list_items is not None:
            if self._list_items:
                self.blocks.append(InputRichBlockList(items=self._list_items))
            self._list_items = None
            return

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "blockquote"}:
            self._flush_current_text_block()

    def handle_data(self, data: str) -> None:
        if self._in_pre:
            self._pre_buf.append(data)
            return
        text = unescape(data)
        if text:
            self._emit_inline(text)

    def handle_entityref(self, name: str) -> None:
        ch = unescape(f"&{name};")
        if self._in_pre:
            self._pre_buf.append(ch)
        else:
            self._emit_inline(ch)

    def handle_charref(self, name: str) -> None:
        ch = unescape(f"&#{name};")
        if self._in_pre:
            self._pre_buf.append(ch)
        else:
            self._emit_inline(ch)

    def _flush_current_text_block(self) -> None:
        content = self._flush_inline_frames_if_unclosed()
        kind = self._block_kind
        self._block_kind = None
        if content == "" or (isinstance(content, str) and not content.strip()):
            return
        if kind == "heading":
            self.blocks.append(InputRichBlockSectionHeading(text=content, size=self._heading_size))
        elif kind == "blockquote":
            self.blocks.append(InputRichBlockBlockQuotation(blocks=[InputRichBlockParagraph(text=content)]))
        else:
            self.blocks.append(InputRichBlockParagraph(text=content))


def rich_html_to_blocks(rich_html: str) -> list[Any]:
    """Convert Rich HTML into Telegram Bot API `InputRichBlock*` objects."""
    parser = _RichHtmlParser()
    parser.feed(rich_html)
    parser.close()
    parser._flush_current_text_block()
    return parser.blocks


def build_rich_message(html: str, *, is_rtl: bool = True) -> InputRichMessage:
    """Build an InputRichMessage using native blocks (bordered & striped tables) with HTML fallback."""
    try:
        blocks = rich_html_to_blocks(html)
    except Exception:
        blocks = []
    if blocks:
        return InputRichMessage(blocks=blocks, is_rtl=is_rtl)
    return InputRichMessage(html=html, is_rtl=is_rtl)


# ================================================================ Previews & custom emoji extraction


def _rich_text_to_plain(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_rich_text_to_plain(item) for item in node)
    if isinstance(node, RichTextCustomEmoji):
        return node.alternative_text
    if hasattr(node, "text"):
        return _rich_text_to_plain(node.text)
    return ""


def _rich_text_to_html(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return escape(node, quote=False)
    if isinstance(node, list):
        return "".join(_rich_text_to_html(item) for item in node)
    if isinstance(node, RichTextBold):
        return f"<b>{_rich_text_to_html(node.text)}</b>"
    if isinstance(node, RichTextItalic):
        return f"<i>{_rich_text_to_html(node.text)}</i>"
    if isinstance(node, RichTextUnderline):
        return f"<u>{_rich_text_to_html(node.text)}</u>"
    if isinstance(node, RichTextStrikethrough):
        return f"<s>{_rich_text_to_html(node.text)}</s>"
    if isinstance(node, RichTextCode):
        return f"<code>{_rich_text_to_html(node.text)}</code>"
    if isinstance(node, RichTextSpoiler):
        return f"<tg-spoiler>{_rich_text_to_html(node.text)}</tg-spoiler>"
    if isinstance(node, RichTextUrl):
        return f'<a href="{escape(node.url, quote=True)}">{_rich_text_to_html(node.text)}</a>'
    if isinstance(node, RichTextCustomEmoji):
        return f'<tg-emoji emoji-id="{escape(node.custom_emoji_id, quote=True)}">{escape(node.alternative_text, quote=False)}</tg-emoji>'
    if hasattr(node, "text"):
        return _rich_text_to_html(node.text)
    return ""


def _heading_html_to_plain(inner: str) -> str:
    emoji_match = re.match(r"^((?:<tg-emoji\b[^>]*>.*?</tg-emoji>|[^\w\s<>])+)\s+(.+)$", inner.strip(), flags=re.DOTALL)
    if emoji_match:
        return f"{emoji_match.group(1)} <b>{emoji_match.group(2)}</b>\n\n"
    return f"<b>{inner.strip()}</b>\n\n"


def blocks_to_html(blocks: list[Any] | None) -> str:
    """Serialize native InputRichBlock list back into HTML tags for test inspection."""
    if not blocks:
        return ""
    parts: list[str] = []
    for blk in blocks:
        if isinstance(blk, InputRichBlockSectionHeading):
            parts.append(f"<h{blk.size}>{_rich_text_to_html(blk.text)}</h{blk.size}>")
        elif isinstance(blk, InputRichBlockParagraph):
            parts.append(f"<p>{_rich_text_to_html(blk.text)}</p>")
        elif isinstance(blk, InputRichBlockTable):
            rows_s = "".join(
                "<tr>"
                + "".join(
                    f"<{'th' if c.is_header else 'td'}>{_rich_text_to_html(c.text)}</{'th' if c.is_header else 'td'}>"
                    for c in row
                )
                + "</tr>"
                for row in blk.cells
            )
            parts.append(f"<table>{rows_s}</table>")
        elif isinstance(blk, InputRichBlockBlockQuotation):
            inner = "".join(_rich_text_to_html(getattr(b, "text", "")) for b in blk.blocks)
            parts.append(f"<blockquote>{inner}</blockquote>")
        elif isinstance(blk, InputRichBlockPreformatted):
            parts.append(f"<pre>{_rich_text_to_html(blk.text)}</pre>")
        elif isinstance(blk, InputRichBlockList):
            items_s = "".join(
                "<li>" + "".join(_rich_text_to_html(getattr(b, "text", "")) for b in item.blocks) + "</li>"
                for item in blk.items
            )
            parts.append(f"<ul>{items_s}</ul>")
        elif isinstance(blk, InputRichBlockDivider):
            parts.append("<hr/>")
    return "".join(parts)


def blocks_to_plain_preview(blocks: list[Any] | None) -> str:
    """Render native Rich blocks back into readable HTML text for test assertions and logs."""
    if not blocks:
        return ""
    parts: list[str] = []
    for blk in blocks:
        if isinstance(blk, InputRichBlockSectionHeading):
            parts.append(_heading_html_to_plain(_rich_text_to_html(blk.text)))
        elif isinstance(blk, InputRichBlockParagraph):
            parts.append(_rich_text_to_html(blk.text) + "\n\n")
        elif isinstance(blk, InputRichBlockTable):
            lines: list[str] = []
            for row in blk.cells:
                cells = [_rich_text_to_html(c.text).strip() for c in row if _rich_text_to_plain(c.text).strip()]
                if len(cells) >= 2:
                    lines.append(f"{cells[0]}: {' | '.join(cells[1:])}")
                elif cells:
                    lines.append(cells[0])
            if lines:
                parts.append("\n".join(lines) + "\n\n")
        elif isinstance(blk, InputRichBlockBlockQuotation):
            inner = "\n".join(_rich_text_to_html(getattr(b, "text", "")) for b in blk.blocks)
            parts.append(inner + "\n\n")
        elif isinstance(blk, InputRichBlockPreformatted):
            parts.append(f"<pre>{_rich_text_to_html(blk.text)}</pre>\n\n")
        elif isinstance(blk, InputRichBlockList):
            for item in blk.items:
                parts.append("• " + "".join(_rich_text_to_html(getattr(b, "text", "")) for b in item.blocks) + "\n")
            parts.append("\n")
        elif isinstance(blk, InputRichBlockDivider):
            parts.append("━━━━━━━━━━━━\n")
    return "".join(parts).strip()


def _heading_to_plain(match: re.Match[str]) -> str:
    return _heading_html_to_plain(match.group(1))


def rich_html_to_plain_preview(rich: InputRichMessage | None) -> str:
    """Render an InputRichMessage (blocks or HTML) into readable HTML text for logs and tests."""
    if rich is None:
        return ""
    if rich.blocks:
        return blocks_to_plain_preview(rich.blocks)
    text = rich.html or rich.markdown or ""
    if not text:
        return ""
    text = re.sub(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", _heading_to_plain, text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<table\b[^>]*>(.*?)</table>", lambda m: _table_to_lines(m.group(1)), text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<blockquote\b[^>]*>(.*?)</blockquote>", r"\1\n\n", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<ul\b[^>]*>(.*?)</ul>", r"\1\n", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<ol\b[^>]*>(.*?)</ol>", r"\1\n", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<li\b[^>]*>(.*?)</li>", r"• \1\n", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<hr\b[^>]*>", "\n━━━━━━━━━━━━\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\b[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<p\b[^>]*>(.*?)</p>", r"\1\n\n", text, flags=re.DOTALL | re.IGNORECASE)
    return text.strip()


def rich_message_to_html(rich: InputRichMessage | None) -> str:
    """Return HTML string from InputRichMessage regardless of whether blocks or html was used."""
    if rich is None:
        return ""
    if rich.html:
        return rich.html
    if rich.blocks:
        return blocks_to_html(rich.blocks)
    return rich.markdown or ""


def _table_to_lines(inner: str) -> str:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", inner, flags=re.DOTALL | re.IGNORECASE)
    lines: list[str] = []
    for row in rows:
        cells = [c.strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.DOTALL | re.IGNORECASE)]
        if len(cells) >= 2:
            lines.append(f"{cells[0]}: {' | '.join(cells[1:])}")
        elif cells:
            lines.append(cells[0])
    return ("\n".join(lines) + "\n\n") if lines else ""


def _collect_custom_ids_from_text(node: Any, out: set[str]) -> None:
    if node is None or isinstance(node, str):
        return
    if isinstance(node, list):
        for item in node:
            _collect_custom_ids_from_text(item, out)
        return
    if isinstance(node, RichTextCustomEmoji):
        out.add(str(node.custom_emoji_id))
        return
    if hasattr(node, "text"):
        _collect_custom_ids_from_text(node.text, out)


def used_custom_ids_in_rich(rich: InputRichMessage | None) -> set[str]:
    """Extract custom emoji IDs referenced inside an InputRichMessage (html or blocks)."""
    if rich is None:
        return set()
    ids: set[str] = set()
    if rich.html:
        ids.update(_EMOJI_ID_RE.findall(rich.html))
    if rich.blocks:
        for blk in rich.blocks:
            if isinstance(blk, InputRichBlockTable):
                for row in blk.cells:
                    for cell in row:
                        _collect_custom_ids_from_text(cell.text, ids)
            elif isinstance(blk, InputRichBlockBlockQuotation):
                for sub in blk.blocks:
                    _collect_custom_ids_from_text(getattr(sub, "text", None), ids)
            elif isinstance(blk, InputRichBlockList):
                for item in blk.items:
                    for sub in item.blocks:
                        _collect_custom_ids_from_text(getattr(sub, "text", None), ids)
            elif hasattr(blk, "text"):
                _collect_custom_ids_from_text(blk.text, ids)
    return ids


def kv_table(rows: list[tuple[str, str]]) -> str:
    """Build a native 2-column table directly from `(label, value)` pairs."""
    if not rows:
        return ""
    body = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows)
    return f"<table>{body}</table>"


def grid_table(headers: list[str], rows: list[list[str]]) -> str:
    """Build a multi-column table with header row (`<th>`) + data rows (`<td>`)."""
    head = "<tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr>"
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table>{head}{body}</table>"


def heading(text: str, level: int = 2) -> str:
    lvl = min(6, max(1, level))
    return f"<h{lvl}>{text}</h{lvl}>"


def quote(text: str, *, expandable: bool = False) -> str:
    attr = " expandable" if expandable else ""
    return f"<blockquote{attr}>{text}</blockquote>"


def safe_inline(text: str) -> str:
    return escape(str(text), quote=False)
