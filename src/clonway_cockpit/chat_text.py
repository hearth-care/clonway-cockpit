"""Convert model Markdown into Google Chat text-message formatting."""

from __future__ import annotations

import re

_FENCE = re.compile(r"^\s*```")
_CODE_SPAN = re.compile(r"`[^`\n]+`")
_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_ITALIC_STAR = re.compile(r"(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![*\w])")
_ITALIC_US = re.compile(r"(?<![_\w])_(?=[^\s_])([^_\n]+?)(?<=[^\s_])_(?![_\w])")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_B_OPEN, _B_CLOSE = "\x00B", "\x00b"


def _inline(line: str) -> str:
    """Convert inline markup, leaving code spans untouched."""
    parts: list[str] = []
    pos = 0
    for m in _CODE_SPAN.finditer(line):
        parts.append(_inline_plain(line[pos : m.start()]))
        parts.append(m.group(0))
        pos = m.end()
    parts.append(_inline_plain(line[pos:]))
    return "".join(parts)


def _inline_plain(text: str) -> str:
    text = _LINK.sub(lambda m: f"<{m.group(2)}|{m.group(1)}>", text)
    text = _BOLD.sub(lambda m: f"{_B_OPEN}{m.group(2)}{_B_CLOSE}", text)
    text = _ITALIC_STAR.sub(r"_\1_", text)
    text = _ITALIC_US.sub(r"_\1_", text)
    return text.replace(_B_OPEN, "*").replace(_B_CLOSE, "*")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_table_row(line: str) -> bool:
    return line.count("|") >= 2 and line.strip().startswith("|")


def to_chat_text(markdown: str) -> str:
    lines = markdown.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        elif _RULE.match(line) and not _BULLET.match(line):
            pass
        elif _is_table_row(line) and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            header = " · ".join(_inline(c) for c in _cells(line))
            out.append(f"*{header}*")
            i += 2
            while i < len(lines) and _is_table_row(lines[i]):
                out.append(" · ".join(_inline(c) for c in _cells(lines[i])))
                i += 1
            continue
        elif _TABLE_SEP.match(line) and "|" in line:
            pass
        elif (h := _HEADING.match(line)) is not None:
            out.append(f"*{_inline(h.group(1))}*")
        else:
            bullet = _BULLET.match(line)
            if bullet:
                line = f"{bullet.group(1)}• {line[bullet.end() :]}"
            out.append(_inline(line))
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
