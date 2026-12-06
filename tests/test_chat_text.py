from clonway_cockpit.chat_text import to_chat_text


def test_bold_and_italic():
    assert to_chat_text("a **bold** and __also__ b") == "a *bold* and *also* b"
    assert to_chat_text("an *it* and _it2_") == "an _it_ and _it2_"
    assert to_chat_text("**b** and *i*") == "*b* and _i_"


def test_headings():
    assert to_chat_text("# Title\n###### Deep") == "*Title*\n*Deep*"


def test_bullets_and_numbers():
    src = "- a\n* b\n+ c\n  - nested\n1. one\n2. two"
    assert to_chat_text(src) == "• a\n• b\n• c\n  • nested\n1. one\n2. two"


def test_star_bullet_is_not_italic():
    out = to_chat_text("* one *emph*\n* two")
    assert out == "• one _emph_\n• two"


def test_links():
    assert to_chat_text("see [docs](https://x.io/a?b=1)") == "see <https://x.io/a?b=1|docs>"


def test_inline_code_untouched():
    assert to_chat_text("run `**x** [a](b)` now **y**") == "run `**x** [a](b)` now *y*"


def test_fenced_code_untouched():
    src = "before **b**\n```py\n# not heading\n- not bullet **x**\n```\nafter **a**"
    assert (
        to_chat_text(src) == "before *b*\n```py\n# not heading\n- not bullet **x**\n```\nafter *a*"
    )


def test_table():
    src = "| Name | Qty |\n|---|---|\n| Tea | 2 |\n| Milk | 3 |"
    assert to_chat_text(src) == "*Name · Qty*\nTea · 2\nMilk · 3"


def test_rules_and_blank_lines():
    assert to_chat_text("a\n\n---\n\n\n\n\nb\n***\n___\n") == "a\n\nb"


def test_plain_text_unchanged():
    assert to_chat_text("Hello there, 2 * 3 = 6.") == "Hello there, 2 * 3 = 6."
