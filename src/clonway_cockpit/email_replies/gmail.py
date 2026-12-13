"""A ready-made Gmail mailbox for the email check: a reader and a threaded sender.

It works over a Gmail API resource the worker builds from credentials for the persona's own
account (``googleapiclient.discovery.build("gmail", "v1", credentials=...)``), or over
:func:`mailbox_for`, which builds that resource. Nothing here signs in: a worker keeps its own
credential method and hands the result in. The Google client library is the optional ``google``
extra and is imported only inside :func:`mailbox_for`.

Search reads headers only (``format=metadata``); a body is fetched only for a message the gate
has passed. Every header is kept, names lower-cased, a repeated header's values in the order
Gmail returns them, because the gate reads the first ``Authentication-Results`` header and must
not see a later one in its place. A response of any shape this module does not expect raises
:class:`GmailShapeError` rather than being read as an empty or partial answer.
"""

from __future__ import annotations

import base64
import binascii
import html
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import getaddresses
from typing import Any, Final

from clonway_cockpit.mail import build_message, html_to_text, to_raw
from clonway_cockpit.mail_identity import MailIdentity

log = logging.getLogger(__name__)

_USER: Final = "me"
_MAX_PAGES: Final = 5


class GmailShapeError(ValueError):
    """Gmail answered in a shape this module does not expect."""


@dataclass(frozen=True)
class GmailMessage:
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
class GmailThread:
    thread_id: str
    messages: tuple[GmailMessage, ...]


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise GmailShapeError(f"{what} was missing or not text")
    return value


def _headers(payload: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    raw = payload.get("headers")
    if not isinstance(raw, list):
        raise GmailShapeError("a message's headers were not a list")
    values: dict[str, list[str]] = {}
    for header in raw:
        if not isinstance(header, Mapping):
            raise GmailShapeError("a header was not an object")
        name, value = header.get("name"), header.get("value")
        if not isinstance(name, str) or not name or not isinstance(value, str):
            raise GmailShapeError("a header had no name or no value")
        values.setdefault(name.lower(), []).append(value)
    return {name: tuple(found) for name, found in values.items()}


def _decode(data: object) -> str:
    if not isinstance(data, str):
        raise GmailShapeError("a body part's data was not text")
    try:
        raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise GmailShapeError("a body part was not base64") from exc
    return raw.decode("utf-8", errors="replace")


def _find_part(part: Mapping[str, Any], mime_type: str) -> str | None:
    """The first part of ``mime_type`` with data, depth first, as Gmail orders them."""
    if part.get("mimeType") == mime_type:
        body = part.get("body") or {}
        if not isinstance(body, Mapping):
            raise GmailShapeError("a body part was not an object")
        if body.get("data"):
            return _decode(body["data"])
    children = part.get("parts") or []
    if not isinstance(children, list):
        raise GmailShapeError("a message's parts were not a list")
    for child in children:
        if not isinstance(child, Mapping):
            raise GmailShapeError("a message part was not an object")
        found = _find_part(child, mime_type)
        if found is not None:
            return found
    return None


def _body(payload: Mapping[str, Any]) -> str:
    plain = _find_part(payload, "text/plain")
    if plain is not None:
        return plain
    rendered = _find_part(payload, "text/html")
    return html_to_text(rendered) if rendered is not None else ""


def _message(data: object, *, with_body: bool) -> GmailMessage:
    if not isinstance(data, Mapping):
        raise GmailShapeError("a message was not an object")
    internal = data.get("internalDate")
    if not isinstance(internal, str) or not internal.isdigit():
        raise GmailShapeError("a message's internalDate was not a number")
    payload = data.get("payload")
    if not isinstance(payload, Mapping):
        raise GmailShapeError("a message had no payload")
    headers = _headers(payload)

    def first(name: str) -> str:
        found = headers.get(name, ())
        return found[0] if found else ""

    recipients = getaddresses(list(headers.get("to", ())))
    return GmailMessage(
        message_id=_text(data.get("id"), "a message id"),
        thread_id=_text(data.get("threadId"), "a thread id"),
        from_addr=first("from"),
        to=tuple(address for _, address in recipients if address),
        subject=first("subject"),
        body_text=_body(payload) if with_body else "",
        received_at=datetime.fromtimestamp(int(internal) / 1000, tz=UTC),
        rfc822_message_id=first("message-id"),
        headers=headers,
    )


def _no_line_breaks(**fields: str | None) -> None:
    for name, value in fields.items():
        if value is not None and ("\r" in value or "\n" in value):
            raise ValueError(f"the {name} header may not contain a line break")


def _html(body: str) -> str:
    paragraphs = (p for p in body.replace("\r\n", "\n").split("\n\n") if p.strip())
    return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paragraphs)


