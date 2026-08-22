import asyncio
from pathlib import Path

import httpx
from fastapi import FastAPI

from sloshield.backends.base import UpstreamResponse
from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app
from sloshield.models import NormalizedRequest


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


def settings(*, queue_size: int = 1, queue_wait: float = 1.0) -> Settings:
    return Settings(
        environment="test",
        database_path=Path(":memory:"),
        max_concurrency=1,
        max_queue_size=queue_size,
        max_queue_wait_seconds=queue_wait,
        shutdown_grace_seconds=0.1,
        provider=ProviderConfig(
            base_url="http://unused-provider",
            requests_per_minute=1_000,
            tokens_per_minute=1_000_000,
        ),
        tenant_policies={
            "default": TenantPolicy(
                requests_per_minute=1_000,
                tokens_per_minute=1_000_000,
            )
        },
    )


def body() -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 1,
    }


async def wait_for_queue(app: FastAPI, depth: int) -> None:
    async with asyncio.timeout(1):
        while app.state.services.admission.queued != depth:
            await asyncio.sleep(0)


async def wait_for_backend_start(
    backend: GatedBackend,
    request_task: asyncio.Task[httpx.Response],
) -> None:
    started_task = asyncio.create_task(backend.started.wait())
    done, _ = await asyncio.wait(
        {started_task, request_task},
        timeout=1,
        return_when=asyncio.FIRST_COMPLETED,
    )
    if started_task in done:
        return
    started_task.cancel()
    await asyncio.gather(started_task, return_exceptions=True)
    if request_task in done:
        response = request_task.result()
        raise AssertionError(
            f"first request ended before backend dispatch: "
            f"{response.status_code} {response.text}"
        )
    raise AssertionError("first request neither dispatched nor completed")


async def test_http_queue_full_is_immediate_and_never_dispatches() -> None:
    backend = GatedBackend()
    app = create_app(
        settings=settings(),
        backend_factory=lambda client, app_settings: backend,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            first = asyncio.create_task(client.post("/v1/chat/completions", json=body()))
            await wait_for_backend_start(backend, first)
            second = asyncio.create_task(client.post("/v1/chat/completions", json=body()))
            await wait_for_queue(app, 1)

            rejected = await client.post("/v1/chat/completions", json=body())
            assert rejected.status_code == 503
            assert rejected.json()["error"]["code"] == "queue_full"
            assert len(backend.calls) == 1
            metrics = await client.get("/metrics")
            assert "sloshield_requests_queued_total 2.0" in metrics.text

            backend.release.set()
            completed = await asyncio.gather(first, second)
            assert [response.status_code for response in completed] == [200, 200]
            assert app.state.services.admission.active == 0
            assert app.state.services.admission.queued == 0


async def test_http_queue_deadline_removes_waiting_request() -> None:
    backend = GatedBackend()
    app = create_app(
        settings=settings(queue_wait=1),
        backend_factory=lambda client, app_settings: backend,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            first = asyncio.create_task(client.post("/v1/chat/completions", json=body()))
            try:
                await wait_for_backend_start(backend, first)
                app.state.services.settings.max_queue_wait_seconds = 0.01
                expired = await asyncio.wait_for(
                    client.post("/v1/chat/completions", json=body()),
                    timeout=1,
                )

                assert expired.status_code == 504
                assert expired.json()["error"]["code"] == "queue_deadline_exceeded"
                assert app.state.services.admission.queued == 0
                assert len(backend.calls) == 1
            finally:
                backend.release.set()
                await asyncio.gather(first, return_exceptions=True)
            assert app.state.services.admission.active == 0


async def test_http_client_cancellation_removes_queued_request() -> None:
    backend = GatedBackend()
    app = create_app(
        settings=settings(queue_size=2),
        backend_factory=lambda client, app_settings: backend,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            first = asyncio.create_task(client.post("/v1/chat/completions", json=body()))
            await wait_for_backend_start(backend, first)
            cancelled = asyncio.create_task(
                client.post("/v1/chat/completions", json=body())
            )
            await wait_for_queue(app, 1)

            cancelled.cancel()
            result = await asyncio.gather(cancelled, return_exceptions=True)

            assert isinstance(result[0], asyncio.CancelledError)
            assert app.state.services.admission.queued == 0
            assert app.state.services.admission.active == 1
            assert len(backend.calls) == 1

            backend.release.set()
            assert (await first).status_code == 200
            assert app.state.services.admission.active == 0
