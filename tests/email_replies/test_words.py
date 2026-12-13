from __future__ import annotations

from clonway_cockpit.email_replies.words import own_words


def test_gmail_attribution_and_quoted_lines() -> None:
    body = (
        "Please look at the Elm Court invoice.\n"
        "\n"
        "On Mon, 14 Dec 2026 at 09:00, Agent <agent@example.test> wrote:\n"
        "\n"
        "> Today's digest\n"
        "> Overdue: 3\n"
    )
    own, quoted = own_words(body)
    assert own == "Please look at the Elm Court invoice."
    assert "Overdue: 3" in quoted
    assert "Today's digest" in quoted
    assert not any(line.startswith(">") for line in quoted.splitlines())


def test_gmail_attribution_wrapped_over_two_lines() -> None:
    body = (
        "Yes please.\n"
        "\n"
        "On Mon, 14 Dec 2026 at 09:00, Ada Marsh <owner@example.test>\n"
        "wrote:\n"
        "> original\n"
    )
    own, quoted = own_words(body)
    assert own == "Yes please."
    assert "original" in quoted


def test_outlook_header_block_starts_the_quote() -> None:
    body = (
        "Can you check the payroll figure?\n"
        "\n"
        "________________________________\n"
        "From: Agent <agent@example.test>\n"
        "Sent: 14 December 2026 09:00\n"
        "To: Ada Marsh <owner@example.test>\n"
        "Subject: Daily digest\n"
        "\n"
        "Payroll is 12,000.\n"
    )
    own, quoted = own_words(body)
    assert own == "Can you check the payroll figure?"
    assert quoted.startswith("From: Agent")
    assert "Payroll is 12,000." in quoted


def test_original_message_marker_starts_the_quote() -> None:
    body = "Thanks.\n\n-----Original Message-----\nFrom: x\nSent: y\nhello\n"
    own, quoted = own_words(body)
    assert own == "Thanks."
    assert "hello" in quoted


def test_signature_after_dash_dash_space_is_dropped() -> None:
    body = "Is the rent paid?\n\n-- \nAda Marsh\nOffice\n"
    own, quoted = own_words(body)
    assert own == "Is the rent paid?"
    assert quoted == ""


def test_signature_before_the_quote_does_not_hide_the_quote() -> None:
    body = (
        "Is the rent paid?\n"
        "-- \n"
        "Ada Marsh\n"
        "\n"
        "On Mon, 14 Dec 2026 at 09:00, Agent <agent@example.test> wrote:\n"
        "> digest line\n"
    )
    own, quoted = own_words(body)
    assert own == "Is the rent paid?"
    assert "digest line" in quoted
    assert "Ada Marsh" not in own + quoted


def test_only_quoted_text_has_no_own_words() -> None:
    body = (
        "On Mon, 14 Dec 2026 at 09:00, Agent <agent@example.test> wrote:\n> digest line\n> more\n"
    )
    own, quoted = own_words(body)
    assert own == ""
    assert "digest line" in quoted


def test_empty_and_whitespace_bodies_have_no_own_words() -> None:
    assert own_words("") == ("", "")
    assert own_words("  \n\n ") == ("", "")


def test_reply_typed_below_the_quote() -> None:
    body = (
        "On Mon, 14 Dec 2026 at 09:00, Agent <agent@example.test> wrote:\n"
        "> digest line\n"
        "> more\n"
        "\n"
        "Why is Elm Court overdue?\n"
    )
    own, quoted = own_words(body)
    assert own == "Why is Elm Court overdue?"
    assert "digest line" in quoted
    assert "Elm Court" not in quoted


def test_inline_answers_between_quoted_lines_are_all_own_words() -> None:
    body = (
        "On Mon, 14 Dec 2026 at 09:00, Agent <agent@example.test> wrote:\n"
        "> first point\n"
        "Fine.\n"
        "> second point\n"
        "Not fine.\n"
    )
    own, quoted = own_words(body)
    assert own.splitlines() == ["Fine.", "Not fine."]
    assert "first point" in quoted
    assert "second point" in quoted


def test_a_reply_that_merely_mentions_wrote_is_not_a_quote() -> None:
    body = "On Monday the landlord wrote to us about the lease.\nWhat does it say?\n"
    own, quoted = own_words(body)
    assert own == body.strip()
    assert quoted == ""
