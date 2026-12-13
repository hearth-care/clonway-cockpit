"""``GmailMailbox`` against a fake Gmail API resource that records every call."""

from __future__ import annotations

import base64
import email
import subprocess
import sys
from datetime import UTC, datetime
from email import policy
from typing import Any

import pytest

from clonway_cockpit.email_replies import gmail
from clonway_cockpit.email_replies.check import MailboxReader, Message, Thread
from clonway_cockpit.email_replies.gmail import (
    GmailMailbox,
    GmailMessage,
    GmailShapeError,
    GmailThread,
)
from clonway_cockpit.mail_identity import MailIdentity

MAILBOX = "agent@example.test"
OWNER = "owner@example.test"
AUTH_FIRST = "mx.google.com; dmarc=pass header.from=example.test"
AUTH_SECOND = "relay.example.test; dmarc=fail"
WHEN_MS = "1797238800000"  # 14 December 2026, 09:00 UTC


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _headers() -> list[dict[str, str]]:
    return [
        {"name": "From", "value": f"Ada Marsh <{OWNER}>"},
        {"name": "To", "value": f"The Agent <{MAILBOX}>, other@example.test"},
        {"name": "Subject", "value": "Your daily figures"},
        {"name": "Message-ID", "value": "<m1@mail.example.test>"},
        {"name": "Authentication-Results", "value": AUTH_FIRST},
        {"name": "Authentication-Results", "value": AUTH_SECOND},
    ]


def _resource(message_id: str = "m1", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": message_id,
        "threadId": "t1",
        "internalDate": WHEN_MS,
        "payload": payload if payload is not None else {"headers": _headers()},
    }


class _Request:
    def __init__(self, result: Any) -> None:
        self._result = result

    def execute(self) -> Any:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class _Collection:
    def __init__(self, service: FakeService, kind: str) -> None:
        self._service = service
        self._kind = kind

    def _call(self, method: str, **kwargs: Any) -> _Request:
        self._service.calls.append((f"{self._kind}.{method}", kwargs))
        return _Request(self._service.answer(f"{self._kind}.{method}", kwargs))

    def list(self, **kwargs: Any) -> _Request:
        return self._call("list", **kwargs)

    def get(self, **kwargs: Any) -> _Request:
        return self._call("get", **kwargs)

    def send(self, **kwargs: Any) -> _Request:
        return self._call("send", **kwargs)


class _Users:
    def __init__(self, service: FakeService) -> None:
        self._service = service

    def messages(self) -> _Collection:
        return _Collection(self._service, "messages")

    def threads(self) -> _Collection:
        return _Collection(self._service, "threads")


class FakeService:
    """Stands in for ``googleapiclient.discovery.build("gmail", "v1", ...)``."""

    def __init__(self, **answers: Any) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._answers = answers

    def users(self) -> _Users:
        return _Users(self)

    def answer(self, name: str, kwargs: dict[str, Any]) -> Any:
        found = self._answers[name.replace(".", "_")]
        return found(kwargs) if callable(found) else found


def test_the_module_imports_without_the_google_extra() -> None:
    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in {'google', 'googleapiclient'}:\n"
        "            raise ImportError(name)\n"
        "sys.meta_path.insert(0, Block())\n"
        "import clonway_cockpit.email_replies.gmail\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_search_reads_headers_only_and_keeps_every_header_in_order() -> None:
    service = FakeService(
        messages_list={"messages": [{"id": "m1", "threadId": "t1"}]},
        messages_get=_resource(),
    )

    found = GmailMailbox(service).search_messages(f"to:{MAILBOX} newer_than:2d", max_results=50)

    assert service.calls == [
        ("messages.list", {"userId": "me", "q": f"to:{MAILBOX} newer_than:2d", "maxResults": 50}),
        ("messages.get", {"userId": "me", "id": "m1", "format": "metadata"}),
    ]
    [message] = found
    assert message.headers["authentication-results"] == (AUTH_FIRST, AUTH_SECOND)
    assert message.headers["from"] == (f"Ada Marsh <{OWNER}>",)
    assert set(message.headers) == {"from", "to", "subject", "message-id", "authentication-results"}
    assert message.body_text == ""
    assert message.from_addr == f"Ada Marsh <{OWNER}>"
    assert message.to == (MAILBOX, "other@example.test")
    assert message.subject == "Your daily figures"
    assert message.rfc822_message_id == "<m1@mail.example.test>"
    assert message.received_at == datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def test_search_asks_skip_before_fetching_headers() -> None:
    service = FakeService(
        messages_list={"messages": [{"id": "m1"}, {"id": "m2"}]},
        messages_get=lambda kw: _resource(kw["id"]),
    )

    found = GmailMailbox(service).search_messages("q", skip=lambda mid: mid == "m1")

    assert [m.message_id for m in found] == ["m2"]
    assert [kw["id"] for name, kw in service.calls if name == "messages.get"] == ["m2"]


