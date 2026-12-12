"""Unslop's scanner, copied in, behind ``scan_prose``."""

import hashlib
from pathlib import Path

import pytest

import clonway_cockpit.unslop._vendor as vendor
from clonway_cockpit.unslop import scan_prose
from clonway_cockpit.writing_rules import WRITING_RULES

SLOPPY = (
    "Here's the thing: this boiler plays a vital role in the home. "
    "It is not only old but also noisy. "
    "At the end of the day, the numbers speak for themselves."
)
PLAIN = (
    "The boiler was serviced on 10 September 2026. "
    "The next service is due on 10 March 2027 and costs £200."
)


def test_sloppy_text_is_flagged_and_plain_text_is_clean():
    sloppy = scan_prose(SLOPPY)
    assert sloppy.hits >= 4
    assert {h["category"] for h in sloppy.phrase_hits} >= {
        "throat_clearing",
        "negative_parallelism",
        "false_agency",
    }
    assert scan_prose(PLAIN).hits == 0


def test_counts_are_plain_arithmetic():
    scan = scan_prose("**Due:** 10 March — ring them! Thanks!")
    assert (scan.em_dashes, scan.bold_spans, scan.exclamation_marks) == (1, 1, 2)
    assert scan.summary() == "words=6 unslop_hits=0 em_dashes=1 bold=1 exclamations=2"


def test_google_chat_bold_counts_as_bold():
    assert scan_prose("*Due:* 10 March. Ring 01632 960101 * 2 lines.").bold_spans == 1


@pytest.mark.parametrize("text", ["", "   ", "Yes.", "```\nrobust synergy\n```"])
def test_nothing_to_scan_is_zero_hits(text):
    assert scan_prose(text).hits == 0


def test_an_unknown_genre_is_refused_rather_than_scanned_as_nothing():
    with pytest.raises(ValueError, match="genre must be one of"):
        scan_prose(SLOPPY, genre="letter")


def test_quoted_words_are_not_counted_against_the_writer():
    quoted = 'The supplier wrote "at the end of the day we offer synergy" in the quote.'
    assert scan_prose(quoted).hits == 0


def test_the_rules_block_itself_scans_clean():
    # It names the habits only inside quotation marks; a hit here means a rule broke itself.
    assert scan_prose(WRITING_RULES).phrase_hits == ()


# How each copy differs from Unslop's original: (text here, text there). NOTICE.md says why.
_SYS_PATH = (
    "from ._lang import (",
    "HERE = Path(__file__).resolve().parent\nsys.path.insert(0, str(HERE))\n\nfrom _lang import (",
)
_ORIGINALS = {
    "banned_phrase_scan.py": (
        "492b2c1a871c447dae00705b41f6735d36e62a5b47273723cbea86114dc2a46a",
        [_SYS_PATH],
    ),
    "structure_scan.py": (
        "a8ff628a85ac3fd601cb0caf297ad532722d54e7cdd64623357fa626bd872beb",
        [
            _SYS_PATH,
            (
                "from .readability_metrics import split_sentences",
                "from readability_metrics import split_sentences",
            ),
        ],
    ),
    "_lang.py": ("957e64613d1d5ade2ed075830a88884493ed49786a4c55741e74e462ab2cf030", []),
    "readability_metrics.py": (
        "aae683df79680b193280299b08ef972f73ac7615a5d6a739eae5b37f25f1b9b9",
        [],
    ),
}


@pytest.mark.parametrize("name", sorted(_ORIGINALS))
def test_each_copy_is_unslops_file_apart_from_its_imports(name):
    sha, changes = _ORIGINALS[name]
    source = (Path(vendor.__file__).parent / name).read_text(encoding="utf-8")
    for here, there in changes:
        assert source.count(here) == 1
        source = source.replace(here, there)
    assert hashlib.sha256(source.encode("utf-8")).hexdigest() == sha
    assert sha in (Path(vendor.__file__).parent / "NOTICE.md").read_text(encoding="utf-8")
