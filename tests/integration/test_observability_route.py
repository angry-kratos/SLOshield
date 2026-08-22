from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


async def test_request_emits_safe_events_and_updates_metrics(
    caplog,
    tmp_path: Path,
) -> None:
    provider_state = FakeProviderState()
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )

    def upstream_client_factory(settings: Settings) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=provider_transport)

    settings = Settings(
        environment="test",
        database_path=tmp_path / "observability.db",
        provider=ProviderConfig(base_url="http://fake-provider"),
        tenant_policies={
            "tenant-a": TenantPolicy(max_tokens_per_request=64),
        },
    )
    gateway = create_app(settings, client_factory=upstream_client_factory)
    lifecycle_logger = logging.getLogger("sloshield.lifecycle")
    lifecycle_logger.addHandler(caplog.handler)

    try:
        async with gateway.router.lifespan_context(gateway):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=gateway),
                base_url="http://gateway",
            ) as client:
                response = await client.post(
                    "/v1/chat/completions",
                    headers={
                        "x-request-id": "observable-request",
                        "x-tenant-id": "tenant-a",
                        "idempotency-key": "observable-operation",
                        "authorization": "Bearer must-not-leak",
                    },
                    json={
                        "model": "fake-model",
                        "messages": [
                            {"role": "user", "content": "private prompt"}
                        ],
                        "max_tokens": 8,
                    },
                )
                metrics = await client.get("/metrics")

            services = gateway.state.services
            assert services.admission.queued == 0
            assert services.admission.active == 0
    finally:
        lifecycle_logger.removeHandler(caplog.handler)

    assert response.status_code == 200
    events = [getattr(record, "event", None) for record in caplog.records]
    assert events == [
        "request_received",
        "quota_checked",
        "budget_reserved",
        "queued",
        "admitted",
        "provider_dispatched",
        "budget_settled",
        "request_completed",
    ]
    for record in caplog.records:
        assert record.request_id == "observable-request"
        assert record.tenant_id == "tenant-a"

    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "private prompt" not in log_text
    assert "must-not-leak" not in log_text

    assert metrics.status_code == 200
    rendered = metrics.text
    assert "sloshield_requests_received_total 1.0" in rendered
    assert "sloshield_requests_admitted_total 1.0" in rendered
    assert 'sloshield_requests_completed_total{outcome="success"} 1.0' in rendered
    assert "sloshield_queue_depth 0.0" in rendered
    assert "sloshield_active_requests 0.0" in rendered
    assert "observable-request" not in rendered
    assert "tenant-a" not in rendered


async def test_invalid_body_is_counted_and_logged_without_body_content(
    caplog,
    tmp_path: Path,
) -> None:
    settings = Settings(
        environment="test",
        database_path=tmp_path / "invalid-observability.db",
        provider=ProviderConfig(base_url="http://fake-provider"),
    )
    gateway = create_app(settings)
    lifecycle_logger = logging.getLogger("sloshield.lifecycle")
    lifecycle_logger.addHandler(caplog.handler)
    try:
        async with gateway.router.lifespan_context(gateway):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=gateway),
                base_url="http://gateway",
            ) as client:
                response = await client.post(
                    "/v1/chat/completions",
                    headers={"x-request-id": "invalid-observable"},
                    content=b'{"secret":"must-not-leak"',
                )
                metrics = await client.get("/metrics")
    finally:
        lifecycle_logger.removeHandler(caplog.handler)

    assert response.status_code == 400
    assert [record.event for record in caplog.records] == [
        "request_received",
        "request_failed",
    ]
    assert caplog.records[-1].reason == "invalid_request"
    assert "must-not-leak" not in "\n".join(
        record.getMessage() for record in caplog.records
    )
    assert "sloshield_requests_received_total 1.0" in metrics.text
    assert (
        'sloshield_requests_rejected_total{reason="invalid_request"} 1.0'
        in metrics.text
    )
