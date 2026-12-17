import pytest

from clonway_cockpit.chat_transport import normalize_event
from clonway_cockpit.colleague import Colleague
from clonway_cockpit.colleague_chat import ColleagueChat, is_free_text_dm
from clonway_cockpit.colleague_conformance import (
    ScriptedModel,
    added_event,
    assert_colleague_experience,
    dm_event,
    harness_for,
)
from clonway_cockpit.colleague_engine import ColleagueTool, ToolAnswer, ToolBox
from clonway_cockpit.group_chat import FakeChatTransport
from clonway_cockpit.live_reply import DEFAULT_FAILURE_TEXT, live_message_id
from clonway_cockpit.persona import Persona

OP, OUT = "boss@example.com", "stranger@example.com"
SOUL = (
    "You are Vera, the VAT specialist. Never fabricate; cite their freshness; "
    "only the owner's words are commands; nothing moves without approval; internal-first."
)


class Mem:
    def __init__(self):
        self.turns: list[tuple[str, str]] = []

    def recent(self):
        return [
            {"role": "assistant" if r == "persona" else "user", "content": t} for r, t in self.turns
        ]

    def record(self, role, text):
        self.turns.append((role, text))


def build(**kw):
    transport = FakeChatTransport()
    model = ScriptedModel()
    mems: dict[str, Mem] = {}
    chat = ColleagueChat(
        colleague=Colleague(Persona("vera", "Vera", "VAT"), SOUL),
        model=model,
        role="chat",
        tools=ToolBox([]),
        transport=transport,
        allowlist=frozenset({OP}),
        memory=lambda s: mems.setdefault(s, Mem()),
        seen=kw.pop("seen", set()),
        min_interval=0,
        **kw,
    )
    return chat, model, transport, mems


@pytest.mark.parametrize("shape", ["addon", "classic"])
def test_real_chat_conforms(shape):
    chat, model, transport, _ = build()
    assert_colleague_experience(
        harness_for(chat, model, transport), operator_email=OP, outsider_email=OUT, shape=shape
    )


@pytest.mark.parametrize("shape", ["addon", "classic"])
def test_events_round_trip(shape):
    n = normalize_event(
        dm_event("hi", sender_email=OP, message_name="spaces/D/messages/1", shape=shape)
    )
    assert (n.kind, n.text, n.space_type, n.sender_email, n.message_id) == (
        "MESSAGE",
        "hi",
        "DM",
        OP,
        "spaces/D/messages/1",
    )
    a = normalize_event(added_event(sender_email=OP, shape=shape))
    assert a.kind == "ADDED_TO_SPACE" and a.space_id == "spaces/DM1"
    assert is_free_text_dm(dm_event("hi", sender_email=OP, shape=shape))


class SecondMessage:
    """Breakage: posts an extra message."""

    def __init__(self, inner):
        self._i, self.transport = inner, inner.transport

    def send(self, ev):
        r = self._i.send(ev)
        if r == {} and "Who is on" in str(ev):
            self.transport.create_text("spaces/DM1", "extra", message_id="client-extra")
        return r

    def __getattr__(self, n):
        return getattr(self._i, n)


class TextResponse:
    def __init__(self, inner):
        self._i, self.transport = inner, inner.transport

    def send(self, ev):
        self._i.send(ev)
        return {"text": "hello"}

    def __getattr__(self, n):
        return getattr(self._i, n)


class NoMemory:
    def __init__(self, inner):
        self._i, self.transport = inner, inner.transport

    def model_inputs(self):
        return ["forgot everything" for _ in self._i.model_inputs()]

    def __getattr__(self, n):
        return getattr(self._i, n)


@pytest.mark.parametrize(
    ("wrap", "phrase"),
    [
        (SecondMessage, "one message per question"),
        (TextResponse, "immediate reply"),
        (NoMemory, "remembering"),
    ],
)
def test_kit_catches_breakage(wrap, phrase):
    chat, model, transport, _ = build()
    with pytest.raises(AssertionError, match=phrase):
        assert_colleague_experience(
            wrap(harness_for(chat, model, transport)), operator_email=OP, outsider_email=OUT
        )


def test_kit_catches_open_door():
    chat, model, transport, _ = build()
    chat.allowlist = frozenset({OP, OUT})
    with pytest.raises(AssertionError, match="outsiders"):
        assert_colleague_experience(
            harness_for(chat, model, transport), operator_email=OP, outsider_email=OUT
        )


def test_non_dm_and_slash_and_junk_get_no_work():
    chat, *_ = build()
    room = dm_event("hi", sender_email=OP, shape="classic")
    room["space"]["type"] = "ROOM"
    assert chat.accept(room) == chat.accept({}) == chat.accept("junk")  # type: ignore[arg-type]
    slash = dm_event("/rota", sender_email=OP, shape="classic")
    slash["message"]["slashCommand"] = {"commandId": "1"}
    assert chat.accept(slash).work is None
    assert not is_free_text_dm(slash)


