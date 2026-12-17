"""Live replies: one Chat message per question, edited in place.

A worker posts a placeholder, edits it with short progress lines while the agent works, then edits
it into the final plain-text answer. The component is stdlib-only and talks to Chat through the
three-method :class:`LiveMessageTransport`. See ``docs/live-replies.md``.

Context variables do not cross into new threads. A tool loop that fans out to a thread pool should
call ``reply.progress`` directly instead of :func:`report_progress`.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol, runtime_checkable

log = logging.getLogger(__name__)

DEFAULT_PLACEHOLDER = "…looking into it"
DEFAULT_FAILURE_TEXT = (
    "Sorry, something went wrong while I was working on that. Please ask me again."
)


class MessageNotFound(Exception):
    """The Chat message to edit no longer exists (HTTP 404)."""


@runtime_checkable
class LiveMessageTransport(Protocol):
    def create_text(self, space: str, text: str, *, message_id: str) -> str:
        """Create a text message with Chat's custom ``messageId``; return its resource name.
        An id that already exists (HTTP 409) returns the name without error."""
        ...

    def update_text(self, message_name: str, text: str) -> None:
        """Replace the message text (``updateMask=text``). Raise :class:`MessageNotFound` on 404."""
        ...

    def delete_message(self, message_name: str) -> None: ...


def live_message_id(key: str) -> str:
    """A Chat custom message id for ``key``: ``client-`` + 56 hex characters (63 in all)."""
    return "client-" + hashlib.sha256(key.encode()).hexdigest()[:56]


def live_message_name(space: str, key: str) -> str:
    return f"{space}/messages/{live_message_id(key)}"


class LiveReply:
    """One edit-in-place Chat message. Thread-safe."""

    def __init__(
        self,
        transport: LiveMessageTransport,
        space: str,
        *,
        key: str,
        placeholder: str = DEFAULT_PLACEHOLDER,
        min_interval: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport
        self._space = space
        self._key = key
        self._placeholder = placeholder
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.RLock()
        self._name = live_message_name(space, key)
        self._started = False
        self._finished = False
        self._last_text: str | None = None
        self._last_write = 0.0

    @property
    def name(self) -> str:
        return self._name

    def start(self) -> LiveReply:
        with self._lock:
            if not self._started:
                self._name = self._transport.create_text(
                    self._space, self._placeholder, message_id=live_message_id(self._key)
                )
                self._started = True
                self._last_text = self._placeholder
                self._last_write = self._clock()
        return self

    def progress(self, text: str) -> bool:
        """Best-effort progress line; dropped (never queued) if throttled. Never raises."""
        try:
            with self._lock:
                if not self._started or self._finished or text == self._last_text:
                    return False
                if self._clock() - self._last_write < self._min_interval:
                    return False
                self._transport.update_text(self._name, text)
                self._last_text = text
                self._last_write = self._clock()
                return True
        except Exception as exc:  # noqa: BLE001 - progress must never break the work.
            log.warning("live reply progress failed: %s", type(exc).__name__)
            return False

    def _apply_card(self, text: str, card: dict) -> None:
        # A transport without ``update_with_card`` shows the text alone, as it always did.
        update = getattr(self._transport, "update_with_card", None)
        if update is not None:
            update(self._name, text, card)
        else:
            self._transport.update_text(self._name, text)

    def finish(self, text: str, *, card: dict | None = None) -> str:
        """Edit the message into the final answer, with ``card`` (one ``cardsV2`` item) beside it
        when the transport can carry one. Safe to call again (replay)."""
        with self._lock:
            self._finished = True
            if not self._started:
                # A replay may find the placeholder an earlier attempt created: edit it if it
                # exists (a create would hit the 409 path and leave the old text in place).
                try:
                    if card is not None:
                        self._apply_card(text, card)
                    else:
                        self._transport.update_text(self._name, text)
                except MessageNotFound:
                    self._name = self._transport.create_text(
                        self._space, text, message_id=live_message_id(self._key)
                    )
                    if card is not None:
                        self._apply_card(text, card)
                self._started = True
                self._last_text = text
                self._last_write = self._clock()
                return self._name
            remaining = self._min_interval - (self._clock() - self._last_write)
            if remaining > 0:
                self._sleep(remaining)
            try:
                if card is not None:
                    self._apply_card(text, card)
                else:
                    self._transport.update_text(self._name, text)
            except MessageNotFound:
                self._name = self._transport.create_text(
                    self._space, text, message_id=live_message_id(self._key + ":final")
                )
                if card is not None:
                    self._apply_card(text, card)
            self._last_text = text
            self._last_write = self._clock()
            return self._name

    def fail(self, text: str = DEFAULT_FAILURE_TEXT) -> None:
        try:
            self.finish(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("live reply fail() failed: %s", type(exc).__name__)

    def withdraw(self) -> None:
        """Delete the placeholder (the responder decided not to reply). Never raises."""
        with self._lock:
            self._finished = True
            try:
                if self._started:
                    self._transport.delete_message(self._name)
            except Exception as exc:  # noqa: BLE001
                log.warning("live reply withdraw failed: %s", type(exc).__name__)


_current: ContextVar[LiveReply | None] = ContextVar("clonway_live_reply", default=None)


@contextmanager
def live_progress(reply: LiveReply) -> Iterator[LiveReply]:
    token = _current.set(reply)
    try:
        yield reply
    finally:
        _current.reset(token)


def report_progress(text: str) -> bool:
    """Send ``text`` to the current live reply, if any. Context vars do not cross into new threads."""
    reply = _current.get()
    return reply.progress(text) if reply is not None else False


class ToolProgress:
    """Maps tool names to honest progress labels. Keys are exact names or ``prefix*`` patterns."""

    def __init__(
        self, labels: Mapping[str, str], *, default: str | None = "Working on it…"
    ) -> None:
        self._exact = {k: v for k, v in labels.items() if not k.endswith("*")}
        self._prefixes = sorted(
            ((k[:-1], v) for k, v in labels.items() if k.endswith("*")),
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
        self._default = default

    def label(self, tool_name: str) -> str | None:
        if tool_name in self._exact:
            return self._exact[tool_name]
        for prefix, value in self._prefixes:
            if tool_name.startswith(prefix):
                return value
        return self._default

    def report(self, tool_name: str) -> bool:
        text = self.label(tool_name)
        return report_progress(text) if text else False


def run_live(
    transport: LiveMessageTransport,
    space: str,
    *,
    key: str,
    work: Callable[[], str],
    placeholder: str = DEFAULT_PLACEHOLDER,
    failure_text: str = DEFAULT_FAILURE_TEXT,
    min_interval: float = 1.0,
) -> str:
    reply = LiveReply(
        transport, space, key=key, placeholder=placeholder, min_interval=min_interval
    ).start()
    try:
        with live_progress(reply):
            result = work()
    except BaseException:
        reply.fail(failure_text)
        raise
    reply.finish(result)
    return result