def test_search_follows_pages_until_it_has_enough() -> None:
    pages = {
        None: {"messages": [{"id": "m1"}], "nextPageToken": "p2"},
        "p2": {"messages": [{"id": "m2"}], "nextPageToken": "p3"},
        "p3": {"messages": [{"id": "m3"}]},
    }
    service = FakeService(
        messages_list=lambda kw: pages[kw.get("pageToken")],
        messages_get=lambda kw: _resource(kw["id"]),
    )

    found = GmailMailbox(service).search_messages("q", max_results=2)

    assert [m.message_id for m in found] == ["m1", "m2"]
    assert [kw.get("pageToken") for name, kw in service.calls if name == "messages.list"] == [
        None,
        "p2",
    ]


def test_a_message_whose_headers_cannot_be_fetched_is_left_for_the_next_run() -> None:
    def get(kw: dict[str, Any]) -> Any:
        return RuntimeError("gone") if kw["id"] == "m1" else _resource(kw["id"])

    service = FakeService(
        messages_list={"messages": [{"id": "m1"}, {"id": "m2"}]}, messages_get=get
    )

    found = GmailMailbox(service).search_messages("q")

    assert [m.message_id for m in found] == ["m2"]


@pytest.mark.parametrize(
    "page",
    [[], {"messages": "m1"}, {"messages": [{"threadId": "t1"}]}, {"messages": [{"id": 3}]}],
    ids=["not-an-object", "messages-not-a-list", "no-id", "id-not-text"],
)
def test_a_listing_of_an_unexpected_shape_raises(page: Any) -> None:
    service = FakeService(messages_list=page, messages_get=_resource())

    with pytest.raises(GmailShapeError):
        GmailMailbox(service).search_messages("q")


@pytest.mark.parametrize(
    "resource",
    [
        {**_resource(), "id": None},
        {**_resource(), "threadId": ""},
        {**_resource(), "internalDate": "soon"},
        {**_resource(), "payload": []},
        _resource(payload={"headers": [{"name": "From"}]}),
        _resource(payload={"headers": "From: owner@example.test"}),
        _resource(payload={}),
    ],
    ids=[
        "no-id",
        "no-thread",
        "bad-date",
        "payload-list",
        "header-no-value",
        "headers-text",
        "no-headers",
    ],
)
def test_a_message_of_an_unexpected_shape_raises(resource: dict[str, Any]) -> None:
    service = FakeService(messages_list={"messages": [{"id": "m1"}]}, messages_get=resource)

    with pytest.raises(GmailShapeError):
        GmailMailbox(service).search_messages("q")


def test_get_message_reads_the_plain_text_body() -> None:
    payload = {
        "mimeType": "multipart/alternative",
        "headers": _headers(),
        "parts": [
            {"mimeType": "text/html", "body": {"data": _b64("<p>Hello <b>there</b></p>")}},
            {"mimeType": "text/plain", "body": {"data": _b64("What is the cash? £100\n")}},
        ],
    }
    service = FakeService(messages_get=_resource(payload=payload))

    message = GmailMailbox(service).get_message("m1")

    assert service.calls == [("messages.get", {"userId": "me", "id": "m1", "format": "full"})]
    assert message.body_text == "What is the cash? £100\n"
    assert message.headers["authentication-results"] == (AUTH_FIRST, AUTH_SECOND)


def test_get_message_falls_back_to_the_html_text() -> None:
    payload = {
        "mimeType": "text/html",
        "headers": _headers(),
        "body": {"data": _b64("<p>Hello <b>there</b></p><style>p{}</style>")},
    }
    service = FakeService(messages_get=_resource(payload=payload))

    assert GmailMailbox(service).get_message("m1").body_text == "Hello there"


def test_a_body_that_is_not_base64_raises() -> None:
    payload = {"mimeType": "text/plain", "headers": _headers(), "body": {"data": "@@not base64@@"}}
    service = FakeService(messages_get=_resource(payload=payload))

    with pytest.raises(GmailShapeError):
        GmailMailbox(service).get_message("m1")


def test_get_thread_reads_every_message_oldest_first() -> None:
    later = {**_resource("m2"), "internalDate": str(int(WHEN_MS) + 60_000)}
    service = FakeService(threads_get={"id": "t1", "messages": [later, _resource("m1")]})

    thread = GmailMailbox(service).get_thread("t1")

    assert service.calls == [("threads.get", {"userId": "me", "id": "t1", "format": "full"})]
    assert [m.message_id for m in thread.messages] == ["m1", "m2"]


@pytest.mark.parametrize("resource", [{}, {"messages": []}, {"messages": "m1"}], ids=str)
def test_a_thread_of_an_unexpected_shape_raises(resource: dict[str, Any]) -> None:
    service = FakeService(threads_get=resource)

    with pytest.raises(GmailShapeError):
        GmailMailbox(service).get_thread("t1")


