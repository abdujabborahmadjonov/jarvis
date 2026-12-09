"""Make the model's Markdown look right in Telegram.

- md_to_html: Markdown -> the small HTML subset Telegram accepts (b, i, s, code, pre, a, blockquote).
  Returns None if the result isn't safely balanced, so the caller can fall back to plain text.
- split_markdown: split long replies at paragraph / code-block boundaries, never mid-word.
- caption: short, single-paragraph plain-text caption trimmed to Telegram's limit.
- md_to_plain: readable plain text (for TTS or anywhere formatting can't render).

Pure functions, no Telegram imports, so they are easy to test.
"""

from __future__ import annotations

import html
import re

_FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w+#.-]*)[^`]*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

_INLINE_CODE = re.compile(r"(`+)(.+?)\1")
_LINK = re.compile(r"\[([^\]\n]+)\]\(\s*((?:https?://|mailto:|tg://)[^\s)]+)\s*\)")
_BARE_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"]*[^\s<>\".,;:!?)\]'*_]")
_BOLD_ITALIC = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_BOLD_U = re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_ITALIC = re.compile(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])")
_ITALIC_U = re.compile(r"(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])")
_SLOT = re.compile(r"\x00(\d+)\x00")
_TAG = re.compile(r"<(/?)(b|i|s|code|pre|a|blockquote)\b[^>]*>")


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _inline(text: str) -> str:
    """Escape one line and turn inline Markdown into Telegram HTML."""
    slots: list[str] = []

    def keep(fragment: str) -> str:
        slots.append(fragment)
        return f"\x00{len(slots) - 1}\x00"

    text = text.replace("\x00", "")
    # Protect code, links and bare URLs first so their contents aren't formatted.
    text = _INLINE_CODE.sub(lambda m: keep(f"<code>{_esc(m.group(2))}</code>"), text)
    text = _LINK.sub(lambda m: keep(
        f'<a href="{html.escape(m.group(2), quote=True)}">{_esc(m.group(1))}</a>'), text)
    text = _BARE_URL.sub(lambda m: keep(_esc(m.group(0))), text)
    text = _esc(text)
    text = _BOLD_ITALIC.sub(r"<b><i>\1</i></b>", text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _BOLD_U.sub(r"<b>\1</b>", text)
    text = _STRIKE.sub(r"<s>\1</s>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    text = _ITALIC_U.sub(r"<i>\1</i>", text)
    return _SLOT.sub(lambda m: slots[int(m.group(1))], text)


def _strip_inline(text: str) -> str:
    """Inline Markdown markers removed (for table cells, which render as monospace)."""
    text = _LINK.sub(r"\1", text)
    text = _INLINE_CODE.sub(r"\2", text)
    for pattern in (_BOLD_ITALIC, _BOLD, _BOLD_U, _STRIKE, _ITALIC, _ITALIC_U):
        text = pattern.sub(r"\1", text)
    return text


def _table(rows: list[str]) -> str:
    """A Markdown table as an aligned monospace block (Telegram has no tables)."""
    cells = [[_strip_inline(c.strip()) for c in r.strip().strip("|").split("|")] for r in rows]
    ncols = max(len(r) for r in cells)
    cells = [r + [""] * (ncols - len(r)) for r in cells]
    widths = [max(len(r[i]) for r in cells) for i in range(ncols)]
    lines = [" │ ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in cells]
    lines.insert(1, "─┼─".join("─" * w for w in widths))
    return f"<pre>{_esc(chr(10).join(lines))}</pre>"


def _balanced(markup: str) -> bool:
    stack: list[str] = []
    for m in _TAG.finditer(markup):
        closing, tag = m.group(1), m.group(2)
        if not closing:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def md_to_html(text: str) -> str | None:
    """Convert Markdown to Telegram HTML. None if the output wouldn't parse cleanly."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]

        fence = _FENCE.match(line)
        if fence:
            marker, lang = fence.group(1), fence.group(2)
            body: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(marker[:3]):
                body.append(lines[i])
                i += 1
            i += 1  # closing fence (or end of text, if the model never closed it)
            code = _esc("\n".join(body))
            out.append(f'<pre><code class="language-{_esc(lang)}">{code}</code></pre>' if lang
                       else f"<pre>{code}</pre>")
            continue

        if line.lstrip().startswith("|") and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            rows = [line]
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows))
            continue

        if _QUOTE.match(line):
            quoted = []
            while i < len(lines) and (m := _QUOTE.match(lines[i])):
                quoted.append(_inline(m.group(1)))
                i += 1
            out.append("<blockquote>" + "\n".join(quoted) + "</blockquote>")
            continue

        if m := _HEADING.match(line):
            out.append(f"<b>{_inline(m.group(1))}</b>")
        elif _HR.match(line):
            out.append("──────────")
        elif m := _BULLET.match(line):
            indent = "    " * (len(m.group(1).expandtabs(4)) // 2)
            item = m.group(2)
            if t := _TASK.match(item):
                out.append(f"{indent}{'☑' if t.group(1).strip() else '☐'} {_inline(t.group(2))}")
            else:
                out.append(f"{indent}• {_inline(item)}")
        else:
            out.append(_inline(line))
        i += 1

    result = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return result if _balanced(result) else None


def html_to_plain(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def md_to_plain(text: str) -> str:
    """Markdown with the markers removed: bullets kept, no ** or ``` noise."""
    markup = md_to_html(text)
    return html_to_plain(markup) if markup is not None else text


# -- splitting --------------------------------------------------------------------------


def _blocks(text: str) -> list[str]:
    """Paragraphs and whole fenced code blocks, in order."""
    blocks, cur, marker = [], [], None
    for line in text.split("\n"):
        fence = _FENCE.match(line)
        if marker is None and fence:
            if cur:  # a code block always starts its own block
                blocks.append("\n".join(cur))
                cur = []
            marker = fence.group(1)[:3]
        elif marker is not None and line.strip().startswith(marker):
            marker = None
            cur.append(line)
            blocks.append("\n".join(cur))
            cur = []
            continue
        elif marker is None and not line.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _split_text(text: str, limit: int) -> list[str]:
    """Split prose at the best boundary available: line, sentence, word, then hard cut."""
    parts = []
    while len(text) > limit:
        window = text[:limit]
        cut = window.rfind("\n")
        if cut < limit // 2:
            cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
            cut = cut + 1 if cut >= limit // 2 else -1
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


def _fit(block: str, limit: int) -> list[str]:
    """One block as pieces no longer than `limit`; oversized code blocks are re-fenced per piece."""
    if len(block) <= limit:
        return [block]
    lines = block.split("\n")
    fence = _FENCE.match(lines[0])
    if not fence:
        return _split_text(block, limit)
    opener, closer = lines[0].strip(), fence.group(1)
    body = lines[1:-1] if len(lines) > 1 and lines[-1].strip().startswith(closer[:3]) else lines[1:]
    room = max(limit - len(opener) - len(closer) - 2, 100)
    pieces, cur = [], ""
    for line in body:
        for part in (_split_text(line, room) if len(line) > room else [line]):
            if cur and len(cur) + 1 + len(part) > room:
                pieces.append(cur)
                cur = part
            else:
                cur = f"{cur}\n{part}" if cur else part
    pieces.append(cur)
    return [f"{opener}\n{p}\n{closer}" for p in pieces]


def split_markdown(text: str, limit: int) -> list[str]:
    """Split a reply into messages of at most `limit` characters at sensible boundaries."""
    chunks, cur = [], ""
    for block in _blocks(text.strip()):
        for piece in _fit(block, limit):
            if cur and len(cur) + 2 + len(piece) > limit:
                chunks.append(cur)
                cur = piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece
    if cur:
        chunks.append(cur)
    return chunks or [text[:limit]]


# -- captions ---------------------------------------------------------------------------


def caption(text: str | None, limit: int = 1024) -> str | None:
    """A tidy plain-text caption: Markdown markers removed, whitespace collapsed, trimmed at a word."""
    if not text:
        return None
    text = md_to_plain(text.strip())
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
    if len(text) <= limit:
        return text or None
    cut = text.rfind(" ", 0, limit - 1)
    return text[: cut if cut > limit // 2 else limit - 1].rstrip(" ,;:-") + "…"
