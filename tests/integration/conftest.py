from __future__ import annotations

import asyncio
from pathlib import Path
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi import FastAPI

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from sloshield.config import ProviderConfig, Settings
from sloshield.main import create_app as create_gateway_app


@asynccontextmanager
async def run_server(app: FastAPI, port: int) -> AsyncIterator[str]:
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="critical",
        lifespan="on",
        access_log=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(), name=f"test-uvicorn-{port}")
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("test server exited before startup")
                await asyncio.sleep(0)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)


@pytest.fixture
def live_provider_state() -> FakeProviderState:
    return FakeProviderState()


@pytest.fixture
async def fake_provider_url(
    live_provider_state: FakeProviderState,
    unused_tcp_port_factory: Callable[[], int],
) -> AsyncIterator[str]:
    port = unused_tcp_port_factory()
    async with run_server(
        create_provider_app(state=live_provider_state),
        port,
    ) as url:
        yield url


@pytest.fixture
def fake_provider_requests(
    live_provider_state: FakeProviderState,
) -> list[Mapping[str, object]]:
    return live_provider_state.received_requests  # type: ignore[return-value]


@pytest.fixture
async def gateway_url(
    fake_provider_url: str,
    unused_tcp_port_factory: Callable[[], int],
) -> AsyncIterator[str]:
    settings = Settings(
        environment="test",
        database_path=Path(":memory:"),
        provider=ProviderConfig(
            base_url=fake_provider_url,
            timeout_seconds=0.1,
        ),
    )
    port = unused_tcp_port_factory()
    async with run_server(create_gateway_app(settings=settings), port) as url:
        yield url
