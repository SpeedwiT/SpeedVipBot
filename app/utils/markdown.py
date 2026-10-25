"""Markdown (as written by language models) -> Telegram HTML, plus safe splitting for long answers.

`md_to_html()` only emits tags Telegram accepts (<b>, <i>, <s>, <code>, <pre>, <a>, <blockquote>) and
escapes everything else, so its output is always safe to send with parse_mode=HTML. Inline markup never
spans lines, so tags are always properly nested. `strip_markdown()` is the plain-text fallback used
when Telegram still rejects a message.
"""

from __future__ import annotations

import html
import re

# Telegram allows 4096 characters per message (after entity parsing); stay well below it.
MESSAGE_LIMIT = 3500

_FENCE_RE = re.compile(r"```([\w+-]*)[ \t]*\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(((?:https?://|tg://)[^)\s]+)\)")
_BOLD_RE = re.compile(r"\*\*(?=\S)([^\n]+?)(?<=\S)\*\*")
_BOLD_UNDERSCORE_RE = re.compile(r"(?<!\w)__(?=\S)([^\n]+?)(?<=\S)__(?!\w)")
_ITALIC_RE = re.compile(r"(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![*\w])")
_STRIKE_RE = re.compile(r"~~(?=\S)([^\n]+?)(?<=\S)~~")
_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_BULLET_RE = re.compile(r"^([ \t]*)[-*+][ \t]+", re.MULTILINE)
_HR_RE = re.compile(r"^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$", re.MULTILINE)
_TABLE_SEPARATOR_RE = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$")
_QUOTE_RE = re.compile(r"^&gt;[ \t]?", re.MULTILINE)

_PLACEHOLDER = "\x00{}\x00"
_PLACEHOLDER_RE = re.compile("\x00(\\d+)\x00")


def escape(text: str) -> str:
    """Escape text for Telegram's HTML parse mode."""
    return html.escape(text, quote=False)


def _tables_to_lines(text: str) -> str:
    """Markdown tables are not supported by Telegram: turn every row into a `a • b • c` line."""
    out: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if _TABLE_SEPARATOR_RE.match(stripped) and "|" in stripped:
            continue
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            out.append(" • ".join(cell for cell in cells if cell))
            continue
        out.append(line)
    return "\n".join(out)


def _blockquotes(text: str) -> str:
    """Wrap runs of (already escaped) `> ` lines into <blockquote>."""
    lines = text.split("\n")
    out: list[str] = []
    quote: list[str] = []

    def flush() -> None:
        if quote:
            out.append("<blockquote>" + "\n".join(quote) + "</blockquote>")
            quote.clear()

    for line in lines:
        if line.startswith("&gt;"):
            quote.append(_QUOTE_RE.sub("", line, count=1))
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


def md_to_html(text: str) -> str:
    """Convert a practical subset of Markdown to Telegram-compatible HTML.

    Everything that is not recognised Markdown is escaped, so the result is always safe to send
    with parse_mode=HTML (unbalanced markup simply stays as literal characters).
    """
    stash: list[str] = []

    def keep(fragment: str) -> str:
        stash.append(fragment)
        return _PLACEHOLDER.format(len(stash) - 1)

    def fence(match: re.Match[str]) -> str:
        lang, code = match.group(1), match.group(2).rstrip("\n")
        attr = f' class="language-{lang}"' if lang else ""
        return keep(f"<pre><code{attr}>{escape(code)}</code></pre>")

    text = (text or "").replace("\x00", "").replace("\r\n", "\n")
    text = _FENCE_RE.sub(fence, text)
    text = _INLINE_CODE_RE.sub(lambda m: keep(f"<code>{escape(m.group(1))}</code>"), text)
    text = _LINK_RE.sub(
        lambda m: keep(f'<a href="{html.escape(m.group(2), quote=True)}">{escape(m.group(1))}</a>'), text
    )
    text = _tables_to_lines(text)

    text = escape(text)
    text = _HR_RE.sub("", text)
    text = _HEADING_RE.sub(lambda m: f"<b>{m.group(1)}</b>", text)
    text = _BULLET_RE.sub(lambda m: f"{m.group(1)}• ", text)
    text = _BOLD_RE.sub(lambda m: f"<b>{m.group(1)}</b>", text)
    text = _BOLD_UNDERSCORE_RE.sub(lambda m: f"<b>{m.group(1)}</b>", text)
    text = _STRIKE_RE.sub(lambda m: f"<s>{m.group(1)}</s>", text)
    text = _ITALIC_RE.sub(lambda m: f"<i>{m.group(1)}</i>", text)
    text = _blockquotes(text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # Placeholders can nest (a link stashed after its text was), so restore until stable.
    for _ in range(5):
        if not _PLACEHOLDER_RE.search(text):
            break
        text = _PLACEHOLDER_RE.sub(lambda m: stash[int(m.group(1))], text)
    return text


def strip_markdown(text: str) -> str:
    """Plain-text fallback used when Telegram rejects the generated HTML."""
    text = (text or "").replace("\x00", "")
    text = _FENCE_RE.sub(lambda m: m.group(2).rstrip("\n"), text)
    text = _INLINE_CODE_RE.sub(lambda m: m.group(1), text)
    text = _LINK_RE.sub(lambda m: f"{m.group(1)} ({m.group(2)})", text)
    text = _tables_to_lines(text)
    text = _BOLD_RE.sub(lambda m: m.group(1), text)
    text = _BOLD_UNDERSCORE_RE.sub(lambda m: m.group(1), text)
    text = _STRIKE_RE.sub(lambda m: m.group(1), text)
    text = _ITALIC_RE.sub(lambda m: m.group(1), text)
    text = _HEADING_RE.sub(lambda m: m.group(1), text)
    text = _HR_RE.sub("", text)
    text = _BULLET_RE.sub(lambda m: f"{m.group(1)}• ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _hard_split(line: str, limit: int) -> list[str]:
    return [line[i : i + limit] for i in range(0, len(line), limit)] or [""]


def split_text(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Split Markdown into chunks of at most `limit` characters.

    Splits on line boundaries (hard-splitting only lines longer than a chunk). A code fence cut by
    a split is closed at the end of one chunk and reopened at the start of the next, so each chunk
    renders on its own.
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else []

    budget = limit - 30  # room for re-opening (```lang) and closing (```) a cut code fence
    pieces: list[str] = []
    for line in text.split("\n"):
        pieces.extend(_hard_split(line, budget) if len(line) > budget else [line])

    chunks: list[str] = []
    current: list[str] = []
    size = 0
    in_fence = False
    fence_open = "```"

    def flush() -> None:
        nonlocal current, size
        body = "\n".join(current).strip("\n")
        if in_fence:
            body += "\n```"
        if body.strip():
            chunks.append(body)
        current = [fence_open] if in_fence else []
        size = len(fence_open) + 1 if in_fence else 0

    for line in pieces:
        if size + len(line) + 1 > budget and current and current != [fence_open]:
            flush()
        current.append(line)
        size += len(line) + 1
        if line.count("```") % 2 == 1:
            in_fence = not in_fence
            if in_fence:
                lang = line.strip()[3:] if line.strip().startswith("```") else ""
                fence_open = "```" + re.sub(r"[^\w+-]", "", lang)[:16]
    if current:
        body = "\n".join(current).strip("\n")
        if body.strip() and body.strip() != fence_open:
            chunks.append(body)
    return chunks


def truncate(text: str, limit: int) -> str:
    """Shorten plain text for previews (adds an ellipsis)."""
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


__all__ = ["MESSAGE_LIMIT", "escape", "md_to_html", "split_text", "strip_markdown", "truncate"]
