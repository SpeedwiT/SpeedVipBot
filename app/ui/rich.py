"""Telegram Bot API Rich Message (`sendRichMessage` / `InputRichMessage`) helpers.

Converts existing SpeedVipBot HTML screens into structured Rich HTML:
- Leading title lines (`EMOJI <b>Title</b>`) -> `<h2>...</h2>`
- Standalone subheadings (bold headings or `Label:` section headers) -> `<h3>...</h3>`
- Two or more consecutive `Key: Value` lines -> 2-column `<table><tr><td>...</td><td>...</td></tr></table>`
- Divider lines (`━━━━━`, `-----`) -> `<hr/>`
- Bullet lists (`• item`) -> `<ul><li>...</li></ul>`
- Warnings, tips, notes and selection prompts (`⚠️`, `💡`, `ℹ️`, `📌`, `👇`) -> `<blockquote>...</blockquote>`

`<pre>...</pre>`, existing `<blockquote>...</blockquote>` and explicit `<table>...</table>`
blocks are preserved verbatim. Plain short status alerts stay plain messages so one-line
feedback stays lightweight.
"""

from __future__ import annotations

import re
from html import escape, unescape

from aiogram.types import InputRichMessage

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
    """Split a balanced HTML line like `👤 نام: <b>Ali</b>` into `(key, value)`.

    Avoids splitting URLs (`https://...`), timestamps (`12:30`), `<code>`/`<a>` contents,
    long narrative sentences, or lines without an explicit value after `:`.
    """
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

        # Never split inside <a>, <code>, <tg-emoji>, etc. (only allow top-level or <b>/<i>/<u>/<span>).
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
            # Require whitespace or formatting tag directly after ':' so times like 12:30 don't match.
            if not (after[0].isspace() or after[0] == "<"):
                continue
            # Allow colon inside `<b>Label:</b> value` by stripping broken boundary tags cleanly.
            clean_key = before.strip()
            clean_val = after.strip()
            # If the split happened right inside `<b>Label:</b> val`, unwrap trailing/leading unmatched </b> or <b>.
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
    # Single/short trailing instruction line ending with pointing down emoji.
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

        # Already protected placeholder restored verbatim
        if line.startswith("__RICH_PROTECTED_") and line.endswith("__"):
            blocks.append(line)
            i += 1
            continue

        if _DIVIDER_RE.match(_strip_tags(line)):
            blocks.append("<hr/>")
            i += 1
            continue

        # Detect consecutive Key: Value table rows (at least 2 rows -> native table)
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

        # Consecutive bullet items (at least 2 -> <ul><li>...</li></ul>)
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

        # Leading heading line
        heading = _is_heading_candidate(line, allow_colon=False)
        if heading and allow_first_h2 and not used_h2 and i == 0:
            blocks.append(f"<h2>{heading}</h2>")
            used_h2 = True
            i += 1
            continue

        # Subheading right before a table/list/other content
        subheading = _is_heading_candidate(line, allow_colon=True)
        if subheading and i + 1 < n and _split_key_value(lines[i + 1]) is not None:
            blocks.append(f"<h3>{subheading.rstrip(':').strip()}</h3>")
            i += 1
            continue

        # Gather contiguous plain text lines until next divider / >=2 kv / >=2 bullets / subheading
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
            # Stop before a 2+ row KV block
            if i + 1 < n and _split_key_value(nxt) is not None and _split_key_value(lines[i + 1]) is not None:
                break
            # Stop before a 2+ item bullet list
            if i + 1 < n and _BULLET_RE.match(nxt) and _BULLET_RE.match(lines[i + 1]):
                break
            # Stop before a subheading followed by a KV block
            if i + 1 < n and _is_heading_candidate(nxt, allow_colon=True) and _split_key_value(lines[i + 1]) is not None:
                break
            para_lines.append(nxt)
            i += 1

        # If paragraph lines have unclosed HTML tags and more lines follow right after a break,
        # keep things safe by wrapping cleanly.
        joined = "<br/>".join(para_lines)
        if _is_callout_paragraph(para_lines):
            blocks.append(f"<blockquote>{joined}</blockquote>")
        else:
            blocks.append(f"<p>{joined}</p>")

    return blocks, used_h2


def html_to_rich_html(text: str) -> str | None:
    """Transform Telegram HTML into structured Rich HTML, or return None if plain text suffices.

    Returns a Rich HTML string when the message has structural richness (explicit rich tags,
    Key:Value tables, bullet lists, dividers, blockquotes, or multi-block titled screens).
    Returns None for simple short single-line or unstructured notifications/prompts so they stay
    as classic lightweight Telegram bubbles.
    """
    if not text or not text.strip():
        return None
    stripped = text.strip()
    if len(stripped) > 30000:
        return None

    # Already rich HTML from a screen that explicitly authored <h2>/<table>/<hr>/<ul>/<ol>
    has_explicit_rich = bool(_RICH_TAG_RE.search(stripped))

    # Protect <pre>, <blockquote>, <table>, <details> blocks before line splitting
    protected: dict[str, str] = {}

    def _stash(match: re.Match[str]) -> str:
        token = f"__RICH_PROTECTED_{len(protected)}__"
        protected[token] = match.group(1).strip()
        return f"\n\n{token}\n\n"

    stashed = _PROTECTED_RE.sub(_stash, stripped)

    # Split into blank-line chunks while keeping multi-line open HTML tags inside one chunk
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
        # Allow multi-section screens (3+ distinct blocks) while keeping tiny 2-block
        # status confirmations or ping messages as classic bubbles.
        if not (used_h2 and len(restored_blocks) >= 3):
            return None

    return rich_html


def build_rich_message(html: str, *, is_rtl: bool = True) -> InputRichMessage:
    """Wrap converted Rich HTML in an aiogram InputRichMessage."""
    return InputRichMessage(html=html, is_rtl=is_rtl)


def _heading_to_plain(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    emoji_match = re.match(r"^((?:<tg-emoji\b[^>]*>.*?</tg-emoji>|[^\w\s<>])+)\s+(.+)$", inner, flags=re.DOTALL)
    if emoji_match:
        return f"{emoji_match.group(1)} <b>{emoji_match.group(2)}</b>\n\n"
    return f"<b>{inner}</b>\n\n"


def rich_html_to_plain_preview(rich: InputRichMessage | None) -> str:
    """Render an InputRichMessage back into readable HTML text for logs and test previews."""
    if rich is None:
        return ""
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


def used_custom_ids_in_rich(rich: InputRichMessage | None) -> set[str]:
    """Extract custom emoji IDs referenced inside an InputRichMessage."""
    if rich is None or not rich.html:
        return set()
    return set(_EMOJI_ID_RE.findall(rich.html))


def kv_table(rows: list[tuple[str, str]]) -> str:
    """Build a native 2-column table directly from `(label, value)` pairs."""
    if not rows:
        return ""
    body = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows)
    return f"<table>{body}</table>"


def heading(text: str, level: int = 2) -> str:
    lvl = min(6, max(1, level))
    return f"<h{lvl}>{text}</h{lvl}>"


def quote(text: str, *, expandable: bool = False) -> str:
    attr = " expandable" if expandable else ""
    return f"<blockquote{attr}>{text}</blockquote>"


def safe_inline(text: str) -> str:
    return escape(str(text), quote=False)
