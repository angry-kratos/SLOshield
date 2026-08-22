from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from sloshield.config import ProviderConfig, Settings
from sloshield.main import create_app


class TrackingAsyncClient(httpx.AsyncClient):
    def __init__(self) -> None:
        super().__init__(transport=httpx.MockTransport(self._respond))
        self.close_calls = 0

    @staticmethod
    async def _respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{}", request=request)

    async def aclose(self) -> None:
        self.close_calls += 1
        await super().aclose()


def make_settings() -> Settings:
    return Settings(
        environment="test",
        database_path=Path(":memory:"),
        provider=ProviderConfig(
            base_url="http://fake-provider",
            timeout_seconds=2.0,
        ),
    )


async def get(
    app_client_factory: Callable[[], httpx.AsyncClient],
    path: str,
) -> httpx.Response:
    async with app_client_factory() as client:
        return await client.get(path)


def downstream_client_factory(app: FastAPI) -> Callable[[], httpx.AsyncClient]:
    def create_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        )

    return create_client


async def test_lifespan_creates_and_closes_one_shared_client() -> None:
    settings = make_settings()
    created_clients: list[TrackingAsyncClient] = []
    observed_settings: list[Settings] = []

    def client_factory(injected_settings: Settings) -> httpx.AsyncClient:
        observed_settings.append(injected_settings)
        client = TrackingAsyncClient()
        created_clients.append(client)
        return client

    app = create_app(settings=settings, client_factory=client_factory)

    assert created_clients == []
    async with app.router.lifespan_context(app):
        assert created_clients == [app.state.services.http_client]
        assert app.state.services.settings is settings
        assert app.state.services.ready is True
        assert created_clients[0].close_calls == 0

    assert observed_settings == [settings]
    assert app.state.services.ready is False
    assert created_clients[0].close_calls == 1
    assert created_clients[0].is_closed is True


async def test_health_and_readiness_follow_lifespan_state() -> None:
    tracked_client = TrackingAsyncClient()
    app = create_app(
        settings=make_settings(),
        client_factory=lambda settings: tracked_client,
    )
    make_client = downstream_client_factory(app)

    before_health = await get(make_client, "/healthz")
    before_ready = await get(make_client, "/readyz")

    async with app.router.lifespan_context(app):
        during_health = await get(make_client, "/healthz")
        during_ready = await get(make_client, "/readyz")

    after_health = await get(make_client, "/healthz")
    after_ready = await get(make_client, "/readyz")

    assert before_health.status_code == 200
    assert during_health.status_code == 200
    assert after_health.status_code == 200
    assert before_ready.status_code == 503
    assert during_ready.status_code == 200
    assert during_ready.json() == {"status": "ready"}
    assert after_ready.status_code == 503


async def test_failed_startup_never_becomes_ready() -> None:
    def failing_client_factory(settings: Settings) -> httpx.AsyncClient:
        raise RuntimeError("injected startup failure")

    app = create_app(
        settings=make_settings(),
        client_factory=failing_client_factory,
    )
    make_client = downstream_client_factory(app)

    with pytest.raises(RuntimeError, match="injected startup failure"):
        async with app.router.lifespan_context(app):
            pytest.fail("lifespan yielded after failed initialization")

    response = await get(make_client, "/readyz")
    assert response.status_code == 503
