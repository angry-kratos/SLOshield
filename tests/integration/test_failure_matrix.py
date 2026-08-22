from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from prometheus_client import generate_latest

from sloshield.backends.base import UpstreamResponse
from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.ledger.models import ReservationStatus
from sloshield.main import create_app
from sloshield.models import NormalizedRequest


class PartialStreamBackend:
    def __init__(self) -> None:
        self.closed = 0

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
            raise ConnectionResetError("injected partial stream failure")

        async def close() -> None:
            self.closed += 1

        return UpstreamResponse.streaming_response(
            status_code=200,
            headers={"content-type": "text/event-stream"},
            chunks=chunks(),
            close_callback=close,
        )


def settings(path: Path) -> Settings:
    return Settings(
        environment="test",
        database_path=path,
        provider=ProviderConfig(base_url="http://fake-provider"),
        tenant_policies={
            "default": TenantPolicy(
                requests_per_minute=1_000,
                tokens_per_minute=1_000_000,
                max_tokens_per_request=64,
            )
        },
    )


def body(*, stream: bool = False) -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "failure matrix"}],
        "max_tokens": 8,
        "stream": stream,
    }


async def test_connection_failure_has_typed_response_and_exact_cleanup(
    tmp_path: Path,
) -> None:
    async def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("injected refusal", request=request)

    gateway = create_app(
        settings(tmp_path / "unavailable.db"),
        client_factory=lambda app_settings: httpx.AsyncClient(
            transport=httpx.MockTransport(unavailable)
        ),
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"idempotency-key": "unavailable-operation"},
                json=body(),
            )

        services = gateway.state.services
        reservation = await services.ledger.get("unavailable-operation")
        metrics = generate_latest(services.metrics.registry).decode()
        assert services.admission.active == services.admission.queued == 0

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"
    assert reservation.status is ReservationStatus.SETTLED
    assert reservation.actual_microusd == reservation.reserved_microusd
    assert "sloshield_reserved_budget_microusd 0.0" in metrics
    assert (
        'sloshield_requests_rejected_total{reason="upstream_unavailable"} 1.0'
        in metrics
    )


async def test_partial_stream_failure_terminates_and_records_ambiguous_usage(
    tmp_path: Path,
) -> None:
    backend = PartialStreamBackend()
    gateway = create_app(
        settings(tmp_path / "partial-stream.db"),
        backend_factory=lambda client, app_settings: backend,
    )

    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=gateway,
                raise_app_exceptions=True,
            ),
            base_url="http://gateway",
        ) as client:
            with pytest.raises((ConnectionResetError, BaseExceptionGroup)):
                async with client.stream(
                    "POST",
                    "/v1/chat/completions",
                    headers={"idempotency-key": "partial-operation"},
                    json=body(stream=True),
                ) as response:
                    await response.aread()

        services = gateway.state.services
        reservation = await services.ledger.get("partial-operation")
        metrics = generate_latest(services.metrics.registry).decode()
        assert services.admission.active == services.admission.queued == 0

    assert backend.closed == 1
    assert reservation.status is ReservationStatus.SETTLED
    assert reservation.actual_microusd == reservation.reserved_microusd
    assert 'sloshield_requests_completed_total{outcome="stream_error"} 1.0' in metrics
    assert "sloshield_reserved_budget_microusd 0.0" in metrics
