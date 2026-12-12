"""Count the machine-writing habits in a piece of prose, using Unslop's own scanner.

A test and evaluation aid: it gives the before-and-after figures when an agent's instructions
change, and lets a worker's test hold a reply to a ceiling. No agent calls it while replying,
and nothing here rewrites text. Unslop's own benchmark has not yet passed its automatic
rewriting, which is why only the scanner was taken.

The scanner itself is the copy under ``_vendor`` (see its NOTICE.md). This module is the one
place the rest of the fleet imports from.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._vendor._lang import words as _words
from ._vendor.banned_phrase_scan import scan_for_violations as _scan_phrases
from ._vendor.structure_scan import scan as _scan_structure

_GENRES = frozenset({"prose", "docs", "social"})

# Markdown bold (**x**) and Google Chat bold (*x*); the fleet's chat apps use the second.
_BOLD = re.compile(r"\*\*[^*\n]+\*\*|(?<![\w*])\*[^*\s][^*\n]*\*(?![\w*])")


@dataclass(frozen=True)
class ProseScan:
    words: int
    phrase_hits: tuple[Mapping[str, Any], ...]
    structure_flags: tuple[Mapping[str, Any], ...]
    em_dashes: int
    bold_spans: int
    exclamation_marks: int

    @property
    def hits(self) -> int:
        """Unslop's own findings: flagged phrases and patterns, plus structure flags."""
        return len(self.phrase_hits) + len(self.structure_flags)

    def summary(self) -> str:
        return (
            f"words={self.words} unslop_hits={self.hits} em_dashes={self.em_dashes} "
            f"bold={self.bold_spans} exclamations={self.exclamation_marks}"
        )


def scan_prose(text: str, *, genre: str = "prose") -> ProseScan:
    """Scan ``text`` with Unslop's phrase and structure scanners. ``genre`` is Unslop's:
    "prose", "docs" (bold-label lists are normal) or "social" (one-line paragraphs are normal).

    Unslop's hits skip words inside double quotes or code, which are someone else's. The plain
    counts (words, em-dashes, bold, exclamation marks) cover the whole text, and the bold count
    is an upper bound: a ``*starred*`` span counts whether it was meant as bold or as italics."""
    if genre not in _GENRES:
        raise ValueError(f"genre must be one of {sorted(_GENRES)}, not {genre!r}")
    if not text.strip():
        return ProseScan(0, (), (), 0, 0, 0)
    return ProseScan(
        words=len(_words(text)),
        phrase_hits=tuple(_scan_phrases(text)),
        structure_flags=tuple(_scan_structure(text, genre)["flags"]),
        em_dashes=text.count("—"),
        bold_spans=len(_BOLD.findall(text)),
        exclamation_marks=text.count("!"),
    )