def _sent(service: FakeService) -> tuple[dict[str, Any], email.message.EmailMessage]:
    [(name, kwargs)] = service.calls
    assert name == "messages.send"
    raw = base64.urlsafe_b64decode(kwargs["body"]["raw"])
    parsed = email.message_from_bytes(raw, policy=policy.default)
    assert isinstance(parsed, email.message.EmailMessage)
    return kwargs, parsed


def test_send_posts_a_threaded_reply_with_its_headers() -> None:
    service = FakeService(messages_send={"id": "s1", "threadId": "t1"})
    mailbox = GmailMailbox(service, sender=MailIdentity(MAILBOX, "Ada Marsh"))

    sent_id = mailbox.send(
        to=OWNER,
        subject="Re: Your daily figures",
        body="Cash is £100.\n\nAnything else?",
        thread_id="t1",
        in_reply_to="<m1@mail.example.test>",
        references="<m0@mail.example.test> <m1@mail.example.test>",
        reply_to=MAILBOX,
    )

    kwargs, parsed = _sent(service)
    assert sent_id == "s1"
    assert kwargs["userId"] == "me"
    assert kwargs["body"]["threadId"] == "t1"
    assert parsed["To"] == OWNER
    assert parsed["From"] == f"Ada Marsh <{MAILBOX}>"
    assert parsed["Subject"] == "Re: Your daily figures"
    assert parsed["In-Reply-To"] == "<m1@mail.example.test>"
    assert parsed["References"] == "<m0@mail.example.test> <m1@mail.example.test>"
    assert parsed["Reply-To"] == MAILBOX
    plain = parsed.get_body(preferencelist=("plain",))
    assert plain is not None and plain.get_content().strip() == "Cash is £100.\n\nAnything else?"
    html = parsed.get_body(preferencelist=("html",))
    assert html is not None and "<p>Cash is £100.</p>" in html.get_content()


def test_send_leaves_out_threading_headers_it_was_not_given() -> None:
    service = FakeService(messages_send={"id": "s1"})

    GmailMailbox(service).send(
        to=OWNER,
        subject="Re: Hello",
        body="Yes.",
        thread_id="t1",
        in_reply_to=None,
        references=None,
        reply_to=MAILBOX,
        sender=MailIdentity(MAILBOX, "Ada Marsh"),
    )

    _, parsed = _sent(service)
    assert parsed["In-Reply-To"] is None and parsed["References"] is None


def test_send_without_a_sender_refuses_and_sends_nothing() -> None:
    service = FakeService(messages_send={"id": "s1"})

    with pytest.raises(ValueError):
        GmailMailbox(service).send(
            to=OWNER,
            subject="Re: Hello",
            body="Yes.",
            thread_id="t1",
            in_reply_to=None,
            references=None,
            reply_to=MAILBOX,
        )

    assert service.calls == []


@pytest.mark.parametrize("field", ["to", "subject", "in_reply_to", "reply_to"])
def test_a_header_with_a_line_break_refuses_and_sends_nothing(field: str) -> None:
    service = FakeService(messages_send={"id": "s1"})
    fields: dict[str, Any] = {
        "to": OWNER,
        "subject": "Re: Hello",
        "body": "Yes.",
        "thread_id": "t1",
        "in_reply_to": "<m1@mail.example.test>",
        "references": None,
        "reply_to": MAILBOX,
    }
    fields[field] = f"{fields[field]}\r\nBcc: stranger@example.test"

    with pytest.raises(ValueError):
        GmailMailbox(service, sender=MAILBOX).send(**fields)

    assert service.calls == []


def test_send_without_a_thread_refuses() -> None:
    service = FakeService(messages_send={"id": "s1"})

    with pytest.raises(ValueError):
        GmailMailbox(service, sender=MAILBOX).send(
            to=OWNER,
            subject="Re: Hello",
            body="Yes.",
            thread_id="",
            in_reply_to=None,
            references=None,
            reply_to=MAILBOX,
        )
    assert service.calls == []


def test_the_types_satisfy_the_check_protocols() -> None:
    message = GmailMessage(
        message_id="m1",
        thread_id="t1",
        from_addr=OWNER,
        to=(MAILBOX,),
        subject="s",
        body_text="",
        received_at=datetime(2026, 12, 14, tzinfo=UTC),
        rfc822_message_id="",
        headers={},
    )
    as_message: Message = message
    as_thread: Thread = GmailThread(thread_id="t1", messages=(message,))
    as_reader: MailboxReader = GmailMailbox(FakeService())
    assert as_message and as_thread and as_reader


def test_mailbox_for_builds_the_gmail_service(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[Any, ...]] = []

    def build(*args: Any, **kwargs: Any) -> FakeService:
        built.append((args, kwargs))
        return FakeService()

    monkeypatch.setattr(gmail, "_build_service", build)
    credentials = object()

    mailbox = gmail.mailbox_for(credentials, sender=MAILBOX)

    assert isinstance(mailbox, GmailMailbox)
    assert built == [(("gmail", "v1"), {"credentials": credentials, "cache_discovery": False})]
