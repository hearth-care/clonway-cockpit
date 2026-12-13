"""The scheduled check: what it reads, whom it refuses, and that it answers once."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from clonway_cockpit.email_replies.check import (
    EMPTY_REPLY_SENTENCE,
    FAILED_SENTENCE,
    CheckOutcome,
    TurnResult,
    run,
)
from clonway_cockpit.email_replies.store import SeenStore


# A worker's own message types, shaped as a worker's Gmail reader defines them, so the check is
# shown to take them as they are, with no conversion.
@dataclass(frozen=True)
class AttachmentRef:
    filename: str
    mime_type: str
    attachment_id: str
    size: int = 0


@dataclass(frozen=True)
class Message:
    message_id: str
    thread_id: str
    from_addr: str
    to: tuple[str, ...]
    subject: str
    body_text: str
    received_at: datetime
    labels: tuple[str, ...] = ()
    attachments: tuple[AttachmentRef, ...] = ()
    rfc822_message_id: str = ""
    headers: Mapping[str, tuple[str, ...]] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class Thread:
    thread_id: str
    messages: tuple[Message, ...]
    latest: Message

    @classmethod
    def from_messages(cls, messages: list[Message]) -> Thread:
        ordered = sorted(messages, key=lambda m: m.received_at)
        return cls(thread_id=ordered[0].thread_id, messages=tuple(ordered), latest=ordered[-1])


MAILBOX = "agent@example.test"
OWNER = "owner@example.test"
ALLOWED = frozenset({OWNER})
PLUS_ADDRESSED = "agent+daily.20261213.0123456789abcdef@example.test"
PASS = (
    "mx.google.com; dkim=pass header.i=@example.test; dmarc=pass (p=NONE) header.from=example.test"
)
FAIL = "mx.google.com; dkim=fail; dmarc=fail (p=NONE) header.from=example.test"
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

ANSWER = "Cash is £100."
REPLY_BODY = (
    "What is the cash position?\n\n"
    "On Sun, 13 Dec 2026 at 07:05, Agent <agent@example.test> wrote:\n"
    "> Good morning. Cash today: £100\n"
)


def _message(
    message_id: str = "m1",
    *,
    thread_id: str = "t1",
    sender: str = f"Ada Marsh <{OWNER}>",
    to: str = MAILBOX,
    body: str = REPLY_BODY,
    subject: str = "Your daily books",
    extra: dict[str, tuple[str, ...]] | None = None,
    auth: tuple[str, ...] = (PASS,),
) -> Message:
    headers: dict[str, tuple[str, ...]] = {
        "from": (sender,),
        "to": (to,),
        "subject": (subject,),
        "message-id": (f"<{message_id}@mail.example.test>",),
        "authentication-results": auth,
    }
    headers.update(extra or {})
    return Message(
        message_id=message_id,
        thread_id=thread_id,
        from_addr=sender,
        to=(to,),
        subject=subject,
        body_text=body,
        received_at=NOW - timedelta(minutes=2),
        rfc822_message_id=f"<{message_id}@mail.example.test>",
        headers=headers,
    )


def _agent_message(message_id: str, thread_id: str, *, in_reply_to: str) -> Message:
    return Message(
        message_id=message_id,
        thread_id=thread_id,
        from_addr=f"Agent <{MAILBOX}>",
        to=(OWNER,),
        subject="Re: Your daily books",
        body_text="Cash is £100.",
        received_at=NOW,
        rfc822_message_id=f"<{message_id}@mail.example.test>",
        headers={"from": (f"Agent <{MAILBOX}>",), "in-reply-to": (in_reply_to,)},
    )


class StubMailbox:
    def __init__(self, *messages: Message) -> None:
        self.messages = list(messages)
        self.queries: list[str] = []
        self.bodies_fetched: list[str] = []
        self.agent_answers: dict[
            str, list[str]
        ] = {}  # thread id -> Message-IDs the agent replied to
        self.threads_read: list[str] = []

    def get_thread(self, thread_id: str) -> Thread:
        self.threads_read.append(thread_id)
        own = [m for m in self.messages if m.thread_id == thread_id]
        answers = [
            _agent_message(f"a{i}", thread_id, in_reply_to=rfc)
            for i, rfc in enumerate(self.agent_answers.get(thread_id, []))
        ]
        return Thread.from_messages([*own, *answers])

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
        self.bodies_fetched.append(message_id)
        return next(m for m in self.messages if m.message_id == message_id)


class Recorder:
    def __init__(self, reply: str = ANSWER, *, ok: bool = True) -> None:
        self.turns: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self._reply = reply
        self._ok = ok

    def turn(self, **kwargs: Any) -> TurnResult:
        self.turns.append(kwargs)
        return TurnResult(text=self._reply, ok=self._ok)

    def send(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)


def _no_events(kind: str, name: str, **fields: Any) -> None:
    raise AssertionError(f"unexpected event {kind} {name}")


def _run(
    mailbox: StubMailbox,
    rec: Recorder,
    store: SeenStore,
    *,
    now: datetime = NOW,
    allowed: frozenset[str] = ALLOWED,
    emit: Callable[..., None] = _no_events,
) -> CheckOutcome:
    return run(
        now=now,
        reader=mailbox,
        turn=rec.turn,
        send=rec.send,
        store=store,
        allowed=allowed,
        mailbox=MAILBOX,
        emit=emit,
    )


@pytest.fixture
def store(tmp_path: Path) -> SeenStore:
    return SeenStore(tmp_path / "email_replies" / "seen.json")


def test_the_search_asks_for_mail_to_the_mailbox_not_sent_not_drafts(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox()
    _run(mailbox, Recorder(), store)
    assert mailbox.queries == [f"to:{MAILBOX} newer_than:2d -in:sent -in:drafts"]


def test_a_good_reply_gets_one_threaded_answer_to_the_sender(store: SeenStore) -> None:
    mailbox = StubMailbox(_message(extra={"references": ("<first@mail.example.test>",)}))
    rec = Recorder()
    outcome = _run(mailbox, rec, store)

    assert outcome == CheckOutcome(seen=1, answered=1, refused=0, failed=0)
    (sent,) = rec.sent
    assert sent["to"] == OWNER
    assert sent["subject"] == "Re: Your daily books"
    assert sent["body"] == ANSWER
    assert sent["thread_id"] == "t1"
    assert sent["in_reply_to"] == "<m1@mail.example.test>"
    assert sent["references"] == "<first@mail.example.test> <m1@mail.example.test>"
    (turn,) = rec.turns
    assert turn["own_words"] == "What is the cash position?"
    assert "Cash today: £100" in turn["quoted"]
    assert turn["thread_id"] == "t1"
    assert turn["user_email"] == OWNER


def test_a_subject_already_starting_with_re_is_not_prefixed_again(store: SeenStore) -> None:
    rec = Recorder()
    _run(StubMailbox(_message(subject="RE: Your daily books")), rec, store)
    assert rec.sent[0]["subject"] == "RE: Your daily books"


def test_the_answer_goes_to_the_from_address_never_to_a_reply_to(store: SeenStore) -> None:
    rec = Recorder()
    mailbox = StubMailbox(_message(extra={"reply-to": ("elsewhere@example.test",)}))
    _run(mailbox, rec, store)
    assert [s["to"] for s in rec.sent] == [OWNER]


# --- Review focus ---------------------------------------------------------------------------


def test_a_forged_sender_that_failed_dmarc_is_refused_and_never_reaches_the_model(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message(auth=(FAIL,)))
    rec = Recorder()
    outcome = _run(mailbox, rec, store)

    assert outcome == CheckOutcome(seen=1, answered=0, refused=1, failed=0)
    assert rec.turns == []
    assert rec.sent == []
    assert mailbox.bodies_fetched == []


def test_a_message_with_no_authentication_result_is_refused(store: SeenStore) -> None:
    rec = Recorder()
    _run(StubMailbox(_message(auth=())), rec, store)
    assert rec.turns == [] and rec.sent == []


def test_a_refused_message_is_recorded_with_its_reason_and_not_looked_at_again(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message(auth=(FAIL,)))
    _run(mailbox, Recorder(), store)
    saved = store._path.read_text()
    assert "not_authenticated" in saved
    again = _run(mailbox, Recorder(), store, now=NOW + timedelta(minutes=5))
    assert again == CheckOutcome(0, 0, 0, 0)


def test_mail_to_another_address_is_not_addressed_to_the_agent_and_is_not_recorded(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message(to="someone@example.test"))
    rec = Recorder()
    outcome = _run(mailbox, rec, store)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert rec.turns == [] and rec.sent == []
    assert mailbox.bodies_fetched == []
    assert not store._path.exists()


def test_cc_only_mail_never_has_its_body_fetched(
    store: SeenStore,
) -> None:
    message = _message(to="someone@example.test", extra={"cc": (f"Agent <{MAILBOX}>",)})
    mailbox = StubMailbox(message)
    rec = Recorder()
    outcome = _run(mailbox, rec, store)

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert rec.turns == [] and rec.sent == []
    assert mailbox.bodies_fetched == []
    assert not store._path.exists()


def test_a_fresh_email_to_the_plain_address_is_answered_once_to_the_from_address_only(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(
        _message(body="What is the cash position?\n", extra={"cc": ("other@example.test",)})
    )
    rec = Recorder()
    first = _run(mailbox, rec, store)
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=5))

    assert first == CheckOutcome(seen=1, answered=1, refused=0, failed=0)
    assert [s["to"] for s in rec.sent] == [OWNER]
    assert [t["own_words"] for t in rec.turns] == ["What is the cash position?"]


def test_a_reply_to_a_plus_addressed_mailbox_is_still_answered(
    store: SeenStore,
) -> None:
    rec = Recorder()
    _run(StubMailbox(_message(to=PLUS_ADDRESSED)), rec, store)
    assert len(rec.sent) == 1


def test_the_same_message_seen_on_two_runs_is_answered_once(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    rec = Recorder()
    _run(mailbox, rec, store)
    second = _run(mailbox, rec, store, now=NOW + timedelta(minutes=5))

    assert len(rec.sent) == 1
    assert len(rec.turns) == 1
    assert second.answered == 0


def test_a_run_that_died_after_the_model_answered_but_before_the_send_answers_once(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message())
    rec = Recorder()

    def dies(**_: Any) -> None:
        raise SystemExit("process killed")  # not an Exception: nothing in the check may catch it

    first = Recorder()
    with pytest.raises(SystemExit):
        run(
            now=NOW,
            reader=mailbox,
            turn=first.turn,
            send=dies,
            store=store,
            allowed=ALLOWED,
            mailbox=MAILBOX,
            emit=_no_events,
        )
    assert len(first.turns) == 1 and first.sent == []

    # Still inside the claim's fifteen minutes: another run leaves it alone.
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=5))
    assert rec.turns == [] and rec.sent == []

    # Past them, the next run answers it, and only once.
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=16))
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=21))
    assert len(rec.sent) == 1


@pytest.mark.parametrize(
    "body",
    [
        "",
        "   \n\n",
        "> Good morning. Cash today: £100\n> Anything else?\n",
        "On Sun, 13 Dec 2026 at 07:05, Agent <agent@example.test> wrote:\n> Cash: £100\n",
    ],
    ids=["empty", "blank", "only-quoted", "attribution-and-quote"],
)
def test_an_empty_or_quote_only_reply_gets_one_short_question_and_no_model_turn(
    store: SeenStore, body: str
) -> None:
    rec = Recorder()
    outcome = _run(StubMailbox(_message(body=body)), rec, store)

    assert rec.turns == []
    assert [s["body"] for s in rec.sent] == [EMPTY_REPLY_SENTENCE]
    assert (
        EMPTY_REPLY_SENTENCE
        == "I didn't find a question in your reply. What would you like me to look at?"
    )
    assert outcome.answered == 1


# --- The gate's other refusals reach the check ---------------------------------------------


@pytest.mark.parametrize(
    ("sender", "extra", "reason"),
    [
        ("Eve <stranger@example.test>", None, "not_allowed"),
        (f"Agent <{MAILBOX}>", None, "from_self"),
        (OWNER, {"auto-submitted": ("auto-replied",)}, "auto_reply"),
    ],
)
def test_other_refusals_get_no_answer_and_no_model_turn(
    store: SeenStore, sender: str, extra: dict[str, tuple[str, ...]] | None, reason: str
) -> None:
    rec = Recorder()
    outcome = _run(StubMailbox(_message(sender=sender, extra=extra)), rec, store)
    assert outcome.refused == 1
    assert rec.turns == [] and rec.sent == []
    assert reason in store._path.read_text()


def test_the_eleventh_answer_to_a_thread_in_a_uk_day_is_refused(store: SeenStore) -> None:
    for i in range(10):
        store.answered(f"old{i}", "t1", NOW)
    rec = Recorder()
    outcome = _run(StubMailbox(_message()), rec, store)
    assert outcome.refused == 1
    assert rec.sent == []
    assert "too_many" in store._path.read_text()


def test_another_thread_is_not_held_back_by_a_busy_one(store: SeenStore) -> None:
    for i in range(10):
        store.answered(f"old{i}", "t1", NOW)
    rec = Recorder()
    _run(StubMailbox(_message("m9", thread_id="t2")), rec, store)
    assert len(rec.sent) == 1


# --- Failures -------------------------------------------------------------------------------


def test_a_turn_failure_leaves_the_message_for_the_next_run(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    failing = Recorder(ok=False)
    first = _run(mailbox, failing, store)
    assert first == CheckOutcome(seen=1, answered=0, refused=0, failed=1)
    assert failing.sent == []

    working = Recorder()
    second = _run(mailbox, working, store, now=NOW + timedelta(minutes=5))
    assert second.answered == 1
    assert working.sent[0]["body"] == ANSWER


def test_a_turn_that_raises_is_a_failure_not_a_crash(store: SeenStore) -> None:
    rec = Recorder()

    def boom(**_: Any) -> TurnResult:
        raise RuntimeError("model down")

    outcome = run(
        now=NOW,
        reader=StubMailbox(_message()),
        turn=boom,
        send=rec.send,
        store=store,
        allowed=ALLOWED,
        mailbox=MAILBOX,
        emit=_no_events,
    )
    assert outcome.failed == 1 and rec.sent == []


def test_the_third_failure_sends_the_fixed_sentence_and_nothing_more_after(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message())
    failing = Recorder(ok=False)
    for minutes in (0, 5):
        _run(mailbox, failing, store, now=NOW + timedelta(minutes=minutes))
    assert failing.sent == []

    third = _run(mailbox, failing, store, now=NOW + timedelta(minutes=10))
    assert [s["body"] for s in failing.sent] == [FAILED_SENTENCE]
    assert (
        FAILED_SENTENCE == "I couldn't answer this one. Ask me again in Chat, or reply once more."
    )
    assert failing.sent[0]["to"] == OWNER and failing.sent[0]["thread_id"] == "t1"
    assert third.failed == 1

    _run(mailbox, failing, store, now=NOW + timedelta(hours=1))
    assert len(failing.turns) == 3 and len(failing.sent) == 1


class _AcceptsThenRaises(Recorder):
    """Gmail takes the message but the response is lost: the call is recorded, then raises."""

    def send(self, **kwargs: Any) -> None:
        super().send(**kwargs)
        raise RuntimeError("response lost")


def test_a_send_that_raises_after_gmail_accepted_it_is_not_sent_again(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    flaky = _AcceptsThenRaises()
    first = _run(mailbox, flaky, store)
    assert first.failed == 1 and len(flaky.sent) == 1

    mailbox.agent_answers["t1"] = ["<m1@mail.example.test>"]
    later = Recorder()
    second = _run(mailbox, later, store, now=NOW + timedelta(minutes=5))

    assert later.sent == [] and later.turns == []
    assert mailbox.threads_read == ["t1"]
    assert second.answered == 0
    # And it stays settled.
    _run(mailbox, later, store, now=NOW + timedelta(hours=1))
    assert later.sent == [] and later.turns == [] and mailbox.threads_read == ["t1"]


def test_a_send_that_raises_with_no_answer_in_the_thread_gets_one_fixed_sentence_only(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message())
    refuses = Recorder()

    def never_arrives(**_: Any) -> None:
        raise RuntimeError("gmail 500")

    run(
        now=NOW,
        reader=mailbox,
        turn=refuses.turn,
        send=never_arrives,
        store=store,
        allowed=ALLOWED,
        mailbox=MAILBOX,
        emit=_no_events,
    )
    later = Recorder()
    _run(mailbox, later, store, now=NOW + timedelta(minutes=5))
    assert later.turns == []
    assert [s["body"] for s in later.sent] == [FAILED_SENTENCE]
    _run(mailbox, later, store, now=NOW + timedelta(hours=1))
    assert len(later.sent) == 1


class _AnsweredFailsOnce(SeenStore):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.raised = False

    def answered(self, message_id: str, thread_id: str, now: datetime) -> None:
        if not self.raised:
            self.raised = True
            raise OSError("state write failed")
        super().answered(message_id, thread_id, now)


def test_a_failure_to_record_a_good_send_does_not_produce_a_second_answer(
    tmp_path: Path,
) -> None:
    store = _AnsweredFailsOnce(tmp_path / "email_replies" / "seen.json")
    mailbox = StubMailbox(_message())
    first = Recorder()
    _run(mailbox, first, store)
    assert len(first.sent) == 1

    mailbox.agent_answers["t1"] = ["<m1@mail.example.test>"]
    later = Recorder()
    _run(mailbox, later, store, now=NOW + timedelta(minutes=16))
    _run(mailbox, later, store, now=NOW + timedelta(minutes=40))
    assert later.sent == [] and later.turns == []


def test_a_sending_mark_with_no_answer_in_the_thread_gets_one_fixed_sentence_and_no_turn(
    store: SeenStore,
) -> None:
    # A run that died after marking the send: nothing else was recorded.
    mailbox = StubMailbox(_message())
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    rec = Recorder()

    still_running = _run(mailbox, rec, store, now=NOW + timedelta(minutes=5))
    assert still_running.answered == 0 and still_running.failed == 0 and rec.sent == []

    _run(mailbox, rec, store, now=NOW + timedelta(minutes=16))
    assert rec.turns == []
    assert [s["body"] for s in rec.sent] == [FAILED_SENTENCE]
    assert rec.sent[0]["to"] == OWNER and rec.sent[0]["thread_id"] == "t1"
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=40))
    assert len(rec.sent) == 1


def test_a_sending_mark_whose_answer_is_in_the_thread_is_recorded_and_not_re_sent(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message())
    mailbox.agent_answers["t1"] = ["<m1@mail.example.test>"]
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    rec = Recorder()
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=16))
    assert rec.sent == [] and rec.turns == []
    assert store.is_settled("m1")


def test_an_agent_message_in_the_thread_replying_to_something_else_is_not_the_answer(
    store: SeenStore,
) -> None:
    mailbox = StubMailbox(_message())
    mailbox.agent_answers["t1"] = ["<some-other@mail.example.test>"]
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    rec = Recorder()
    _run(mailbox, rec, store, now=NOW + timedelta(minutes=16))
    assert [s["body"] for s in rec.sent] == [FAILED_SENTENCE]


def _fail_the_model(mailbox: StubMailbox, store: SeenStore, minutes: int) -> None:
    _run(mailbox, Recorder(ok=False), store, now=NOW + timedelta(minutes=minutes))


def test_a_started_send_is_settled_even_when_it_is_the_third_failure(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    _fail_the_model(mailbox, store, 0)
    _fail_the_model(mailbox, store, 5)

    def never_arrives(**_: Any) -> None:
        raise RuntimeError("gmail 500")

    run(
        now=NOW + timedelta(minutes=10),
        reader=mailbox,
        turn=Recorder().turn,
        send=never_arrives,
        store=store,
        allowed=ALLOWED,
        mailbox=MAILBOX,
        emit=_no_events,
    )

    fourth = Recorder()
    _run(mailbox, fourth, store, now=NOW + timedelta(minutes=15))
    assert fourth.turns == []
    assert [s["body"] for s in fourth.sent] == [FAILED_SENTENCE]
    assert store.is_settled("m1")

    fifth = Recorder()
    _run(mailbox, fifth, store, now=NOW + timedelta(minutes=20))
    assert fifth.sent == [] and fifth.turns == []


def test_a_message_with_a_started_send_is_not_settled_until_it_is_recorded(
    store: SeenStore,
) -> None:
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    for minute in (1, 2, 3):
        store.failed("m1", NOW + timedelta(minutes=minute))
    assert not store.is_settled("m1")
    store.answered("m1", "t1", NOW)
    assert store.is_settled("m1")


def test_an_unreadable_thread_is_tried_three_times_then_given_up_with_one_error_event(
    store: SeenStore,
) -> None:
    events: list[tuple[str, str, dict[str, Any]]] = []
    mailbox = StubMailbox(_message())
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)

    def unreadable(thread_id: str) -> Thread:
        raise RuntimeError("gmail down")

    mailbox.get_thread = unreadable  # type: ignore[method-assign]
    rec = Recorder()
    for i in range(1, 6):
        _run(
            mailbox,
            rec,
            store,
            now=NOW + timedelta(minutes=15 * i),
            emit=lambda kind, name, **kw: events.append((kind, name, kw)),
        )

    assert rec.sent == [] and rec.turns == []
    assert events == [
        (
            "error",
            "email_replies.thread_unreadable",
            {"message_id": "m1", "error": "RuntimeError"},
        )
    ]
    assert store.is_settled("m1")


def test_an_unreadable_thread_sends_nothing_and_is_looked_at_again(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)

    def unreadable(thread_id: str) -> Thread:
        raise RuntimeError("gmail down")

    mailbox.get_thread = unreadable  # type: ignore[method-assign]
    rec = Recorder()
    outcome = _run(mailbox, rec, store, now=NOW + timedelta(minutes=16))
    assert rec.sent == [] and rec.turns == []
    assert outcome.failed == 1


def test_the_apology_after_three_model_failures_is_not_sent_twice(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    failing = Recorder(ok=False)
    for minutes in (0, 5, 10, 15, 60):
        _run(mailbox, failing, store, now=NOW + timedelta(minutes=minutes))
    assert [s["body"] for s in failing.sent] == [FAILED_SENTENCE]


# --- Nothing configured ---------------------------------------------------------------------


def test_without_anyone_allowed_the_check_does_nothing_and_says_so(
    store: SeenStore, caplog: pytest.LogCaptureFixture
) -> None:
    mailbox = StubMailbox(_message())
    rec = Recorder()
    with caplog.at_level(logging.INFO, logger="clonway_cockpit.email_replies.check"):
        outcome = _run(mailbox, rec, store, allowed=frozenset())

    assert outcome == CheckOutcome(0, 0, 0, 0)
    assert mailbox.queries == [] and rec.sent == [] and rec.turns == []
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 1 and "access list is empty" in lines[0]


def test_logs_carry_ids_and_reasons_but_no_address_subject_or_words(
    store: SeenStore, caplog: pytest.LogCaptureFixture
) -> None:
    messages = [
        _message("m1", auth=(FAIL,), subject="Secret subject"),
        _message("m2", body="Tell me the secret figure\n"),
    ]
    with caplog.at_level(logging.DEBUG):
        _run(StubMailbox(*messages), Recorder(reply="Secret answer"), store)
    text = "\n".join(r.getMessage() for r in caplog.records)
    for private in ("owner@example.test", "Ada Marsh", "Secret", "secret figure", "£100"):
        assert private not in text


def test_the_answer_carries_the_plain_mailbox_address_as_its_reply_to(
    store: SeenStore,
) -> None:
    rec = Recorder()
    _run(StubMailbox(_message()), rec, store)
    assert rec.sent[0]["reply_to"] == MAILBOX


def test_the_apology_after_three_failures_also_carries_the_reply_to(store: SeenStore) -> None:
    mailbox = StubMailbox(_message())
    failing = Recorder(ok=False)
    for minutes in (0, 5, 10):
        _run(mailbox, failing, store, now=NOW + timedelta(minutes=minutes))
    assert failing.sent[0]["reply_to"] == MAILBOX
