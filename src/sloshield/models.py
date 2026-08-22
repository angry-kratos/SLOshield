from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


class TerminalReason(StrEnum):
    """Stable classifications for the eventual request lifecycle."""

    COMPLETED = "completed"
    CLIENT_CANCELLED = "client_cancelled"
    QUEUE_DEADLINE_EXCEEDED = "queue_deadline_exceeded"
    QUEUE_FULL = "queue_full"
    RATE_LIMITED = "rate_limited"
    BUDGET_EXHAUSTED = "budget_exhausted"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    UPSTREAM_ERROR = "upstream_error"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True, slots=True)
class Usage:
    """Provider-independent token usage used by later settlement code."""

    input_tokens: int
    output_tokens: int

    def __post_init__(self) -> None:
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise ValueError("token counts must be non-negative")

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True, slots=True)
class NormalizedRequest:
    """Framework-independent input shared by gateway policy components.

    ``body`` contains JSON-compatible data and is treated as immutable after
    normalization. Generated lifecycle metadata and estimates are deliberately
    excluded from the idempotency fingerprint.
    """

    request_id: str
    tenant_id: str
    idempotency_key: str
    backend_name: str
    model_name: str
    received_at: datetime
    queue_deadline: float
    provider_deadline: float
    estimated_input_tokens: int
    maximum_output_tokens: int
    estimated_cost_microusd: int
    stream: bool
    body: JsonObject

    def __post_init__(self) -> None:
        required_text = {
            "request_id": self.request_id,
            "tenant_id": self.tenant_id,
            "idempotency_key": self.idempotency_key,
            "backend_name": self.backend_name,
            "model_name": self.model_name,
        }
        for field_name, value in required_text.items():
            if not value:
                raise ValueError(f"{field_name} must not be empty")
        if self.received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware")
        if self.queue_deadline <= 0 or self.provider_deadline <= 0:
            raise ValueError("monotonic deadlines must be positive")
        if self.estimated_input_tokens < 0:
            raise ValueError("estimated_input_tokens must be non-negative")
        if self.maximum_output_tokens <= 0:
            raise ValueError("maximum_output_tokens must be positive")
        if self.estimated_cost_microusd < 0:
            raise ValueError("estimated_cost_microusd must be non-negative")

        # Reject non-JSON values and non-standard NaN/Infinity at the boundary.
        self._canonical_fingerprint_input()

    @property
    def estimated_total_tokens(self) -> int:
        return self.estimated_input_tokens + self.maximum_output_tokens

    @property
    def fingerprint(self) -> str:
        canonical = self._canonical_fingerprint_input()
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _canonical_fingerprint_input(self) -> str:
        semantic_request = {
            "backend_name": self.backend_name,
            "model_name": self.model_name,
            "maximum_output_tokens": self.maximum_output_tokens,
            "stream": self.stream,
            "body": self.body,
        }
        return json.dumps(
            semantic_request,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )


def new_request_id() -> str:
    """Return an opaque identifier for one gateway execution attempt."""

    return uuid4().hex

