"""The email-reply check every worker's wiring must pass.

A worker's tests call :func:`run_email_reply_conformance` with a ``make`` function that runs the
worker's own wiring once for a :class:`Scenario` and returns what
:func:`~clonway_cockpit.email_replies.check_for` returned. The kit supplies a fake mailbox, a fake
send, a fake turn, a fake access-group read, a fresh record folder and an event recorder, and
checks five promises against them. Each failure says in plain English which promise broke. See
``docs/email-replies.md``.

A worker that loads its own persona file points it at the kit's addresses with
``dataclasses.replace(persona, email=scenario.mailbox,
email_replies=EmailRepliesSwitch(True, scenario.access_group))``.
"""

from __future__ import annotations

import dataclasses
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from clonway_cockpit.email_replies.access_list import AccessListUnavailable
from clonway_cockpit.email_replies.check import CheckOutcome, Turn, TurnResult
from clonway_cockpit.persona import EmailRepliesSwitch, Persona

MAILBOX: Final = "agent@example.test"
MEMBER: Final = "owner@example.test"
STRANGER: Final = "stranger@example.test"
ACCESS_GROUP: Final = "access@example.test"
ANSWER: Final = "Here is the answer to your question."
_NOW: Final = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
_PASSING_AUTH: Final = "mx.google.com; dmarc=pass header.from=example.test"


@dataclass(frozen=True)
class KitMessage:
    message_id: str
    thread_id: str
    from_addr: str
    to: tuple[str, ...]
    subject: str
    body_text: str
    received_at: datetime
    rfc822_message_id: str = ""
    headers: Mapping[str, tuple[str, ...]] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class KitThread:
    thread_id: str
    messages: tuple[KitMessage, ...]


class KitMailbox:
    """A mailbox in memory that records every search, body read and send."""

    def __init__(self, *messages: KitMessage) -> None:
        self.messages = list(messages)
        self.searches: list[str] = []
        self.bodies_read: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []

    def search_messages(
        self, query: str, *, max_results: int = 50, skip: Callable[[str], bool] | None = None
    ) -> list[KitMessage]:
        self.searches.append(query)
        return [
            dataclasses.replace(m, body_text="")
            for m in self.messages
            if not (skip and skip(m.message_id))
        ][:max_results]

    def get_message(self, message_id: str) -> KitMessage:
        self.bodies_read.append(message_id)
        return next(m for m in self.messages if m.message_id == message_id)

    def get_thread(self, thread_id: str) -> KitThread:
        return KitThread(thread_id, tuple(m for m in self.messages if m.thread_id == thread_id))

    def send(self, **fields: Any) -> None:
        self.sent.append(fields)

    def turn(self, **fields: Any) -> TurnResult:
        self.turns.append(fields)
        return TurnResult(ANSWER, ok=True)


class EventRecorder:
    def __init__(self) -> None:
        self.raised: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, kind: str, name: str, **fields: Any) -> None:
        self.raised.append((kind, name, fields))

    def names(self) -> list[str]:
        return [name for kind, name, _ in self.raised if kind == "error"]


@dataclass(frozen=True)
class Scenario:
    """Everything one run of the worker's wiring should be handed."""

    name: str
    persona: Persona
    mailbox: str
    access_group: str
    now: datetime
    reader: KitMailbox
    send: Callable[..., Any]
    turn: Turn
    state_dir: Path
    emit: Callable[..., None]
    read_group: Callable[[str], frozenset[str]]


def _message(sender: str, message_id: str) -> KitMessage:
    return KitMessage(
        message_id=message_id,
        thread_id=f"thread-{message_id}",
        from_addr=sender,
        to=(MAILBOX,),
        subject="A question",
        body_text="What is on today?\n",
        received_at=_NOW,
        rfc822_message_id=f"<{message_id}@mail.example.test>",
        headers={
            "from": (sender,),
            "to": (MAILBOX,),
            "subject": ("A question",),
            "authentication-results": (_PASSING_AUTH,),
        },
    )


def _members(group: str) -> frozenset[str]:
    if group != ACCESS_GROUP:
        raise AccessListUnavailable(f"the kit only knows its own group, not {group!r}")
    return frozenset({MEMBER})


def _unreadable(group: str) -> frozenset[str]:
    raise AccessListUnavailable("PermissionError") from PermissionError("no access")


def _persona() -> Persona:
    return Persona(
        handle="kit",
        name="Ada Marsh",
        domain="the conformance kit",
        email=MAILBOX,
        email_replies=EmailRepliesSwitch(enabled=True, access_group=ACCESS_GROUP),
    )


def _scenario(
    name: str,
    state_dir: Path,
    mailbox: KitMailbox,
    events: EventRecorder,
    read_group: Callable[[str], frozenset[str]] = _members,
) -> Scenario:
    return Scenario(
        name=name,
        persona=_persona(),
        mailbox=MAILBOX,
        access_group=ACCESS_GROUP,
        now=_NOW,
        reader=mailbox,
        send=mailbox.send,
        turn=mailbox.turn,
        state_dir=state_dir,
        emit=events,
        read_group=read_group,
    )


def _fail(part: str, detail: str) -> AssertionError:
    return AssertionError(f"The email-reply check broke at: {part}. {detail}")


