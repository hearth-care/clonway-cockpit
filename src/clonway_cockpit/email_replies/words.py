"""Separates what the sender typed from the original email quoted beneath it."""

from __future__ import annotations

import re

_ATTRIBUTION_START = re.compile(r"^On\s.+", re.IGNORECASE)
_WROTE_END = re.compile(r"wrote:\s*$", re.IGNORECASE)
_ATTRIBUTION_MAX_LINES = 3
_ORIGINAL_MARKER = re.compile(r"^-{3,}\s*Original(?: Message)?\s*-{3,}\s*$", re.IGNORECASE)
_OUTLOOK_FROM = re.compile(r"^(?:From|De|Von):\s", re.IGNORECASE)
_OUTLOOK_FOLLOWER = re.compile(r"^(?:Sent|Date|To|Subject|Cc):\s", re.IGNORECASE)
_RULE = re.compile(r"^[_\-=]{5,}\s*$")
_QUOTE_PREFIX = re.compile(r"^(?:>\s?)+")


def _attribution_length(lines: list[str], i: int) -> int:
    if not _ATTRIBUTION_START.match(lines[i].strip()):
        return 0
    joined = ""
    for n in range(1, min(_ATTRIBUTION_MAX_LINES, len(lines) - i) + 1):
        joined = f"{joined} {lines[i + n - 1].strip()}".strip()
        if _WROTE_END.search(joined):
            return n
    return 0


def _starts_outlook_block(lines: list[str], i: int) -> bool:
    if _ORIGINAL_MARKER.match(lines[i].strip()):
        return True
    if not _OUTLOOK_FROM.match(lines[i]):
        return False
    return any(_OUTLOOK_FOLLOWER.match(line) for line in lines[i + 1 : i + 5])


def _is_signature_delimiter(line: str) -> bool:
    return line.rstrip() == "--"


def own_words(body_text: str) -> tuple[str, str]:
    """Return (the reply's own words, the quoted original beneath).

    Lines the sender typed anywhere in the message count as own words, so an answer
    typed below the quote or between quoted lines is kept. A signature is dropped from both.
    """
    lines = body_text.splitlines()
    own: list[str] = []
    quoted: list[str] = []
    in_signature = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if n := _attribution_length(lines, i):
            quoted.extend(lines[i : i + n])
            i += n
            in_signature = False
            while i < len(lines) and (lines[i].lstrip().startswith(">") or not lines[i].strip()):
                if lines[i].strip():
                    quoted.append(_QUOTE_PREFIX.sub("", lines[i].lstrip()))
                i += 1
            continue
        if _starts_outlook_block(lines, i):
            while own and (not own[-1].strip() or _RULE.match(own[-1].strip())):
                own.pop()
            quoted.extend(lines[i:])
            break
        if line.lstrip().startswith(">"):
            quoted.append(_QUOTE_PREFIX.sub("", line.lstrip()))
            in_signature = False
        elif _is_signature_delimiter(line):
            in_signature = True
        elif not in_signature:
            own.append(line)
        i += 1
    return "\n".join(own).strip(), "\n".join(quoted).strip()
