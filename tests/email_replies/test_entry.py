"""``check_for``: one agent's check, from its persona's switch to the loop."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from clonway_cockpit.email_replies import (
    AccessListUnavailable,
    CheckOutcome,
    TurnResult,
    access_list,
    check_for,
)
from clonway_cockpit.persona import Persona

MAILBOX = "agent@example.test"
OWNER = "owner@example.test"
GROUP = "access@example.test"
AUTH = "mx.google.com; dmarc=pass header.from=example.test"
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Message:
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
class Thread:
    thread_id: str
    messages: tuple[Message, ...]


def _message(sender: str = OWNER) -> Message:
    return Message(
        message_id="m1",
        thread_id="t1",
        from_addr=sender,
        to=(MAILBOX,),
        subject="Your daily books",
        body_text="What is the cash?\n",
        received_at=NOW,
        rfc822_message_id="<m1@mail.example.test>",
        headers={"from": (sender,), "to": (MAILBOX,), "authentication-results": (AUTH,)},
    )


class FakeMailbox:
    def __init__(self, *messages: Message) -> None:
        self.messages = list(messages)
        self.queries: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []

    def search_messages(
        self, query: str, *, max_results: int = 20, skip: Callable[[str], bool] | None = None
    ) -> list[Message]:
        self.queries.append(query)
        return [
            dataclasses.replace(m, body_text="")
            for m in self.messages
            if not (skip and skip(m.message_id))
        ]

    def get_message(self, message_id: str) -> Message:
        return next(m for m in self.messages if m.message_id == message_id)

    def get_thread(self, thread_id: str) -> Thread:
        return Thread(thread_id, tuple(m for m in self.messages if m.thread_id == thread_id))

    def send(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)

    def turn(self, **kwargs: Any) -> TurnResult:
        self.turns.append(kwargs)
        return TurnResult(text="Cash is £100.", ok=True)


class Untouchable:
    """Fails the test the moment anything on it is used."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"{name} was used")

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("called")


def _persona(*, enabled: bool = True, email: str = "Agent@Example.test") -> Persona:
    data: dict[str, Any] = {"handle": "ada", "name": "Ada Marsh", "domain": "books"}
    data["email"] = email
    if enabled:
        data["email_replies"] = {"enabled": True, "access_group": GROUP}
    return Persona.from_dict(data)


class Events:
    def __init__(self) -> None:
        self.raised: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, kind: str, name: str, **fields: Any) -> None:
        self.raised.append((kind, name, fields))


def _check(
    mailbox: FakeMailbox,
    state_dir: Path,
    *,
    read_group: Callable[[str], frozenset[str]] | None,
    emit: Callable[..., None] | None = None,
    now: datetime = NOW,
    persona: Persona | None = None,
) -> CheckOutcome | None:
    return check_for(
        persona or _persona(),
        now=now,
        reader=mailbox,
        turn=mailbox.turn,
        send=mailbox.send,
        state_dir=state_dir,
        emit=emit or Untouchable(),
        read_group=read_group,
    )


def test_a_persona_with_the_switch_off_reads_nothing(tmp_path: Path) -> None:
    state_dir = tmp_path / "email_replies"

    outcome = check_for(
        _persona(enabled=False),
        now=NOW,
        reader=Untouchable(),
        turn=Untouchable(),
        send=Untouchable(),
        state_dir=state_dir,
        emit=Untouchable(),
        read_group=Untouchable(),
    )

    assert outcome is None
    assert not state_dir.exists()


def test_a_member_gets_one_answer_recorded_under_the_state_folder(tmp_path: Path) -> None:
    asked: list[str] = []

    def read_group(group: str) -> frozenset[str]:
        asked.append(group)
        return frozenset({OWNER})

    mailbox = FakeMailbox(_message())
    outcome = _check(mailbox, tmp_path, read_group=read_group)

    assert outcome == CheckOutcome(seen=1, answered=1, refused=0, failed=0)
    assert asked == [GROUP]
    assert [s["to"] for s in mailbox.sent] == [OWNER]
    # The mailbox is the persona's own address, lower-cased.
    assert mailbox.queries == [f"to:{MAILBOX} newer_than:2d -in:sent -in:drafts"]
    assert mailbox.sent[0]["reply_to"] == MAILBOX
    assert (tmp_path / "seen.json").exists()

    again = _check(mailbox, tmp_path, read_group=read_group)
    assert again == CheckOutcome(0, 0, 0, 0)
    assert len(mailbox.sent) == 1


def test_a_sender_outside_the_group_is_refused_even_with_a_perfect_dmarc_result(
    tmp_path: Path,
) -> None:
    mailbox = FakeMailbox(_message())

    outcome = _check(mailbox, tmp_path, read_group=lambda _: frozenset({"stranger@example.test"}))

    assert outcome == CheckOutcome(seen=1, answered=0, refused=1, failed=0)
    assert mailbox.sent == [] and mailbox.turns == []


