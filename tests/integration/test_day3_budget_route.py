from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from fake_provider.scenarios import FakeScenario
from sloshield.config import ModelPricing, ProviderConfig, Settings, TenantPolicy
from sloshield.ledger.models import ReservationStatus
from sloshield.main import create_app


def settings(database_path: Path, *, budget_microusd: int = 1_000) -> Settings:
    return Settings(
        environment="test",
        database_path=database_path,
        provider=ProviderConfig(
            base_url="http://fake-provider",
            timeout_seconds=2,
            model_pricing={
                "priced-model": ModelPricing(
                    input_microusd_per_million_tokens=1_000_000,
                    output_microusd_per_million_tokens=2_000_000,
                )
            },
        ),
        tenant_policies={
            "default": TenantPolicy(
                requests_per_minute=1_000,
                tokens_per_minute=1_000_000,
                budget_microusd=budget_microusd,
                max_tokens_per_request=64,
            )
        },
    )


def body(*, model: str = "priced-model", stream: bool = False) -> dict[str, object]:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 8,
        "stream": stream,
    }


@asynccontextmanager
async def app_client(
    database_path: Path,
    provider_state: FakeProviderState,
    *,
    budget_microusd: int = 1_000,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )
    app = create_app(
        settings=settings(database_path, budget_microusd=budget_microusd),
        client_factory=lambda app_settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            yield app, client


async def test_normal_request_records_honest_actual_overrun(tmp_path: Path) -> None:
    state = FakeProviderState()
    async with app_client(tmp_path / "normal.db", state) as (app, client):
        response = await client.post(
            "/v1/chat/completions",
            json=body(),
            headers={"Idempotency-Key": "normal-operation"},
        )

        reservation = await app.state.services.ledger.get("normal-operation")
        assert response.status_code == 200
        assert reservation.reserved_microusd == 32
        assert reservation.actual_microusd == 44
        assert reservation.status is ReservationStatus.OVERRUN
        assert await app.state.services.ledger.totals("default") == (1_000, 44, 0)


async def test_streaming_usage_settles_after_complete_relay(tmp_path: Path) -> None:
    state = FakeProviderState()
    async with app_client(tmp_path / "stream.db", state) as (app, client):
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            json=body(stream=True),
            headers={"Idempotency-Key": "stream-operation"},
        ) as response:
            content = await response.aread()

        reservation = await app.state.services.ledger.get("stream-operation")
        assert response.status_code == 200
        assert content.endswith(b"data: [DONE]\n\n")
        assert reservation.actual_microusd == 44
        assert reservation.status is ReservationStatus.OVERRUN
        assert app.state.services.admission.active == 0


async def test_provider_failure_is_conservatively_settled(tmp_path: Path) -> None:
    state = FakeProviderState(
        scenario=FakeScenario.model_validate({"_test_fail_status": 500})
    )
    async with app_client(tmp_path / "provider-failure.db", state) as (app, client):
        response = await client.post(
            "/v1/chat/completions",
            json=body(),
            headers={"Idempotency-Key": "failed-operation"},
        )

        reservation = await app.state.services.ledger.get("failed-operation")
        assert response.status_code == 502
        assert reservation.status is ReservationStatus.SETTLED
        assert reservation.actual_microusd == reservation.reserved_microusd == 32
        assert await app.state.services.ledger.totals("default") == (1_000, 32, 0)


async def test_duplicate_key_does_not_dispatch_or_charge_twice(tmp_path: Path) -> None:
    state = FakeProviderState()
    async with app_client(tmp_path / "duplicate.db", state) as (app, client):
        headers = {"Idempotency-Key": "same-operation"}
        first = await client.post("/v1/chat/completions", json=body(), headers=headers)
        second = await client.post("/v1/chat/completions", json=body(), headers=headers)

        assert first.status_code == 200
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "duplicate_request"
        assert len(state.received_requests) == 1
        assert await app.state.services.ledger.totals("default") == (1_000, 44, 0)


async def test_unknown_pricing_rejects_before_ledger_or_provider(tmp_path: Path) -> None:
    state = FakeProviderState()
    async with app_client(tmp_path / "unknown.db", state) as (app, client):
        response = await client.post(
            "/v1/chat/completions",
            json=body(model="unknown-model"),
            headers={"Idempotency-Key": "unknown-operation"},
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "unknown_pricing"
        assert state.received_requests == []
        assert await app.state.services.ledger.totals("default") == (1_000, 0, 0)


async def test_changed_request_with_same_key_is_idempotency_conflict(
    tmp_path: Path,
) -> None:
    state = FakeProviderState()
    async with app_client(tmp_path / "conflict.db", state) as (app, client):
        headers = {"Idempotency-Key": "conflicting-operation"}
        first = await client.post("/v1/chat/completions", json=body(), headers=headers)
        changed = await client.post(
            "/v1/chat/completions",
            json={**body(), "messages": [{"role": "user", "content": "changed"}]},
            headers=headers,
        )

        assert first.status_code == 200
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "idempotency_conflict"
        assert len(state.received_requests) == 1
        assert await app.state.services.ledger.totals("default") == (1_000, 44, 0)


async def test_budget_exhaustion_rejects_before_provider_dispatch(
    tmp_path: Path,
) -> None:
    state = FakeProviderState()
    async with app_client(
        tmp_path / "exhausted.db",
        state,
        budget_microusd=31,
    ) as (app, client):
        response = await client.post(
            "/v1/chat/completions",
            json=body(),
            headers={"Idempotency-Key": "unaffordable-operation"},
        )

        assert response.status_code == 402
        assert response.json()["error"]["code"] == "budget_exhausted"
        assert state.received_requests == []
        assert await app.state.services.ledger.totals("default") == (31, 0, 0)
