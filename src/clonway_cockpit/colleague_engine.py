"""One model turn with tools: the loop every Chat colleague shares.

``run_turn`` sends the persona prompt, the remembered history and the question to the model,
runs any read tools the model asks for (reporting an honest progress line first), and returns
the final text. It goes through :meth:`Gateway.complete_tools`, the single model chokepoint.

v1 tools are READ tools. A tool that changes anything must not be a :class:`ColleagueTool`:
writes keep going through each worker's existing approval card and write gate. See
``docs/colleague-chat.md``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .gateway.types import AssistantTurn, Message
from .live_reply import report_progress

log = logging.getLogger(__name__)

TOOL_UNAVAILABLE = "That tool isn't available."
RESULT_CUT = "\n[Result cut short.]"
CAP_NOTE = (
    "You have used all the tool rounds you are allowed. Give the best answer you can from "
    "what you have already found, without asking for more tools."
)


class EmptyAnswer(RuntimeError):
    """The model finished without any text."""


class ToolCompleter(Protocol):
    def complete_tools(
        self, messages: list[Message], tools: list[dict], *, role: str
    ) -> AssistantTurn: ...


@dataclass(frozen=True)
class ToolAnswer:
    """What a tool hands back when it has more than text to give.

    ``text`` is all the model ever sees. ``card`` is one Google Chat ``cardsV2`` item that the
    reply's final edit carries beside the model's words; ``fallback`` is the plain text sent
    instead if Chat refuses the card.
    """

    text: str
    card: dict | None = None
    fallback: str = ""


@dataclass(frozen=True)
class ColleagueTool:
    """A read tool. ``progress`` is the honest line shown while it runs ("Checking the rota…")."""

    name: str
    description: str
    parameters: dict
    run: Callable[[dict[str, Any]], str | ToolAnswer]
    progress: str | None = None


class ToolBox:
    def __init__(
        self, tools: Iterable[ColleagueTool], *, default_progress: str | None = "Working on it…"
    ) -> None:
        self._tools = {t.name: t for t in tools}
        self._default = default_progress

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in self._tools.values()
        ]

    def progress_label(self, name: str) -> str | None:
        tool = self._tools.get(name)
        if tool is not None and tool.progress:
            return tool.progress
        return self._default

    def answer(self, name: str, args: dict[str, Any]) -> ToolAnswer:
        tool = self._tools.get(name)
        if tool is None:
            return ToolAnswer(TOOL_UNAVAILABLE)
        try:
            got = tool.run(args)
        except Exception as exc:  # noqa: BLE001 - a tool fault must not end the turn.
            log.warning("colleague tool %s failed: %s", name, type(exc).__name__)
            return ToolAnswer(f"That didn't work: {type(exc).__name__}.")
        if isinstance(got, ToolAnswer):
            return got
        return ToolAnswer(str(got))

    def call(self, name: str, args: dict[str, Any]) -> str:
        return self.answer(name, args).text


@dataclass
class TurnResult:
    text: str
    tools_used: list[str] = field(default_factory=list)
    rounds: int = 0
    capped: bool = False
    card: dict | None = None
    card_fallback: str = ""


def run_turn(
    model: ToolCompleter,
    *,
    role: str,
    system_prompt: str,
    history: list[Message],
    user_text: str,
    tools: ToolBox,
    context_note: str | None = None,
    max_rounds: int = 8,
    max_result_chars: int = 12000,
) -> TurnResult:
    content = f"{context_note}\n\n{user_text}" if context_note else user_text
    messages: list[Any] = [
        {"role": "system", "content": system_prompt},
        *history,
        {"role": "user", "content": content},
    ]
    schemas = tools.schemas()
    result = TurnResult(text="")
    for _ in range(max_rounds):
        turn = model.complete_tools(messages, schemas, role=role)
        result.rounds += 1
        if not turn.tool_calls:
            text = (turn.text or "").strip()
            if not text:
                raise EmptyAnswer("The model gave no answer.")
            result.text = text
            return result
        messages.append(
            {
                "role": "assistant",
                "content": turn.text,
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for c in turn.tool_calls
                ],
            }
        )
        for c in turn.tool_calls:
            label = tools.progress_label(c.name)
            if label:
                report_progress(label)
            answer = tools.answer(c.name, c.arguments)
            got = answer.text
            if answer.card is not None:
                result.card = answer.card
                result.card_fallback = answer.fallback
            if len(got) > max_result_chars:
                got = got[:max_result_chars] + RESULT_CUT
            result.tools_used.append(c.name)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": got})
    messages.append({"role": "user", "content": CAP_NOTE})
    turn = model.complete_tools(messages, schemas, role=role)
    result.rounds += 1
    text = (turn.text or "").strip()
    if not text:
        raise EmptyAnswer("The model gave no answer.")
    result.text = text
    result.capped = True
    return result
