from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from sloshield.models import Usage

_EVENT_BOUNDARY = re.compile(rb"\r\n\r\n|\n\n")


def usage_from_json(body: bytes) -> Usage | None:
    try:
        decoded = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(decoded, dict):
        return None
    raw_usage = decoded.get("usage")
    if not isinstance(raw_usage, dict):
        return None
    input_tokens = raw_usage.get(
        "prompt_tokens",
        raw_usage.get("input_tokens"),
    )
    output_tokens = raw_usage.get(
        "completion_tokens",
        raw_usage.get("output_tokens"),
    )
    if (
        not isinstance(input_tokens, int)
        or isinstance(input_tokens, bool)
        or not isinstance(output_tokens, int)
        or isinstance(output_tokens, bool)
        or input_tokens < 0
        or output_tokens < 0
    ):
        return None
    return Usage(input_tokens, output_tokens)


@dataclass(slots=True)
class UsageCapturingStream:
    """Relay SSE bytes unchanged while observing valid final usage metadata."""

    source: AsyncIterator[bytes]
    usage: Usage | None = None
    _buffer: bytes = field(default=b"", init=False, repr=False)

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self.source:
            self._inspect(chunk)
            yield chunk

    def _inspect(self, chunk: bytes) -> None:
        self._buffer += chunk
        *events, self._buffer = _EVENT_BOUNDARY.split(self._buffer)
        for event in events:
            for line in event.splitlines():
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    continue
                try:
                    decoded = json.loads(payload)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(decoded, dict):
                    continue
                usage = decoded.get("usage")
                if not isinstance(usage, dict):
                    continue
                input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
                output_tokens = usage.get(
                    "completion_tokens",
                    usage.get("output_tokens"),
                )
                if (
                    isinstance(input_tokens, int)
                    and not isinstance(input_tokens, bool)
                    and isinstance(output_tokens, int)
                    and not isinstance(output_tokens, bool)
                    and input_tokens >= 0
                    and output_tokens >= 0
                ):
                    self.usage = Usage(input_tokens, output_tokens)
