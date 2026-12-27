"""Client disconnects over real sockets, before any response has started.

Uvicorn does not cancel a request handler when the client goes away; it only
delivers ``http.disconnect`` to whoever reads the ASGI channel. In-process
transports cancel the handler directly, so they cannot catch this.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from fake_provider.scenarios import FakeScenario
from sloshield.backends.base import UpstreamResponse
from sloshield.config import ModelPricing, ProviderConfig, Settings
from sloshield.main import create_app
from sloshield.models import NormalizedRequest
from tests.integration.conftest import run_server


class GatedBackend:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls: list[str] = []

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        self.calls.append(request.request_id)
        self.started.set()
        await self.release.wait()
        return UpstreamResponse.buffered(status_code=200, headers={}, body=b"{}")


@pytest.mark.parametrize("stream", [False, True])
async def test_disconnect_while_queued_is_never_dispatched(
    stream: bool,
    unused_tcp_port_factory: Callable[[], int],
) -> None:
    backend = GatedBackend()
    app = create_app(
        Settings(
            environment="test",
            database_path=Path(":memory:"),
            max_concurrency=1,
            max_queue_size=4,
            shutdown_grace_seconds=0.1,
            provider=ProviderConfig(base_url="http://unused-provider"),
        ),
        backend_factory=lambda client, settings: backend,
    )

    def body(streaming: bool) -> dict[str, object]:
        return {
            "model": "fake-model",
            "messages": [{"role": "user", "content": "hello"}],
            "max_tokens": 1,
            "stream": streaming,
        }

    async with run_server(app, unused_tcp_port_factory()) as url:
        admission = app.state.services.admission
        endpoint = f"{url}/v1/chat/completions"
        async with httpx.AsyncClient(timeout=5) as client:
            first = asyncio.create_task(
                client.post(
                    endpoint,
                    headers={"x-request-id": "active"},
                    json=body(False),
                )
            )
            async with asyncio.timeout(2):
                await backend.started.wait()

            abandoned = asyncio.create_task(
                client.post(
                    endpoint,
                    headers={"x-request-id": "abandoned"},
                    json=body(stream),
                )
            )
            async with asyncio.timeout(2):
                while admission.queued != 1:
                    await asyncio.sleep(0.005)
            abandoned.cancel()
            await asyncio.gather(abandoned, return_exceptions=True)

            try:
                async with asyncio.timeout(2):
                    while admission.queued != 0:
                        await asyncio.sleep(0.005)
            finally:
                backend.release.set()
                response = await first

        assert response.status_code == 200
        reservation = await app.state.services.ledger.get("abandoned")
        assert backend.calls == ["active"]
        assert reservation.status.value == "released"
        assert admission.active == 0


async def test_disconnect_mid_stream_settles_budget_and_returns_capacity(
    unused_tcp_port_factory: Callable[[], int],
) -> None:
    provider_state = FakeProviderState(
        scenario=FakeScenario.model_validate(
            {"_test_chunks": 100, "_test_chunk_interval_ms": 20}
        )
    )
    async with run_server(
        create_provider_app(state=provider_state), unused_tcp_port_factory()
    ) as provider_url:
        app = create_app(
            Settings(
                environment="test",
                database_path=Path(":memory:"),
                provider=ProviderConfig(
                    base_url=provider_url,
                    model_pricing={
                        "fake-model": ModelPricing(
                            output_microusd_per_million_tokens=1_000_000_000
                        )
                    },
                ),
            )
        )
        async with run_server(app, unused_tcp_port_factory()) as url:
            services = app.state.services
            async with httpx.AsyncClient(timeout=5) as client:
                async with client.stream(
                    "POST",
                    f"{url}/v1/chat/completions",
                    headers={"idempotency-key": "abandoned-stream"},
                    json={
                        "model": "fake-model",
                        "messages": [{"role": "user", "content": "hello"}],
                        "max_tokens": 1,
                        "stream": True,
                    },
                ) as response:
                    await anext(response.aiter_bytes())
                    assert services.admission.active == 1

            async with asyncio.timeout(2):
                await provider_state.stream_closed.wait()
                while services.admission.active != 0:
                    await asyncio.sleep(0.005)

            reservation = await services.ledger.get("abandoned-stream")
            _, spent, reserved = await services.ledger.totals("default")
            assert reservation.status.value == "settled"
            assert (spent, reserved) == (1_000, 0)
            assert services.metrics.reserved_budget_microusd._value.get() == 0