class GmailMailbox:
    """The persona's own mailbox, read and answered through the Gmail API.

    ``sender`` is the From identity for answers; a worker may pass it here or on each send.
    """

    def __init__(self, service: Any, *, sender: MailIdentity | str | None = None) -> None:
        self._service = service
        self._sender = sender

    def _messages(self) -> Any:
        return self._service.users().messages()

    def search_messages(
        self, query: str, *, max_results: int = 50, skip: Callable[[str], bool] | None = None
    ) -> Sequence[GmailMessage]:
        """Messages matching ``query``, headers only, newest first.

        ``skip`` is asked about each id before its headers are fetched. A message whose
        headers cannot be fetched is left for the next run; it is never answered without them.
        """
        ids: list[str] = []
        page_token: str | None = None
        for _ in range(_MAX_PAGES):
            params: dict[str, Any] = {"userId": _USER, "q": query, "maxResults": max_results}
            if page_token:
                params["pageToken"] = page_token
            page = self._messages().list(**params).execute()
            if not isinstance(page, Mapping):
                raise GmailShapeError("a search page was not an object")
            listed = page.get("messages") or []
            if not isinstance(listed, list):
                raise GmailShapeError("a search page's messages were not a list")
            for entry in listed:
                if not isinstance(entry, Mapping):
                    raise GmailShapeError("a search result was not an object")
                message_id = _text(entry.get("id"), "a search result's id")
                if message_id not in ids and not (skip and skip(message_id)):
                    ids.append(message_id)
            page_token = page.get("nextPageToken")
            if not page_token or len(ids) >= max_results:
                break

        found: list[GmailMessage] = []
        for message_id in ids[:max_results]:
            try:
                data = (
                    self._messages().get(userId=_USER, id=message_id, format="metadata").execute()
                )
            except Exception as exc:  # noqa: BLE001 — one unreadable message must not stop the rest
                log.warning(
                    "email replies: headers of message %s could not be read: %s",
                    message_id,
                    type(exc).__name__,
                )
                continue
            found.append(_message(data, with_body=False))
        return found

    def get_message(self, message_id: str) -> GmailMessage:
        data = self._messages().get(userId=_USER, id=message_id, format="full").execute()
        return _message(data, with_body=True)

    def get_thread(self, thread_id: str) -> GmailThread:
        data = (
            self._service.users().threads().get(userId=_USER, id=thread_id, format="full").execute()
        )
        if not isinstance(data, Mapping):
            raise GmailShapeError("a thread was not an object")
        listed = data.get("messages")
        if not isinstance(listed, list) or not listed:
            raise GmailShapeError("a thread had no messages")
        messages = sorted(
            (_message(m, with_body=True) for m in listed), key=lambda m: m.received_at
        )
        return GmailThread(thread_id=thread_id, messages=tuple(messages))

    def send(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        thread_id: str,
        in_reply_to: str | None,
        references: str | None,
        reply_to: str,
        sender: MailIdentity | str | None = None,
    ) -> str:
        """Send one plain-text answer (with an HTML twin) in ``thread_id``; returns its id."""
        identity = sender if sender is not None else self._sender
        if identity is None:
            raise ValueError("an answer needs a sender identity for its From header")
        if not thread_id:
            raise ValueError("an answer must be sent in the thread it answers")
        _no_line_breaks(
            to=to,
            subject=subject,
            in_reply_to=in_reply_to,
            references=references,
            reply_to=reply_to,
        )
        msg = build_message(to=to, sender=identity, subject=subject, html=_html(body), plain=body)
        msg["Reply-To"] = reply_to
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
        if references:
            msg["References"] = references
        sent = (
            self._messages()
            .send(userId=_USER, body={"raw": to_raw(msg), "threadId": thread_id})
            .execute()
        )
        return str(sent.get("id", "")) if isinstance(sent, Mapping) else ""


def _build_service(*args: Any, **kwargs: Any) -> Any:
    from googleapiclient.discovery import build

    return build(*args, **kwargs)


def mailbox_for(credentials: Any, *, sender: MailIdentity | str | None = None) -> GmailMailbox:
    """A :class:`GmailMailbox` over Google credentials for the persona's own account."""
    return GmailMailbox(
        _build_service("gmail", "v1", credentials=credentials, cache_discovery=False),
        sender=sender,
    )
