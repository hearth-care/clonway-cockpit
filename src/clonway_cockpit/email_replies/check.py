"""The scheduled check: read the agent's mailbox, answer allowed senders' mail, once each.

Everything past a message's headers is read only for a message the gate has passed, and a
message is claimed in the store before the model is asked anything.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from email.utils import getaddresses, parseaddr
from typing import Any, Final, Protocol

from clonway_cockpit.email_replies.gate import Inbound, judge
from clonway_cockpit.email_replies.store import MAX_FAILURES, SeenStore
from clonway_cockpit.email_replies.words import own_words

log = logging.getLogger(__name__)

EMPTY_REPLY_SENTENCE: Final = (
    "I didn't find a question in your reply. What would you like me to look at?"
)
FAILED_SENTENCE: Final = "I couldn't answer this one. Ask me again in Chat, or reply once more."
_SEARCH_LIMIT: Final = 50
MAX_UNREADABLE_THREADS: Final = 3
_REPLY_PREFIX: Final = re.compile(r"\s*re:", re.IGNORECASE)


class Message(Protocol):
    """The parts of one mail message the check reads. A worker's own frozen dataclass with
    these fields satisfies it as it is."""

    @property
    def message_id(self) -> str: ...  # the mail provider's id for the message
    @property
    def thread_id(self) -> str: ...
    @property
    def from_addr(self) -> str: ...
    @property
    def to(self) -> tuple[str, ...]: ...
    @property
    def subject(self) -> str: ...
    @property
    def body_text(self) -> str: ...
    @property
    def received_at(self) -> datetime: ...
    @property
    def rfc822_message_id(self) -> str: ...  # the Message-ID header, for threading the answer
    @property
    def headers(self) -> Mapping[str, tuple[str, ...]]: ...  # lower-cased names, every value


class Thread(Protocol):
    @property
    def messages(self) -> Sequence[Message]: ...


class MailboxReader(Protocol):
    def search_messages(
        self, query: str, *, max_results: int = ..., skip: Callable[[str], bool] | None = ...
    ) -> Sequence[Message]: ...

    def get_message(self, message_id: str) -> Message: ...

    def get_thread(self, thread_id: str) -> Thread: ...


@dataclass(frozen=True)
class TurnResult:
    text: str
    ok: bool


# Called with the keywords thread_id, own_words, quoted and user_email.
Turn = Callable[..., TurnResult]


@dataclass(frozen=True)
class CheckOutcome:
    seen: int
    answered: int
    refused: int
    failed: int


class _TurnFailed(Exception):
    pass


def _inbound(msg: Message) -> Inbound:
    senders = msg.headers.get("from", ())
    recipients = getaddresses(msg.headers.get("to", ()))
    return Inbound(
        message_id=msg.message_id,
        thread_id=msg.thread_id,
        from_addr=senders[0] if senders else msg.from_addr,
        to=tuple(address for _, address in recipients if address),
        headers=msg.headers,
    )


def _subject(original: str) -> str:
    return original if _REPLY_PREFIX.match(original) else f"Re: {original}"


def _send_answer(
    send: Callable[..., Any], *, to: str, message: Message, body: str, reply_to: str
) -> None:
    references = " ".join(
        part for part in (*message.headers.get("references", ()), message.rfc822_message_id) if part
    )
    send(
        to=to,
        subject=_subject(message.subject),
        body=body,
        thread_id=message.thread_id,
        in_reply_to=message.rfc822_message_id or None,
        references=references or None,
        reply_to=reply_to,
    )


def _already_answered(reader: MailboxReader, message: Message, mailbox: str) -> bool:
    """True when the agent's own thread holds a message from the agent replying to ``message``."""
    incoming = message.rfc822_message_id
    if not incoming:
        return False
    agent = parseaddr(mailbox)[1].lower()
    for candidate in reader.get_thread(message.thread_id).messages:
        if parseaddr(candidate.from_addr)[1].lower() != agent:
            continue
        if incoming in " ".join(candidate.headers.get("in-reply-to", ())).split():
            return True
    return False


def _record_answered(store: SeenStore, message_id: str, thread_id: str, now: datetime) -> None:
    try:
        store.answered(message_id, thread_id, now)
    except Exception as exc:  # noqa: BLE001 — the send is done; the next run settles it from the thread
        log.error(
            "email replies: message %s: the answer could not be recorded: %s",
            message_id,
            type(exc).__name__,
        )


