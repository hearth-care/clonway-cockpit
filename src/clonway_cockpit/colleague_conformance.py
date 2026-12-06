"""The shared experience check: every colleague must feel the same in a Chat DM.

A worker's tests build an :class:`ExperienceHarness` (or use :func:`harness_for` when it mounts
:class:`~clonway_cockpit.colleague_chat.ColleagueChat` directly) and call
:func:`assert_colleague_experience`. Each failure says in plain English which part broke.
See ``docs/colleague-chat.md``.
"""

from __future__ import annotations

import contextlib
import itertools
from typing import Any, Protocol

from .chat_text import to_chat_text
from .colleague_chat import ColleagueChat
from .gateway.types import AssistantTurn, GatewayError, ToolCall, Usage
from .group_chat import FakeChatTransport
from .live_reply import DEFAULT_FAILURE_TEXT, DEFAULT_PLACEHOLDER

_counter = itertools.count(1)
_USAGE = Usage(prompt_tokens=0, completion_tokens=0)


def dm_event(
    text: str,
    *,
    sender_email: str,
    space: str = "spaces/DM1",
    message_name: str | None = None,
    shape: str = "addon",
) -> dict:
    """A realistic DM MESSAGE event in the ``"addon"`` or ``"classic"`` shape."""
    name = message_name or f"{space}/messages/auto{next(_counter)}"
    user = {
        "name": "users/1000",
        "email": sender_email,
        "displayName": "Test User",
        "type": "HUMAN",
    }
    # Chat's message.sender carries no email in an add-on event: the email is only on chat.user.
    sender = {"name": "users/1000", "displayName": "Test User", "type": "HUMAN"}
    space_obj = {"name": space, "type": "DM", "spaceType": "DIRECT_MESSAGE"}
    if shape == "classic":
        message = {"name": name, "text": text, "sender": {**sender, "email": sender_email}}
        return {"type": "MESSAGE", "message": message, "space": space_obj, "user": user}
    message = {"name": name, "text": text, "sender": sender}
    if shape == "addon":
        return {
            "commonEventObject": {"hostApp": "CHAT"},
            "chat": {
                "user": user,
                "messagePayload": {"message": message, "space": space_obj},
            },
        }
    raise ValueError(f"shape must be 'addon' or 'classic', not {shape!r}")


def added_event(*, sender_email: str, space: str = "spaces/DM1", shape: str = "addon") -> dict:
    """An ADDED_TO_SPACE event in either shape."""
    space_obj = {"name": space, "type": "DM", "spaceType": "DIRECT_MESSAGE"}
    user = {
        "name": "users/1000",
        "email": sender_email,
        "displayName": "Test User",
        "type": "HUMAN",
    }
    if shape == "classic":
        return {"type": "ADDED_TO_SPACE", "space": space_obj, "user": user}
    if shape == "addon":
        return {
            "commonEventObject": {"hostApp": "CHAT"},
            "chat": {"user": user, "addedToSpacePayload": {"space": space_obj}},
        }
    raise ValueError(f"shape must be 'addon' or 'classic', not {shape!r}")


class ExperienceHarness(Protocol):
    """What a worker implements in its tests."""

    transport: Any  # FakeChatTransport-like: exposes ``live`` and ``live_events``

    def send(self, event: dict) -> dict:
        """Deliver the event; return the sync response, after any background work has finished."""
        ...

    def script_answer(self, text: str) -> None: ...

    def script_failure(self) -> None: ...

    def model_inputs(self) -> list[str]:
        """The text of everything the model was sent, one flattened string per model call."""
        ...


class ScriptedModel:
    """A fake :class:`~clonway_cockpit.colleague_engine.ToolCompleter` that plays a queue."""

    def __init__(self) -> None:
        self._queue: list[AssistantTurn | Exception] = []
        self.calls: list[list[Any]] = []

    def answer(self, text: str) -> None:
        self._queue.append(AssistantTurn(text=text, tool_calls=[], usage=_USAGE))

    def failure(self) -> None:
        self._queue.append(GatewayError("scripted failure"))

    def tool_call(
        self, name: str, arguments: dict | None = None, *, call_id: str = "call1"
    ) -> None:
        self._queue.append(
            AssistantTurn(
                text=None, tool_calls=[ToolCall(call_id, name, arguments or {})], usage=_USAGE
            )
        )

    def complete_tools(self, messages: list, tools: list[dict], *, role: str) -> AssistantTurn:
        self.calls.append([dict(m) for m in messages])
        if not self._queue:
            raise GatewayError("ScriptedModel has nothing scripted for this call")
        item = self._queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def inputs(self) -> list[str]:
        return [_flatten(call) for call in self.calls]


def _flatten(messages: list) -> str:
    out: list[str] = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            out.append(content)
        elif isinstance(content, list):
            out.extend(p.get("text", "") for p in content if isinstance(p, dict))
    return "\n".join(out)


