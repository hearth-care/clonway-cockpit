"""``colleague_email_turn``: one email answer from the shared colleague engine."""

from __future__ import annotations

from typing import Any

import pytest

from clonway_cockpit.colleague import Colleague
from clonway_cockpit.colleague_conformance import ScriptedModel
from clonway_cockpit.colleague_engine import ColleagueTool, ToolBox
from clonway_cockpit.email_replies.check import TurnResult
from clonway_cockpit.email_replies.turn import EMAIL_PARAGRAPH, colleague_email_turn
from clonway_cockpit.persona import Persona

OWNER = "owner@example.test"
SOUL = "You are Ada Marsh, who looks after the books."


def _colleague() -> Colleague:
    return Colleague(Persona("ada", "Ada Marsh", "the books", email="agent@example.test"), SOUL)


def _ask(model: Any, *, tools: ToolBox | None = None, quoted: str = "") -> TurnResult:
    turn = colleague_email_turn(_colleague(), model=model, role="email", tools=tools or ToolBox([]))
    return turn(thread_id="t1", own_words="What is the cash?", quoted=quoted, user_email=OWNER)


def test_the_answer_text_passes_through() -> None:
    model = ScriptedModel()
    model.answer("Cash is £100.")

    assert _ask(model) == TurnResult("Cash is £100.", ok=True)


def test_the_prompt_is_the_colleague_plus_the_email_paragraph() -> None:
    model = ScriptedModel()
    model.answer("Cash is £100.")

    _ask(model, quoted="> Your daily figures are ready.")

    [messages] = model.calls
    assert messages[0] == {
        "role": "system",
        "content": f"{_colleague().system_prompt}\n\n{EMAIL_PARAGRAPH}",
    }
    user = messages[-1]
    assert user["role"] == "user"
    assert user["content"].endswith("What is the cash?")
    assert "> Your daily figures are ready." in user["content"]
    assert OWNER in user["content"]
    assert len(messages) == 2  # no remembered history: the email thread is the context


def test_the_email_paragraph_says_what_an_email_answer_is() -> None:
    assert "email" in EMAIL_PARAGRAPH.lower()
    assert "plain text" in EMAIL_PARAGRAPH.lower()
    assert "never" in EMAIL_PARAGRAPH.lower()


def test_no_quoted_text_sends_only_the_sender_and_their_words() -> None:
    model = ScriptedModel()
    model.answer("Cash is £100.")

    _ask(model)

    assert "quoted" not in model.calls[0][-1]["content"].lower()


def test_the_model_may_use_its_read_tools() -> None:
    asked: list[dict[str, Any]] = []

    def cash(args: dict[str, Any]) -> str:
        asked.append(args)
        return "£100"

    tools = ToolBox(
        [ColleagueTool("cash", "The cash balance.", {"type": "object", "properties": {}}, cash)]
    )
    model = ScriptedModel()
    model.tool_call("cash")
    model.answer("Cash is £100.")

    assert _ask(model, tools=tools) == TurnResult("Cash is £100.", ok=True)
    assert asked == [{}]


def test_an_empty_answer_is_not_ok() -> None:
    model = ScriptedModel()
    model.answer("   ")

    assert _ask(model) == TurnResult("", ok=False)


def test_a_model_failure_is_not_ok() -> None:
    model = ScriptedModel()
    model.failure()

    assert _ask(model) == TurnResult("", ok=False)


def test_any_exception_from_the_model_is_not_ok() -> None:
    class Exploding:
        def complete_tools(self, messages: list, tools: list[dict], *, role: str) -> Any:
            raise KeyError("owner@example.test")

    assert _ask(Exploding()) == TurnResult("", ok=False)


def test_a_turn_uses_the_role_it_was_given() -> None:
    roles: list[str] = []

    class Recording(ScriptedModel):
        def complete_tools(self, messages: list, tools: list[dict], *, role: str) -> Any:
            roles.append(role)
            return super().complete_tools(messages, tools, role=role)

    model = Recording()
    model.answer("Yes.")
    _ask(model)

    assert roles == ["email"]


def test_a_colleague_whose_prompt_cannot_be_built_fails_when_wired() -> None:
    broken = Colleague(Persona("ada", "Ada Marsh", "the books"), "")

    with pytest.raises(ValueError):
        colleague_email_turn(broken, model=ScriptedModel(), role="email", tools=ToolBox([]))
