from __future__ import annotations

import json
import logging

from prometheus_client import generate_latest

from sloshield.observability.logging import JsonFormatter, LifecycleLogger
from sloshield.observability.metrics import GatewayMetrics


def test_lifecycle_log_is_correlated_without_sensitive_content() -> None:
    record = logging.LogRecord(
        name="sloshield.lifecycle",
        level=logging.INFO,
        pathname=__file__,
        lineno=12,
        msg="request_received",
        args=(),
        exc_info=None,
    )
    record.request_id = "request-123"
    record.tenant_id = "tenant-a"
    record.event = "request_received"
    record.reason = None

    rendered = JsonFormatter().format(record)
    document = json.loads(rendered)

    assert document["event"] == "request_received"
    assert document["request_id"] == "request-123"
    assert document["tenant_id"] == "tenant-a"
    assert "prompt" not in document
    assert "authorization" not in document


def test_logger_api_accepts_only_bounded_lifecycle_fields(
    caplog,
) -> None:
    logger = LifecycleLogger(logging.getLogger("test.lifecycle"))

    with caplog.at_level(logging.INFO, logger="test.lifecycle"):
        logger.event(
            "request_failed",
            request_id="request-123",
            tenant_id="tenant-a",
            reason="queue_full",
            backend="fake",
        )

    record = caplog.records[0]
    assert record.event == "request_failed"
    assert record.reason == "queue_full"
    assert not hasattr(record, "prompt")
    assert not hasattr(record, "api_key")


def test_prometheus_labels_are_bounded_and_never_identify_requests_or_tenants() -> None:
    metrics = GatewayMetrics()
    metrics.requests_received.inc()
    metrics.requests_rejected.labels(reason="queue_full").inc()
    metrics.observe_admission(queued=2, active=1)

    rendered = generate_latest(metrics.registry).decode()

    assert "sloshield_requests_received_total 1.0" in rendered
    assert 'sloshield_requests_rejected_total{reason="queue_full"} 1.0' in rendered
    assert "sloshield_queue_depth 2.0" in rendered
    assert "sloshield_active_requests 1.0" in rendered
    assert "request_id" not in rendered
    assert "tenant_id" not in rendered