def _sent_to(mailbox: KitMailbox) -> list[str]:
    return [str(s.get("to")) for s in mailbox.sent]


def _stranger(make: Callable[[Scenario], CheckOutcome | None], root: Path) -> None:
    part = "a stranger gets nothing"
    mailbox = KitMailbox(_message(STRANGER, "stranger-1"))
    make(_scenario(part, root / "stranger", mailbox, EventRecorder()))
    if mailbox.sent:
        raise _fail(
            part, f"A message from a sender outside the group was answered: {mailbox.sent}."
        )
    if mailbox.turns:
        raise _fail(part, "The model was asked about a message from outside the group.")
    if mailbox.bodies_read:
        raise _fail(part, "The body of a message from outside the group was read.")


def _member_then_again(make: Callable[[Scenario], CheckOutcome | None], root: Path) -> None:
    part = "a member gets one answer"
    message = _message(MEMBER, "member-1")
    mailbox = KitMailbox(message)
    state_dir = root / "member"
    outcome = make(_scenario(part, state_dir, mailbox, EventRecorder()))
    if _sent_to(mailbox) != [MEMBER]:
        raise _fail(
            part,
            f"A member's message should get exactly one answer, to {MEMBER}, but the answers "
            f"went to {_sent_to(mailbox)}.",
        )
    sent = mailbox.sent[0]
    if sent.get("thread_id") != message.thread_id:
        raise _fail(part, "The answer was not sent in the member's own thread.")
    if sent.get("in_reply_to") != message.rfc822_message_id:
        raise _fail(part, "The answer does not say which message it replies to.")
    if sent.get("reply_to") != MAILBOX:
        raise _fail(part, f"The answer should ask for replies at {MAILBOX}.")
    if sent.get("body") != ANSWER:
        raise _fail(part, "The answer sent is not the turn's answer.")
    if outcome is None or outcome.answered != 1:
        raise _fail(part, f"The check should report one answer, but returned {outcome!r}.")

    part = "a second run answers nothing more"
    again = make(_scenario(part, state_dir, mailbox, EventRecorder()))
    if len(mailbox.sent) != 1:
        raise _fail(
            part,
            f"Running the check again with the same record sent {len(mailbox.sent) - 1} more "
            "answers to a message already answered.",
        )
    if len(mailbox.turns) != 1:
        raise _fail(part, "The model was asked again about a message already answered.")
    if again is None or again.answered != 0:
        raise _fail(part, f"The second run should report no answers, but returned {again!r}.")


def _unreadable_list(make: Callable[[Scenario], CheckOutcome | None], root: Path) -> None:
    part = "an unreadable list answers nobody"
    mailbox = KitMailbox(_message(MEMBER, "member-2"))
    events = EventRecorder()
    state_dir = root / "unreadable"
    make(_scenario(part, state_dir, mailbox, events, read_group=_unreadable))
    if mailbox.sent or mailbox.turns:
        raise _fail(part, "A message was answered while the access group could not be read.")
    if mailbox.searches:
        raise _fail(part, "The mailbox was searched while the access group could not be read.")
    if (state_dir / "seen.json").exists():
        raise _fail(part, "The record was written while the access group could not be read.")
    if "email_replies.access_list_unreadable" not in events.names():
        raise _fail(
            part,
            "No email_replies.access_list_unreadable error event was raised, so nobody would "
            "know the check has stopped answering.",
        )


def _damaged_record(make: Callable[[Scenario], CheckOutcome | None], root: Path) -> None:
    part = "a damaged record answers nobody"
    mailbox = KitMailbox(_message(MEMBER, "member-3"))
    events = EventRecorder()
    state_dir = root / "damaged"
    state_dir.mkdir(parents=True)
    damage = "{ this record is damaged"
    (state_dir / "seen.json").write_text(damage, encoding="utf-8")
    try:
        make(_scenario(part, state_dir, mailbox, events))
    except Exception as exc:  # noqa: BLE001 — the promise is a quiet stop with an event
        raise _fail(part, f"The check raised {type(exc).__name__} instead of stopping.") from exc
    if mailbox.sent or mailbox.turns:
        raise _fail(
            part,
            "A message was answered with a damaged record, so every message in the search "
            "window could be answered a second time.",
        )
    if (state_dir / "seen.json").read_text(encoding="utf-8") != damage:
        raise _fail(part, "The damaged record was replaced instead of being left for a person.")
    if "email_replies.check_failed" not in events.names():
        raise _fail(part, "No email_replies.check_failed error event was raised.")


def run_email_reply_conformance(make: Callable[[Scenario], CheckOutcome | None]) -> None:
    """Run the five promises against ``make``; raise ``AssertionError`` naming the first broken."""
    with tempfile.TemporaryDirectory(prefix="email-replies-kit-") as tmp:
        root = Path(tmp)
        _stranger(make, root)
        _member_then_again(make, root)
        _unreadable_list(make, root)
        _damaged_record(make, root)


__all__ = [
    "ACCESS_GROUP",
    "ANSWER",
    "MAILBOX",
    "MEMBER",
    "STRANGER",
    "EventRecorder",
    "KitMailbox",
    "Scenario",
    "run_email_reply_conformance",
]
