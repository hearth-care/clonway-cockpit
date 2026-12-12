"""The fleet's writing rules, and how they reach a prompt."""

import pytest

from clonway_cockpit.persona_soul import compose_system_prompt
from clonway_cockpit.writing_rules import WRITING_RULES, with_writing_rules


def test_rules_open_with_their_scope_and_close_on_no_invented_personality():
    assert WRITING_RULES.startswith("How you write. These rules apply to every message, email,")
    assert "Facts outrank every rule above." in WRITING_RULES
    assert WRITING_RULES.rstrip().endswith("opinions or feelings to sound human.")


def test_rules_defer_to_the_tone_the_agent_was_given():
    # Gareth's supplier emails stay casual and end "Cheers": the block must say so itself.
    assert "any greeting, sign-off or layout they ask for stands" in WRITING_RULES


def test_with_writing_rules_appends_after_the_prompt():
    out = with_writing_rules("You draft letters.")
    assert out.startswith("You draft letters.\n\nHow you write.")
    assert out.rstrip().endswith(WRITING_RULES.strip())


def test_with_writing_rules_twice_is_the_same_as_once():
    once = with_writing_rules("You draft letters.")
    assert with_writing_rules(once) == once


def test_composer_puts_character_first_and_safety_rules_last():
    prompt = compose_system_prompt("You are Milo, the bookkeeper.")
    assert (
        prompt.index("You are Milo")
        < prompt.index("How you write.")
        < prompt.index("The rules below are mandatory")
        < prompt.index("non-negotiable")
    )


@pytest.mark.parametrize("off", [None, "", "   "])
def test_composer_without_writing_rules_has_no_empty_section(off):
    prompt = compose_system_prompt("You are Milo.", writing_rules=off)
    assert "How you write." not in prompt
    assert prompt.startswith("You are Milo.\n\n--- The rules below are mandatory")


def test_composer_does_not_repeat_rules_a_soul_already_carries():
    prompt = compose_system_prompt(with_writing_rules("You are Gareth."))
    assert prompt.count("How you write.") == 1
    assert prompt.index("How you write.") < prompt.index("non-negotiable")