def _deliver(
    *,
    store: SeenStore,
    send: Callable[..., Any],
    now: datetime,
    kind: str,
    to: str,
    message: Message,
    body: str,
    reply_to: str,
) -> bool:
    """Mark the send, then make it. True when the send returned without raising."""
    store.sending(message.message_id, kind, now)
    try:
        _send_answer(send, to=to, message=message, body=body, reply_to=reply_to)
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "email replies: message %s: the send did not return (%s)",
            message.message_id,
            type(exc).__name__,
        )
        return False
    return True


def run(
    *,
    now: datetime,
    reader: MailboxReader,
    turn: Turn,
    send: Callable[..., Any],
    store: SeenStore,
    allowed: frozenset[str],
    mailbox: str,
    emit: Callable[..., None],
) -> CheckOutcome:
    if not allowed:
        log.info("email replies: nothing done, the access list is empty")
        return CheckOutcome(0, 0, 0, 0)

    # Answers ask for the next reply at the plain mailbox address, which the gate reads.
    reply_to = mailbox
    # Gmail matches a plus-addressed message on `to:<mailbox>`, so one search finds mail to the
    # plain address and to any plus address; the gate decides.
    query = f"to:{mailbox} newer_than:2d -in:sent -in:drafts"
    candidates = reader.search_messages(query, max_results=_SEARCH_LIMIT, skip=store.is_settled)

    seen = answered = refused = failed = 0
    # Oldest first, so a thread's replies are answered in the order they were written.
    for headers_only in sorted(candidates, key=lambda m: m.received_at):
        verdict = judge(
            _inbound(headers_only),
            allowed=allowed,
            mailbox=mailbox,
            answered_today=store.answers_today(headers_only.thread_id, now),
        )
        if verdict.reason == "not_addressed":
            continue
        seen += 1
        message_id = headers_only.message_id
        if not store.claim(message_id, now):
            continue
        if verdict.reason != "ok" or verdict.sender is None:
            store.refused(message_id, verdict.reason, now)
            refused += 1
            log.info("email replies: message %s refused: %s", message_id, verdict.reason)
            continue

        sender = verdict.sender
        if store.unrecorded_send(message_id):
            # A send was started and never recorded as finished. The model is not asked again
            # and nothing is sent blindly: the agent's own thread says whether the answer went.
            try:
                already = _already_answered(reader, headers_only, mailbox)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                tries = store.thread_unreadable(message_id, now)
                log.warning(
                    "email replies: message %s: the thread could not be read (attempt %d): %s",
                    message_id,
                    tries,
                    type(exc).__name__,
                )
                if tries >= MAX_UNREADABLE_THREADS:
                    # Never a blind send: without the thread there is no knowing whether the
                    # answer went, so a person is told and the message is left alone.
                    store.gave_up(message_id, now)
                    emit(
                        "error",
                        "email_replies.thread_unreadable",
                        message_id=message_id,
                        error=type(exc).__name__,
                    )
                continue
            if not already:
                delivered = _deliver(
                    store=store,
                    send=send,
                    now=now,
                    kind="apology",
                    to=sender,
                    message=headers_only,
                    body=FAILED_SENTENCE,
                    reply_to=reply_to,
                )
                answered += int(delivered)
            _record_answered(store, message_id, headers_only.thread_id, now)
            log.info("email replies: message %s settled from its thread", message_id)
            continue

        try:
            full = reader.get_message(message_id)
            own, quoted = own_words(full.body_text)
            if own.strip():
                result = turn(
                    thread_id=full.thread_id, own_words=own, quoted=quoted, user_email=sender
                )
                if not result.ok:
                    raise _TurnFailed
                text, kind = result.text, "answer"
            else:
                text, kind = EMPTY_REPLY_SENTENCE, "question"
        except Exception as exc:  # noqa: BLE001 — one bad message must not stop the others
            tries = store.failed(message_id, now)
            failed += 1
            log.warning(
                "email replies: message %s failed (attempt %d): %s",
                message_id,
                tries,
                type(exc).__name__,
            )
            if tries >= MAX_FAILURES:
                delivered = _deliver(
                    store=store,
                    send=send,
                    now=now,
                    kind="apology",
                    to=sender,
                    message=headers_only,
                    body=FAILED_SENTENCE,
                    reply_to=reply_to,
                )
                answered += int(delivered)
                _record_answered(store, message_id, headers_only.thread_id, now)
            continue

        if not _deliver(
            store=store,
            send=send,
            now=now,
            kind=kind,
            to=sender,
            message=full,
            body=text,
            reply_to=reply_to,
        ):
            # The mark stays: the next run settles it from the thread, never by a second send.
            store.failed(message_id, now)
            failed += 1
            continue
        _record_answered(store, message_id, full.thread_id, now)
        answered += 1
        log.info("email replies: message %s answered", message_id)

    return CheckOutcome(seen=seen, answered=answered, refused=refused, failed=failed)
