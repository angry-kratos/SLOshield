from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Final


_LOGGER_NAME: Final = "sloshield.lifecycle"


class JsonFormatter(logging.Formatter):
    """Render only the bounded, non-content fields SLOShield deliberately logs."""

    def format(self, record: logging.LogRecord) -> str:
        document: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": getattr(record, "event", record.getMessage()),
            "request_id": getattr(record, "request_id", None),
            "tenant_id": getattr(record, "tenant_id", None),
        }
        for field in (
            "reason",
            "backend",
            "status_code",
            "duration_seconds",
            "amount_microusd",
            "input_tokens",
            "output_tokens",
        ):
            value = getattr(record, field, None)
            if value is not None:
                document[field] = value
        if record.exc_info is not None:
            document["exception"] = record.exc_info[0].__name__
        return json.dumps(document, separators=(",", ":"), ensure_ascii=True)


class LifecycleLogger:
    """A narrow logging API that cannot accept bodies, prompts, or credentials."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(_LOGGER_NAME)

    def event(
        self,
        event: str,
        *,
        request_id: str,
        tenant_id: str,
        reason: str | None = None,
        backend: str | None = None,
        status_code: int | None = None,
        duration_seconds: float | None = None,
        amount_microusd: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        level: int = logging.INFO,
    ) -> None:
        self._logger.log(
            level,
            event,
            extra={
                "event": event,
                "request_id": request_id,
                "tenant_id": tenant_id,
                "reason": reason,
                "backend": backend,
                "status_code": status_code,
                "duration_seconds": duration_seconds,
                "amount_microusd": amount_microusd,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            },
        )


def configure_logging() -> None:
    """Install one JSON handler without mutating the process root logger."""

    logger = logging.getLogger(_LOGGER_NAME)
    if any(getattr(handler, "_sloshield_json", False) for handler in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler._sloshield_json = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
