import logging

import pytest

from clonway_cockpit.colleague_engine import (
    ColleagueTool,
    EmptyAnswer,
    ToolAnswer,
    ToolBox,
    run_turn,
)
from clonway_cockpit.gateway.types import AssistantTurn, GatewayError, ToolCall, Usage
from clonway_cockpit.live_reply import LiveReply, live_progress

U = Usage(prompt_tokens=1, completion_tokens=1)


class Model:
    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = []

    def complete_tools(self, messages, tools, *, role):
        self.calls.append((list(messages), tools, role))
        t = self.turns.pop(0)
        if isinstance(t, Exception):
            raise t
        return t


def say(text):
    return AssistantTurn(text=text, tool_calls=[], usage=U)


def call(name, args=None, id="c1"):
    return AssistantTurn(text=None, tool_calls=[ToolCall(id, name, args or {})], usage=U)


def box(**kw):
    return ToolBox(
        [
            ColleagueTool(
                "rota",
                "Read the rota",
                {"type": "object", "properties": {}},
                lambda a: "ROTA:" + str(a),
                progress="Checking the rota…",
            ),
            ColleagueTool("boom", "x", {"type": "object"}, lambda a: 1 / 0),
            ColleagueTool("big", "x", {"type": "object"}, lambda a: "x" * 50),
        ],
        **kw,
    )


def test_schemas_names_and_labels():
    b = box()
    assert b.names == ["rota", "boom", "big"]
    s = b.schemas()[0]
    assert s["type"] == "function" and s["function"]["name"] == "rota"
    assert s["function"]["parameters"]["type"] == "object"
    assert b.progress_label("rota") == "Checking the rota…"
    assert b.progress_label("big") == "Working on it…"


def test_call_never_raises_and_logs_type_only(caplog):
    b = box()
    assert b.call("nope", {}) == "That tool isn't available."
    with caplog.at_level(logging.WARNING):
        assert b.call("boom", {}) == "That didn't work: ZeroDivisionError."
    assert "ZeroDivisionError" in caplog.text
    assert "division by zero" not in caplog.text


def test_plain_answer():
    m = Model([say("hi")])
    r = run_turn(
        m,
        role="r",
        system_prompt="S",
        history=[{"role": "user", "content": "h"}],
        user_text="q",
        tools=box(),
        context_note="Today is X",
    )
    assert (r.text, r.rounds, r.capped, r.tools_used) == ("hi", 1, False, [])
    msgs = m.calls[0][0]
    assert msgs[0] == {"role": "system", "content": "S"}
    assert msgs[1]["content"] == "h"
    assert msgs[-1]["content"] == "Today is X\n\nq"


def test_tool_round_trip_progress_and_truncation():
    m = Model([call("rota", {"d": 1}), call("big", id="c2"), say("done")])
    sent = []

    class T:
        def __init__(self):
            self.n = 0

        def create_text(self, s, t, *, message_id):
            return f"{s}/messages/{message_id}"

        def update_text(self, n, t):
            sent.append(t)

        def delete_message(self, n):
            pass

    reply = LiveReply(T(), "spaces/A", key="k", min_interval=0).start()
    with live_progress(reply):
        r = run_turn(
            m,
            role="r",
            system_prompt="S",
            history=[],
            user_text="q",
            tools=box(),
            max_result_chars=10,
        )
    assert r.text == "done" and r.rounds == 3 and r.tools_used == ["rota", "big"]
    assert sent == ["Checking the rota…", "Working on it…"]
    last = m.calls[2][0]
    asst = last[2]
    assert asst["role"] == "assistant" and asst["tool_calls"][0]["function"]["name"] == "rota"
    assert asst["tool_calls"][0]["function"]["arguments"] == '{"d": 1}'
    tool = last[3]
    assert tool == {
        "role": "tool",
        "tool_call_id": "c1",
        "content": "ROTA:{'d':" + "\n[Result cut short.]",
    }
    assert last[5]["role"] == "tool" and len(last[5]["content"]) < 50


def test_empty_answer_raises():
    with pytest.raises(EmptyAnswer):
        run_turn(
            Model([say("  ")]), role="r", system_prompt="S", history=[], user_text="q", tools=box()
        )


def test_round_cap():
    m = Model([call("rota", id="a"), call("rota", id="b"), say("best so far")])
    r = run_turn(
        m, role="r", system_prompt="S", history=[], user_text="q", tools=box(), max_rounds=2
    )
    assert r.capped and r.text == "best so far" and r.rounds == 3
    assert m.calls[2][0][-1]["role"] == "user"


def test_gateway_error_propagates():
    with pytest.raises(GatewayError):
        run_turn(
            Model([GatewayError("x")]),
            role="r",
            system_prompt="S",
            history=[],
            user_text="q",
            tools=box(),
        )


CARD = {"cardId": "f", "card": {}}


def card_box():
    return ToolBox(
        [
            ColleagueTool(
                "forecast",
                "x",
                {"type": "object"},
                lambda a: ToolAnswer("2 rooms free", card=CARD, fallback="F"),
            ),
            ColleagueTool("plain", "x", {"type": "object"}, lambda a: "just text"),
        ]
    )


def test_tool_answer_card_reaches_turn_result():
    m = Model([call("forecast"), say("Two free.")])
    r = run_turn(m, role="chat", system_prompt="S", history=[], user_text="q", tools=card_box())
    assert r.text == "Two free."
    assert r.card == CARD
    assert r.card_fallback == "F"
    tool_message = m.calls[1][0][-1]
    assert tool_message["content"] == "2 rooms free"


def test_plain_string_tool_has_no_card():
    m = Model([call("plain"), say("ok")])
    r = run_turn(m, role="chat", system_prompt="S", history=[], user_text="q", tools=card_box())
    assert r.card is None and r.card_fallback == ""


def test_toolbox_call_returns_the_answer_text_and_faults_keep_their_text():
    b = card_box()
    assert b.call("forecast", {}) == "2 rooms free"
    assert b.answer("forecast", {}).card == CARD
    assert b.answer("nope", {}).card is None
    assert box().answer("boom", {}).text == "That didn't work: ZeroDivisionError."
