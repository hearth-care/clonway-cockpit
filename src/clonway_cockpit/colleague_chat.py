"""The one Chat conversation every colleague shares.

A worker mounts :class:`ColleagueChat` behind its Chat endpoint. It routes slash commands and
card clicks itself first, hands every other event to :meth:`ColleagueChat.accept`, returns the
``response`` to Chat straight away and runs ``work`` in its own background mechanism. Only the
soul (persona), the memory and the tools differ between colleagues; the experience (one message
per question, edited in place, remembered, safe to redeliver, closed to outsiders) is the same.
See ``docs/colleague-chat.md``.

v1 scope: free-text direct messages only. Group spaces stay on the group-chat wire and are
answered ``{}`` with no work here.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .chat_text import to_chat_text
from .chat_transport import (
    ADDED_TO_SPACE,
    MESSAGE,
    NormalizedChatEvent,
    is_operator,
    normalize_event,
)
from .colleague import Colleague
from .colleague_engine import ToolBox, ToolCompleter, TurnResult, run_turn
from .gateway.types import Message
from .live_reply import (
    DEFAULT_FAILURE_TEXT,
    DEFAULT_PLACEHOLDER,
    LiveMessageTransport,
    LiveReply,
    live_message_id,
    live_progress,
)

__all__ = [
    "DEFAULT_FAILURE_TEXT",
    "DEFAULT_PLACEHOLDER",
    "Accepted",
    "ColleagueChat",
    "ConversationMemory",
    "SeenStore",
    "is_free_text_dm",
]

log = logging.getLogger(__name__)

# Turn roles written to memory; these match ``chat_memory.USER`` / ``chat_memory.PERSONA``.
_USER = "user"
_PERSONA = "persona"


class ConversationMemory(Protocol):
    """What the conversation needs from a thread's memory (``ThreadTranscript`` satisfies it).
    ``context()`` is used when the object has one, else ``recent()``."""

    def recent(self) -> list[Message]: ...

    def record(self, role: str, text: str) -> object: ...


class SeenStore(Protocol):
    def __contains__(self, key: str) -> bool: ...

    def add(self, key: str) -> None: ...


@dataclass(frozen=True)
class Accepted:
    """``response`` goes back to Chat immediately; ``work`` (if any) runs in the background."""

    response: dict
    work: Callable[[], None] | None = None


def _message_dict(event: dict) -> dict:
    if not isinstance(event, dict):
        return {}
    if isinstance(event.get("message"), dict):
        return event["message"]
    chat = event.get("chat")
    if isinstance(chat, dict):
        payload = chat.get("messagePayload")
        if isinstance(payload, dict) and isinstance(payload.get("message"), dict):
            return payload["message"]
    return {}


def _is_slash(event: dict) -> bool:
    message = _message_dict(event)
    return bool(message.get("slashCommand") or message.get("appCommandMetadata"))


def _is_dm(norm: NormalizedChatEvent) -> bool:
    return norm.space_type in ("DM", "DIRECT_MESSAGE")


def is_free_text_dm(event: dict) -> bool:
    """A MESSAGE in a DM with text and no slash command: the only events :meth:`accept` answers."""
    try:
        norm = normalize_event(event)
        return (
            norm.kind == MESSAGE
            and _is_dm(norm)
            and bool(norm.text.strip())
            and not _is_slash(event)
        )
    except Exception:  # noqa: BLE001 - routing must never raise.
        return False


@dataclass
class ColleagueChat:
    colleague: Colleague
    model: ToolCompleter
    role: str
    tools: ToolBox
    transport: LiveMessageTransport
    allowlist: frozenset[str]
    memory: Callable[[str], ConversationMemory] | None = None
    seen: SeenStore | None = None
    context_note: Callable[[], str] | None = None
    placeholder: str = DEFAULT_PLACEHOLDER
    failure_text: str = DEFAULT_FAILURE_TEXT
    greeting: str | None = None
    min_interval: float = 1.0

    def accept(self, event: dict) -> Accepted:
        try:
            return self._accept(event)
        except Exception as exc:  # noqa: BLE001 - a malformed event must not raise.
            log.warning("colleague chat could not read an event: %s", type(exc).__name__)
            return Accepted({}, None)

    def _accept(self, event: dict) -> Accepted:
        norm = normalize_event(event)
        if norm.kind == ADDED_TO_SPACE:
            space = norm.space_id
            if not self.greeting or not space:
                return Accepted({}, None)
            return Accepted({}, lambda: self._greet(space))
        if not is_free_text_dm(event):
            return Accepted({}, None)
        if not is_operator(norm.sender_email, self.allowlist):
            return Accepted({}, None)
        return Accepted({}, lambda: self._live_turn(norm))

    def _greet(self, space: str) -> None:
        assert self.greeting is not None
        self.transport.create_text(
            space, self.greeting, message_id=live_message_id(f"greeting:{space}")
        )

    def _finish(self, reply: LiveReply, answer: str, result: TurnResult) -> None:
        if result.card is None:
            reply.finish(answer)
            return
        try:
            reply.finish(answer, card=result.card)
        except Exception as exc:  # noqa: BLE001 - a refused card must not lose the answer.
            log.warning("colleague chat card refused: %s", type(exc).__name__)
            fallback = result.card_fallback
            reply.finish(f"{answer}\n\n{fallback}" if fallback else answer)

    def _live_turn(self, norm: NormalizedChatEvent) -> None:
        name = norm.message_id
        if name and self.seen is not None and name in self.seen:
            return
        space, text = norm.space_id, norm.text.strip()
        key = name or hashlib.sha256(f"{space}\n{text}".encode()).hexdigest()
        reply = LiveReply(
            self.transport,
            space,
            key=key,
            placeholder=self.placeholder,
            min_interval=self.min_interval,
        ).start()
        try:
            with live_progress(reply):
                memory = self.memory(space) if self.memory is not None else None
                history: list[Message] = []
                if memory is not None:
                    context = getattr(memory, "context", None)
                    history = context() if callable(context) else memory.recent()
                result = run_turn(
                    self.model,
                    role=self.role,
                    system_prompt=self.colleague.system_prompt,
                    history=history,
                    user_text=text,
                    tools=self.tools,
                    context_note=self.context_note() if self.context_note else None,
                )
                answer = to_chat_text(result.text)
                self._finish(reply, answer, result)
        except BaseException as exc:
            log.warning("colleague chat turn failed: %s", type(exc).__name__)
            reply.fail(self.failure_text)
            raise
        # The answer is on screen now. Bookkeeping that fails after this point is logged and
        # must never turn a delivered answer into the apology text.
        try:
            if memory is not None:
                memory.record(_USER, text)
                memory.record(_PERSONA, answer)
        except Exception as exc:  # noqa: BLE001
            log.warning("colleague chat could not record the turn: %s", type(exc).__name__)
        if name and self.seen is not None:
            try:
                self.seen.add(name)
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "colleague chat could not mark the message seen: %s", type(exc).__name__
                )
