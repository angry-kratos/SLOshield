import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import UpstreamResponse
from sloshield.lifecycle import GatewayLifecycle
from sloshield.models import NormalizedRequest
from sloshield.quotas.manager import QuotaManager
from sloshield.quotas.policies import QuotaPolicy


def request(request_id: str, *, stream: bool) -> NormalizedRequest:
    loop_time = asyncio.get_running_loop().time()
    return NormalizedRequest(
        request_id=request_id,
        tenant_id="tenant-a",
        idempotency_key=request_id,
        backend_name="fake",
        model_name="fake-model",
        received_at=datetime.now(UTC),
        queue_deadline=loop_time + 10,
        provider_deadline=loop_time + 20,
        estimated_input_tokens=1,
        maximum_output_tokens=1,
        estimated_cost_microusd=0,
        stream=stream,
        body={"model": "fake-model", "stream": stream},
    )


class ControlledBackend:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.open_streams = 0

    async def send(self, incoming: NormalizedRequest) -> UpstreamResponse:
        self.calls.append(incoming.request_id)
        if not incoming.stream:
            return UpstreamResponse.buffered(status_code=200, headers={}, body=b"{}")
        self.open_streams += 1

        async def chunks() -> AsyncIterator[bytes]:
            yield b"data: [DONE]\n\n"

        async def close() -> None:
            self.open_streams -= 1

        return UpstreamResponse.streaming_response(
            status_code=200,
            headers={},
            chunks=chunks(),
            close_callback=close,
        )


async def build_lifecycle() -> tuple[GatewayLifecycle, AdmissionController, ControlledBackend]:
    admission = AdmissionController(max_concurrency=1, max_queue_size=2)
    await admission.start()
    backend = ControlledBackend()
    quotas = QuotaManager(
        provider_policy=QuotaPolicy(100, 1_000),
        tenant_policies={"tenant-a": QuotaPolicy(100, 1_000)},
    )
    return GatewayLifecycle(admission, quotas, backend), admission, backend


async def test_stream_owns_capacity_until_the_response_is_closed() -> None:
    lifecycle, admission, backend = await build_lifecycle()
    first = await lifecycle.send(request("first", stream=True))
    second_task = asyncio.create_task(lifecycle.send(request("second", stream=False)))
    try:
        async with asyncio.timeout(1):
            while admission.queued != 1:
                await asyncio.sleep(0)

        assert admission.active == 1
        assert backend.calls == ["first"]

        await first.close()
        second = await second_task

        assert second.body == b"{}"
        assert backend.calls == ["first", "second"]
        assert admission.active == 0
        assert admission.queued == 0
        assert backend.open_streams == 0
    finally:
        if not first.closed:
            await first.close()
        if not second_task.done():
            second_task.cancel()
            await asyncio.gather(second_task, return_exceptions=True)
        await admission.close()


async def test_backend_failure_releases_capacity() -> None:
    lifecycle, admission, backend = await build_lifecycle()

    async def fail(incoming: NormalizedRequest) -> UpstreamResponse:
        raise RuntimeError("injected backend failure")

    backend.send = fail  # type: ignore[method-assign]
    try:
        try:
            await lifecycle.send(request("failure", stream=False))
        except RuntimeError as error:
            assert str(error) == "injected backend failure"
        else:
            raise AssertionError("backend failure was swallowed")
        assert admission.active == 0
        assert admission.queued == 0
    finally:
        await admission.close()
