"""Client disconnects over real sockets, through Uvicorn."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from fake_provider.scenarios import FakeScenario
from sloshield.config import ModelPricing, ProviderConfig, Settings
from sloshield.main import create_app
from tests.integration.conftest import run_server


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
