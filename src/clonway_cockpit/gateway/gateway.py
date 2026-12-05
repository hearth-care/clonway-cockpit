"""The model-gateway port: ``complete`` + ``complete_structured`` over an
injected role→model config, through one adapter, recording per-call telemetry.

By default the adapter is chosen per the role's ``provider`` (``openai_compatible``
or ``litellm``). An optional ``adapter_factory`` overrides that dispatch so tests
can inject a fake and need no network.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from .adapters import LiteLLMAdapter, OpenAICompatibleAdapter
from .config import GatewayConfig, RoleConfig
from .telemetry import record_call
from .types import AssistantTurn, Completion, GatewayError, Message


class _Adapter(Protocol):
    """Structural type for anything the gateway can drive."""

    def complete(self, model: str, messages: list[Message], **params: object) -> Completion: ...

    def complete_tools(
        self, model: str, messages: list[Message], tools: list[dict], **params: object
    ) -> AssistantTurn: ...


AdapterFactory = Callable[..., _Adapter]


class Gateway:
    def __init__(
        self,
        config: GatewayConfig,
        *,
        telemetry_base: Path | None = None,
        adapter_factory: AdapterFactory | None = None,
    ) -> None:
        self._config = config
        self._telemetry_base = telemetry_base
        # An explicit factory overrides provider dispatch (used by tests to inject a fake);
        # otherwise the adapter is chosen per the role's provider.
        self._adapter_factory = adapter_factory

    def validate(self, *, roles: Iterable[str] | None = None, check_env: bool = True) -> list[str]:
        """Inspect startup viability without building adapters or sending requests."""

        problems: list[str] = [*self._config.warnings]
        selected_roles = tuple(roles) if roles is not None else tuple(self._config.roles)
        configured_models = {role_cfg.model for role_cfg in self._config.roles.values()}

        for model in self._config.pricing:
            if model not in configured_models:
                problems.append(f"pricing model {model!r} does not match any configured role model")

        for role in selected_roles:
            try:
                role_cfg = self._config.resolve(role)
            except GatewayError as exc:
                problems.append(str(exc))
                continue

            if check_env and role_cfg.api_key_env and not os.environ.get(role_cfg.api_key_env):
                problems.append(f"role {role!r}: env var {role_cfg.api_key_env!r} is unset")
            if role_cfg.provider == "litellm" and not _can_import_litellm():
                problems.append(f"role {role!r}: install clonway-cockpit[litellm]")

        return problems

    def _build_adapter(self, role_cfg: RoleConfig, key: str | None) -> _Adapter:
        if self._adapter_factory is not None:
            return self._adapter_factory(role_cfg.base_url, key, timeout=role_cfg.timeout)
        if role_cfg.provider == "litellm":
            return LiteLLMAdapter(key, timeout=role_cfg.timeout, api_base=role_cfg.base_url or None)
        return OpenAICompatibleAdapter(role_cfg.base_url, key, timeout=role_cfg.timeout)

    def complete(self, messages: list[Message], *, role: str) -> str:
        return self._call(list(messages), role, {}).text

    def complete_structured(self, messages: list[Message], schema: dict, *, role: str) -> dict:
        instruction: Message = {
            "role": "system",
            "content": (
                "Respond with ONLY a single JSON object that satisfies this schema "
                f"(no prose, no code fences): {json.dumps(schema)}"
            ),
        }
        # No response_format on purpose. Anthropic's OpenAI-compatible endpoint rejects
        # json_object, and accepts json_schema only as strict=true with additionalProperties
        # false on every object, which the fleet's schemas do not all satisfy. The instruction
        # above plus _extract_json works on every provider.
        comp = self._call([instruction, *messages], role, {})
        return _validate_required(_extract_json(comp.text), schema)

    def complete_tools(
        self, messages: list[Message], tools: list[dict], *, role: str
    ) -> AssistantTurn:
        """One tool-use turn: send ``tools`` (OpenAI-shaped function schemas) and get back
        the assistant's free text and/or its tool-call requests. The caller runs the tools,
        appends the results, and calls again — the gateway owns no loop (thin port)."""
        role_cfg = self._config.resolve(role)
        key = self._key_for(role_cfg, role)
        adapter = self._build_adapter(role_cfg, key)
        params = {**role_cfg.params}
        turn: AssistantTurn | None = None
        ok = True
        err: str | None = None
        try:
            turn = adapter.complete_tools(role_cfg.model, list(messages), list(tools), **params)
            return turn
        except GatewayError as exc:
            ok = False
            err = type(exc).__name__
            raise
        finally:
            usage = turn.usage if turn is not None else None
            record_call(
                self._telemetry_base,
                role=role,
                provider=role_cfg.provider,
                model=role_cfg.model,
                prompt_tokens=usage.prompt_tokens if usage else 0,
                completion_tokens=usage.completion_tokens if usage else 0,
                est_cost=self._config.cost_for(role_cfg.model, usage) if usage else None,
                ok=ok,
                err=err,
            )

    def _key_for(self, role_cfg: RoleConfig, role: str) -> str | None:
        if role_cfg.api_key_env:
            key = os.environ.get(role_cfg.api_key_env)
            if not key:
                raise GatewayError(f"env var {role_cfg.api_key_env!r} is unset for role {role!r}")
            return key
        return None

    def _call(self, messages: list[Message], role: str, extra: dict[str, object]) -> Completion:
        role_cfg = self._config.resolve(role)  # raises on unknown role
        key = self._key_for(role_cfg, role)
        adapter = self._build_adapter(role_cfg, key)
        params = {**role_cfg.params, **extra}
        comp: Completion | None = None
        ok = True
        err: str | None = None
        try:
            comp = adapter.complete(role_cfg.model, messages, **params)
            return comp
        except GatewayError as exc:
            ok = False
            err = type(exc).__name__
            raise
        finally:
            usage = comp.usage if comp is not None else None
            record_call(
                self._telemetry_base,
                role=role,
                provider=role_cfg.provider,
                model=role_cfg.model,
                prompt_tokens=usage.prompt_tokens if usage else 0,
                completion_tokens=usage.completion_tokens if usage else 0,
                est_cost=self._config.cost_for(role_cfg.model, usage) if usage else None,
                ok=ok,
                err=err,
            )


def _extract_json(text: str) -> object:
    """Parse a JSON object out of model text, tolerating prose / ``` fences.

    Heuristic: try the whole string, else the first ``{`` to the last ``}``. This
    fails *closed* — it raises rather than returning a wrong object — but it can't
    recover a reply that contains two JSON objects. The instruction ``complete_structured`` sends keeps
    well-behaved models to one.
    """
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
        raise GatewayError("structured output is not valid JSON") from None


def _validate_required(obj: object, schema: dict) -> dict:
    """Lightweight, dependency-free validation: it's an object and every
    ``schema['required']`` key is present. NOT full JSON Schema."""
    if not isinstance(obj, dict):
        raise GatewayError("structured output is not a JSON object")
    for key in schema.get("required", []):
        if key not in obj:
            raise GatewayError(f"structured output missing required key: {key!r}")
    return obj


def _can_import_litellm() -> bool:
    try:
        __import__("litellm")
    except ImportError:
        return False
    return True