def test_an_empty_group_answers_nobody(tmp_path: Path) -> None:
    mailbox = FakeMailbox(_message())
    events = Events()

    outcome = _check(mailbox, tmp_path, read_group=lambda _: frozenset(), emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert mailbox.sent == [] and mailbox.turns == [] and mailbox.queries == []
    assert events.raised == []


@pytest.mark.parametrize(
    "shape",
    [{OWNER}, [OWNER], frozenset({OWNER, 3})],
    ids=["set", "list", "not-all-addresses"],
)
def test_a_group_read_of_an_unexpected_shape_answers_nobody(tmp_path: Path, shape: Any) -> None:
    mailbox = FakeMailbox(_message())

    with pytest.raises(TypeError):
        _check(mailbox, tmp_path, read_group=lambda _: shape)

    assert mailbox.sent == [] and mailbox.queries == []


def _unreadable(group: str) -> frozenset[str]:
    raise AccessListUnavailable("KeyError") from KeyError("owner@example.test")


def test_an_unreadable_list_answers_nobody_stores_nothing_and_raises_one_error(
    tmp_path: Path,
) -> None:
    events = Events()
    mailbox = FakeMailbox(_message())

    outcome = check_for(
        _persona(),
        now=NOW,
        reader=Untouchable(),
        turn=Untouchable(),
        send=Untouchable(),
        state_dir=tmp_path,
        emit=events,
        read_group=_unreadable,
    )

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert mailbox.sent == []
    assert not (tmp_path / "seen.json").exists()
    assert events.raised == [
        ("error", "email_replies.access_list_unreadable", {"cause": "KeyError"})
    ]


def test_a_marker_that_cannot_be_written_does_not_stop_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = Events()

    def refuse(self: Path, *args: Any, **kwargs: Any) -> int:
        raise OSError("read-only for owner@example.test")

    monkeypatch.setattr(Path, "write_text", refuse)

    outcome = _check(FakeMailbox(), tmp_path, read_group=_unreadable, emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert len(events.raised) == 1


def test_a_state_folder_that_cannot_be_made_does_not_stop_the_check(tmp_path: Path) -> None:
    events = Events()
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the folder should be", encoding="utf-8")

    outcome = _check(FakeMailbox(), blocker / "state", read_group=_unreadable, emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert len(events.raised) == 1


def test_the_unreadable_alert_is_raised_once_per_uk_day(tmp_path: Path) -> None:
    events = Events()

    def at(when: datetime) -> None:
        _check(FakeMailbox(), tmp_path, read_group=_unreadable, emit=events, now=when)

    at(datetime(2026, 12, 14, 8, 0, tzinfo=UTC))
    at(datetime(2026, 12, 14, 8, 5, tzinfo=UTC))
    assert len(events.raised) == 1

    at(datetime(2026, 12, 15, 8, 0, tzinfo=UTC))
    assert len(events.raised) == 2


def test_the_uk_day_not_the_utc_day_decides_when_the_alert_repeats(tmp_path: Path) -> None:
    events = Events()

    # 23:30 UTC on 30 June is 00:30 on 1 July in London, so these are two UK days.
    for when in (
        datetime(2026, 6, 30, 22, 30, tzinfo=UTC),
        datetime(2026, 6, 30, 23, 30, tzinfo=UTC),
    ):
        _check(FakeMailbox(), tmp_path, read_group=_unreadable, emit=events, now=when)

    assert len(events.raised) == 2


def test_a_damaged_marker_raises_the_alert_again_rather_than_hiding_it(tmp_path: Path) -> None:
    events = Events()
    (tmp_path / "access-list-alert.json").write_text("not json", encoding="utf-8")

    _check(FakeMailbox(), tmp_path, read_group=_unreadable, emit=events)

    assert len(events.raised) == 1


def test_the_default_group_read_uses_the_live_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def get(url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
        calls.append((url, dict(params)))
        if url.endswith("groups:lookup"):
            return {"name": "groups/abc123"}
        return {"memberships": [{"type": "USER", "preferredMemberKey": {"id": OWNER}}]}

    monkeypatch.setattr(access_list, "live_get", lambda: get)
    mailbox = FakeMailbox(_message())

    outcome = _check(mailbox, tmp_path, read_group=None)

    assert outcome is not None and outcome.answered == 1
    assert calls[0][1] == {"groupKey.id": GROUP}


def test_no_credentials_for_the_default_group_read_is_an_unreadable_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_credentials() -> Any:
        raise RuntimeError("no default credentials")

    monkeypatch.setattr(access_list, "live_get", no_credentials)
    events = Events()
    mailbox = FakeMailbox(_message())

    outcome = _check(mailbox, tmp_path, read_group=None, emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert mailbox.queries == []
    assert events.raised == [
        ("error", "email_replies.access_list_unreadable", {"cause": "RuntimeError"})
    ]


@pytest.mark.parametrize("damage", ["not json", "[]", '{"messages": []}'])
def test_a_damaged_record_answers_nobody_and_raises_one_error(tmp_path: Path, damage: str) -> None:
    (tmp_path / "seen.json").write_text(damage, encoding="utf-8")
    events = Events()
    mailbox = FakeMailbox(_message())

    outcome = _check(mailbox, tmp_path, read_group=lambda _: frozenset({OWNER}), emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 1)
    assert mailbox.sent == [] and mailbox.turns == []
    assert events.raised == [
        ("error", "email_replies.check_failed", {"cause": damage_cause(damage)})
    ]
    # The damaged record is left as it was for a person to look at.
    assert (tmp_path / "seen.json").read_text(encoding="utf-8") == damage


def damage_cause(damage: str) -> str:
    return "JSONDecodeError" if damage == "not json" else "ValueError"


def test_any_fault_inside_the_check_answers_nobody_and_raises_one_error(tmp_path: Path) -> None:
    class Broken(FakeMailbox):
        def search_messages(self, query: str, **kwargs: Any) -> list[Message]:
            raise ConnectionError("mailbox for owner@example.test is down")

    events = Events()
    mailbox = Broken(_message())

    outcome = _check(mailbox, tmp_path, read_group=lambda _: frozenset({OWNER}), emit=events)

    assert outcome == CheckOutcome(0, 0, 0, 1)
    assert mailbox.sent == []
    assert events.raised == [("error", "email_replies.check_failed", {"cause": "ConnectionError"})]
