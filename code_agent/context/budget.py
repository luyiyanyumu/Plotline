"""Request-wide context pressure without model calls or persisted prompt bodies.

Token estimates are planning hints, never provider tokenization or billing.
Successful provider usage can anchor an unchanged request prefix in memory.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from code_agent.context.compact import messages_size_chars
from code_agent.models.events import ProviderPayload
from code_agent.providers.capacity import estimate_tokens, price_message

DEFAULT_HISTORY_CHARS = 24_000


def _history_cap(*, fallback: bool = False) -> int | None:
    raw = os.environ.get("CODE_AGENT_HISTORY_BUDGET")
    if raw is None:
        return DEFAULT_HISTORY_CHARS if fallback else None
    return max(0, int(raw))


def _message_wire(message: dict[str, Any]) -> dict[str, Any]:
    # This temporary wire surface is only priced/hashed in memory. In particular,
    # opaque provider protocol state must never enter diagnostics or transcripts.
    wire = {key: value for key, value in message.items() if not key.startswith("_")}
    payload = message.get("_provider_payload")
    if isinstance(payload, ProviderPayload):
        wire.update(payload.openai_fields())
    return wire


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class _UsageAnchor:
    system: tuple[bytes, ...]
    prefix: tuple[bytes, ...]
    estimated_tokens: int
    input_tokens: int


class RequestContextBudget:
    """Price one stable system/tool surface and successive message prefixes.

    Reuse the instance during a run. Construct a new one when tool schemas or
    model capacity change; tools are materialized once, never queried again.
    ``history_char_limit`` budgets *only non-system messages*, suitable for
    SourceContext.fit. The provider's final capacity preflight remains required.
    """

    def __init__(
        self, window_tokens: int | None, *, system_prompt: str = "",
        tools: Iterable[dict[str, Any]] = (), max_output_tokens: int | None = None,
        pressure_ratio: float = 0.8, model: str = "",
    ):
        if not 0 < pressure_ratio <= 1:
            raise ValueError("pressure_ratio must be greater than zero and at most one")
        self.window_tokens = int(window_tokens) if window_tokens and window_tokens > 0 else None
        self.max_output_tokens = max(0, int(max_output_tokens or 0))
        self.system_prompt = system_prompt
        self.model = model
        schemas = [row.get("function", row) for row in tools]
        self._tools_tokens = estimate_tokens(_canonical_json(schemas)) if schemas else 0
        self.hard_input_tokens = (max(0, self.window_tokens - self.max_output_tokens)
                                  if self.window_tokens else None)
        self.pressure_input_tokens = (int(self.hard_input_tokens * pressure_ratio)
                                      if self.window_tokens else None)
        self._anchor: _UsageAnchor | None = None

    def _surface(
        self, messages: Iterable[dict[str, Any]], *, prefix_size: int | None = None,
        fingerprint_all: bool = False,
    ) -> tuple[int, tuple[bytes, ...], tuple[bytes, ...]]:
        """Price all rows and fingerprint only the requested prefix and system rows.

        Recording provider usage fingerprints the entire request. Without a
        usage anchor, the estimate needs no fingerprints.
        """
        rows = list(messages)
        if not any(row.get("role") == "system" for row in rows) and self.system_prompt:
            rows = [{"role": "system", "content": self.system_prompt}, *rows]
        if fingerprint_all:
            prefix_size = len(rows)
        estimated = self._tools_tokens
        prefix, system = [], []
        for index, row in enumerate(rows):
            wire = _message_wire(row)
            priced, image_tokens = price_message(wire, model=self.model)
            text = _canonical_json(priced)
            estimated += estimate_tokens(text) + image_tokens + 4
            in_prefix = prefix_size is not None and index < prefix_size
            is_system = prefix_size is not None and row.get("role") == "system"
            if in_prefix or is_system:
                # A same-length image replacement must invalidate the anchor.
                identity = _canonical_json(wire) if image_tokens else text
                fingerprint = hashlib.sha256(identity.encode("utf-8")).digest()
                if in_prefix:
                    prefix.append(fingerprint)
                if is_system:
                    system.append(fingerprint)
        return estimated, tuple(system), tuple(prefix)

    def estimate_input_tokens(self, messages: Iterable[dict[str, Any]]) -> int:
        anchor = self._anchor
        estimated, system, prefix = self._surface(
            messages, prefix_size=len(anchor.prefix) if anchor else None,
        )
        if anchor is not None and system == anchor.system and prefix == anchor.prefix:
            return anchor.input_tokens + max(0, estimated - anchor.estimated_tokens)
        return estimated

    def observe_usage(self, messages: Iterable[dict[str, Any]], input_tokens: int) -> bool:
        """Anchor only a caller-confirmed successful request with valid usage.

        The caller must pass that exact request, not its assistant response or a
        later history. Zero/missing/invalid usage leaves a prior anchor intact.
        Only hashes and scalar counts are retained, never prompt text or keys.
        """
        if (isinstance(input_tokens, bool) or not isinstance(input_tokens, int) or input_tokens <= 0
                or self.window_tokens is not None and input_tokens > self.window_tokens):
            return False
        estimated, system, prefix = self._surface(messages, fingerprint_all=True)
        self._anchor = _UsageAnchor(system, prefix, estimated, input_tokens)
        return True

    def under_pressure(self, messages: Iterable[dict[str, Any]]) -> bool:
        rows = list(messages)
        chars = messages_size_chars(row for row in rows if row.get("role") != "system")
        cap = _history_cap(fallback=self.window_tokens is None)
        return (cap is not None and chars > cap or self.pressure_input_tokens is not None
                and self.estimate_input_tokens(rows) > self.pressure_input_tokens)

    def history_char_limit(self, messages: Iterable[dict[str, Any]]) -> int:
        """Translate complete-request pressure using this history's text density.

        Under pressure, scale only the non-system allowance. Below pressure,
        always admit the unchanged history so fitting cannot slide old results.
        This estimate cannot authorize truncating fixed user/system constraints.
        """
        rows = list(messages)
        history_chars = messages_size_chars(row for row in rows if row.get("role") != "system")
        cap = _history_cap(fallback=self.window_tokens is None)
        if self.pressure_input_tokens is None:
            return cap if cap is not None else DEFAULT_HISTORY_CHARS
        input_tokens = self.estimate_input_tokens(rows)
        fixed_rows = [row for row in rows if row.get("role") == "system"]
        fixed_tokens, _, _ = self._surface(fixed_rows)
        available = max(0, self.pressure_input_tokens - fixed_tokens)
        if input_tokens <= self.pressure_input_tokens:
            # ASCII-equivalent headroom is only a starting allowance; the next
            # real request is repriced including its actual UTF-8 density.
            limit = max(history_chars, int(available * 2.2))
        else:
            history_tokens = max(1, input_tokens - fixed_tokens)
            limit = min(max(0, history_chars - 1), int(history_chars * available / history_tokens))
        return min(limit, cap) if cap is not None else limit


def request_context_budget(window_tokens: int | None, **kwargs: Any) -> RequestContextBudget:
    """Compatibility factory for callers assembling a single schema snapshot."""
    return RequestContextBudget(window_tokens, **kwargs)