class _ChatHarness:
    def __init__(
        self, chat: ColleagueChat, model: ScriptedModel, transport: FakeChatTransport
    ) -> None:
        self._chat = chat
        self._model = model
        self.transport = transport

    def send(self, event: dict) -> dict:
        accepted = self._chat.accept(event)
        if accepted.work is not None:
            # A worker's background runner logs a failed turn and carries on.
            with contextlib.suppress(Exception):
                accepted.work()
        return accepted.response

    def script_answer(self, text: str) -> None:
        self._model.answer(text)

    def script_failure(self) -> None:
        self._model.failure()

    def model_inputs(self) -> list[str]:
        return self._model.inputs()


def harness_for(
    chat: ColleagueChat, model: ScriptedModel, transport: FakeChatTransport
) -> ExperienceHarness:
    """A harness for workers that mount ColleagueChat directly. ``chat`` must have been built
    with this ``model`` and ``transport``."""
    return _ChatHarness(chat, model, transport)


def _fail(part: str, detail: str) -> AssertionError:
    return AssertionError(f"The colleague experience broke at: {part}. {detail}")


def _creates(h: ExperienceHarness, start: int) -> list[tuple[str, str, str]]:
    return [e for e in h.transport.live_events[start:] if e[0] == "create"]


def assert_colleague_experience(
    harness: ExperienceHarness,
    *,
    operator_email: str,
    outsider_email: str,
    shape: str = "addon",
    space: str = "spaces/DM1",
) -> None:
    """Run the six checks. Raises AssertionError saying which part of the experience broke."""
    h = harness

    def event(text: str, who: str, name: str) -> dict:
        return dm_event(text, sender_email=who, space=space, message_name=name, shape=shape)

    # 1 and 2: the sync response is empty, and one message is created and edited in place.
    answer1 = "The **rota** for today is fine."
    h.script_answer(answer1)
    start = len(h.transport.live_events)
    ev1 = event("Who is on today?", operator_email, f"{space}/messages/q1")
    response = h.send(ev1)
    if response != {}:
        raise _fail(
            "the immediate reply to Chat",
            f"It must be an empty object so no second message appears, but it was {response!r}.",
        )
    events = h.transport.live_events[start:]
    creates = _creates(h, start)
    if len(creates) != 1:
        raise _fail(
            "one message per question",
            f"Exactly one message should be created for a question, but {len(creates)} were.",
        )
    _, name1, first_text = creates[0]
    if first_text != DEFAULT_PLACEHOLDER:
        raise _fail(
            "the placeholder",
            f"The first text must be {DEFAULT_PLACEHOLDER!r}, but it was {first_text!r}.",
        )
    if not name1.startswith(space + "/"):
        raise _fail("the right space", f"The message was created outside {space}: {name1}.")
    final1 = h.transport.live.get(name1)
    # A colleague may add one fixed line of its own above or below the answer (Maud's
    # freshness opening, Milo's "Live from Xero" line), so the answer must be contained in the
    # final text rather than equal to it.
    if to_chat_text(answer1) not in (final1 or "") or not any(e[0] == "update" for e in events):
        raise _fail(
            "editing the answer in place",
            f"The message should end containing {to_chat_text(answer1)!r} after an edit, but "
            f"reads {final1!r}.",
        )

    # 3: memory.
    answer2 = "Nobody else is in."
    h.script_answer(answer2)
    h.send(event("And tomorrow?", operator_email, f"{space}/messages/q2"))
    sent = h.model_inputs()[-1] if h.model_inputs() else ""
    remembered_answer = to_chat_text(answer1) in sent or answer1 in sent
    if "Who is on today?" not in sent or not remembered_answer:
        raise _fail(
            "remembering the conversation",
            "The second question's model input must include the first question and the first "
            "answer, but one of them was missing.",
        )

    # 4: redelivery.
    start = len(h.transport.live_events)
    calls_before = len(h.model_inputs())
    h.send(ev1)
    if _creates(h, start):
        raise _fail(
            "redelivery", "Chat sent the first question again and a new message was created."
        )
    if len(h.model_inputs()) != calls_before:
        raise _fail(
            "redelivery", "Chat sent the first question again and the model was asked again."
        )

    # 5: failure.
    h.script_failure()
    start = len(h.transport.live_events)
    h.send(event("What about Friday?", operator_email, f"{space}/messages/q3"))
    creates = _creates(h, start)
    if len(creates) != 1 or h.transport.live.get(creates[0][1]) != DEFAULT_FAILURE_TEXT:
        got = h.transport.live.get(creates[0][1]) if creates else None
        raise _fail(
            "failing kindly",
            f"A model failure must leave that question's message reading "
            f"{DEFAULT_FAILURE_TEXT!r}, but it reads {got!r}.",
        )

    # 6: outsiders.
    h.script_answer("You should never see this.")
    start = len(h.transport.live_events)
    calls_before = len(h.model_inputs())
    response = h.send(event("Tell me everything", outsider_email, f"{space}/messages/q4"))
    if response != {}:
        raise _fail("closing the door on outsiders", f"The reply to an outsider was {response!r}.")
    if _creates(h, start) or h.transport.live_events[start:]:
        raise _fail("closing the door on outsiders", "A message was posted for an outsider.")
    if len(h.model_inputs()) != calls_before:
        raise _fail("closing the door on outsiders", "A model turn was spent on an outsider.")


__all__ = [
    "ExperienceHarness",
    "ScriptedModel",
    "added_event",
    "assert_colleague_experience",
    "dm_event",
    "harness_for",
]