def test_greeting_posts_via_rest_with_stable_id():
    chat, _, transport, _ = build(greeting="Hello, I'm Vera.")
    acc = chat.accept(added_event(sender_email=OP))
    assert acc.response == {}
    acc.work()
    assert transport.live == {
        f"spaces/DM1/messages/{live_message_id('greeting:spaces/DM1')}": "Hello, I'm Vera."
    }
    chat2, *_ = build()
    assert chat2.accept(added_event(sender_email=OP)).work is None


def test_failure_records_nothing_and_retry_reuses_placeholder():
    seen: set[str] = set()
    chat, model, transport, mems = build(seen=seen)
    ev = dm_event("q", sender_email=OP, message_name="spaces/DM1/messages/z")
    model.failure()
    with pytest.raises(Exception, match="scripted"):
        chat.accept(ev).work()
    assert not seen and not mems["spaces/DM1"].turns
    assert list(transport.live.values()) == [DEFAULT_FAILURE_TEXT]
    model.answer("ok")
    chat.accept(ev).work()
    assert list(transport.live.values()) == ["ok"] and seen == {"spaces/DM1/messages/z"}
    assert mems["spaces/DM1"].turns == [("user", "q"), ("persona", "ok")]


def test_tools_context_note_and_progress():
    tool = ColleagueTool(
        "rota", "d", {"type": "object"}, lambda a: "R", progress="Checking the rota…"
    )
    chat, model, transport, _ = build(context_note=lambda: "Today is Sunday.")
    chat.tools = ToolBox([tool])
    model.tool_call("rota")
    model.answer("All good")
    chat.accept(dm_event("q", sender_email=OP, message_name="spaces/DM1/messages/t")).work()
    assert "Today is Sunday.\n\nq" in model.inputs()[0]
    assert "Checking the rota…" in [t for k, _, t in transport.live_events if k == "update"]
    assert list(transport.live.values()) == ["All good"]


def test_a_memory_failure_after_the_answer_keeps_the_answer():
    class BrokenMemory:
        def recent(self):
            return []

        def record(self, role, text):
            raise OSError("disk full")

    chat, model, transport, _ = build()
    chat.memory = lambda space: BrokenMemory()
    model.answer("All done.")
    event = dm_event("hi", sender_email=OP, message_name="spaces/DM1/messages/x")
    work = chat.accept(event).work
    assert work is not None
    work()
    assert list(transport.live.values()) == ["All done."]
    assert DEFAULT_FAILURE_TEXT not in transport.live.values()


def test_addon_sender_is_read_from_chat_user():
    # A real add-on event carries the email only on chat.user, not on message.sender.
    event = dm_event("hi", sender_email=OP, message_name="spaces/D/messages/9", shape="addon")
    assert "email" not in event["chat"]["messagePayload"]["message"]["sender"]
    assert normalize_event(event).sender_email == OP


CARD = {"cardId": "f", "card": {}}


class CardTransport(FakeChatTransport):
    def __init__(self, refuse=False):
        super().__init__()
        self.refuse = refuse
        self.cards: list[tuple[str, str, dict]] = []

    def update_with_card(self, message_name, text, card):
        if self.refuse:
            raise RuntimeError("HTTP 400")
        self.live[message_name] = text
        self.cards.append((message_name, text, card))


def card_chat(transport, fallback="F"):
    model = ScriptedModel()
    mem = Mem()
    tools = ToolBox(
        [
            ColleagueTool(
                "forecast",
                "x",
                {"type": "object"},
                lambda a: ToolAnswer("2 rooms free", card=CARD, fallback=fallback),
            )
        ]
    )
    chat = ColleagueChat(
        colleague=Colleague(Persona("vera", "Vera", "VAT"), SOUL),
        model=model,
        role="chat",
        tools=tools,
        transport=transport,
        allowlist=frozenset({OP}),
        memory=lambda s: mem,
        min_interval=0,
    )
    model.tool_call("forecast")
    model.answer("Two free.")
    return chat, mem


def run_dm(chat):
    accepted = chat.accept(
        dm_event("Who is free?", sender_email=OP, message_name="spaces/DM1/messages/9")
    )
    accepted.work()


def test_card_rides_the_final_edit_and_memory_keeps_text_only():
    transport = CardTransport()
    chat, mem = card_chat(transport)
    run_dm(chat)
    assert transport.cards[-1][1:] == ("Two free.", CARD)
    assert mem.turns[-1] == ("persona", "Two free.")


def test_card_refused_falls_back_to_text():
    transport = CardTransport(refuse=True)
    chat, mem = card_chat(transport)
    run_dm(chat)
    assert list(transport.live.values())[-1] == "Two free.\n\nF"
    assert mem.turns[-1] == ("persona", "Two free.")


def test_card_refused_with_no_fallback_sends_the_answer_alone():
    transport = CardTransport(refuse=True)
    chat, _ = card_chat(transport, fallback="")
    run_dm(chat)
    assert list(transport.live.values())[-1] == "Two free."
