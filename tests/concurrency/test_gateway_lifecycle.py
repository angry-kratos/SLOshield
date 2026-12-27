import asyncio
import sqlite3
import threading
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import UpstreamResponse
from sloshield.lifecycle import GatewayLifecycle
from sloshield.errors import DuplicateRequest, QueueFull
from sloshield.ledger.models import ReservationStatus
from sloshield.ledger.service import BudgetLedger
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
        estimated_cost_microusd=1_000,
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
            return UpstreamResponse.buffered(
                status_code=200,
                headers={},
                body=(
                    b'{"usage":{"prompt_tokens":2,'
                    b'"completion_tokens":3,"total_tokens":5}}'
                ),
            )
        self.open_streams += 1

        async def chunks() -> AsyncIterator[bytes]:
            yield b'data: {"choices":[],"usage":{"prompt_tokens":2,'
            yield b'"completion_tokens":3,"total_tokens":5}}\n\ndata: [DONE]\n\n'

        async def close() -> None:
            self.open_streams -= 1

        return UpstreamResponse.streaming_response(
            status_code=200,
            headers={},
            chunks=chunks(),
            close_callback=close,
        )


async def build_lifecycle(
    database_path: Path,
    *,
    max_queue_size: int = 2,
) -> tuple[
    GatewayLifecycle,
    AdmissionController,
    ControlledBackend,
    BudgetLedger,
]:
    admission = AdmissionController(
        max_concurrency=1,
        max_queue_size=max_queue_size,
    )
    await admission.start()
    backend = ControlledBackend()
    quotas = QuotaManager(
        provider_policy=QuotaPolicy(100, 1_000),
        tenant_policies={"tenant-a": QuotaPolicy(100, 1_000)},
    )
    ledger = BudgetLedger(database_path)
    await ledger.start()
    await ledger.ensure_budget("tenant-a", 10_000)
    lifecycle = GatewayLifecycle(
        admission,
        quotas,
        backend,
        ledger,
        actual_cost=lambda model_name, usage: usage.total_tokens * 100,
    )
    return lifecycle, admission, backend, ledger


async def test_stream_owns_capacity_until_the_response_is_closed(
    tmp_path: Path,
) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "stream-owner.db"
    )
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

        assert second.body is not None
        assert backend.calls == ["first", "second"]
        assert admission.active == 0
        assert admission.queued == 0
        assert backend.open_streams == 0
        assert await ledger.totals("tenant-a") == (10_000, 1_500, 0)
    finally:
        if not first.closed:
            await first.close()
        if not second_task.done():
            second_task.cancel()
            await asyncio.gather(second_task, return_exceptions=True)
        await admission.close()
        await ledger.close()


async def test_backend_failure_releases_capacity(tmp_path: Path) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "backend-failure.db"
    )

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
        assert await ledger.totals("tenant-a") == (10_000, 1_000, 0)
    finally:
        await admission.close()
        await ledger.close()


async def test_queued_cancellation_releases_monetary_reservation(
    tmp_path: Path,
) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "queued-cancellation.db"
    )
    first = await lifecycle.send(request("first", stream=True))
    cancelled = asyncio.create_task(
        lifecycle.send(request("cancelled", stream=False))
    )
    try:
        async with asyncio.timeout(1):
            while admission.queued != 1:
                await asyncio.sleep(0)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled

        assert (await ledger.get("cancelled")).status is ReservationStatus.RELEASED
        assert await ledger.totals("tenant-a") == (10_000, 0, 1_000)
        assert backend.calls == ["first"]
    finally:
        await first.close()
        await admission.close()
        await ledger.close()


async def test_normal_usage_settles_actual_cost(tmp_path: Path) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "normal-usage.db"
    )
    try:
        response = await lifecycle.send(request("normal", stream=False))

        assert response.body is not None
        reservation = await ledger.get("normal")
        assert reservation.status is ReservationStatus.SETTLED
        assert reservation.actual_microusd == 500
        assert await ledger.totals("tenant-a") == (10_000, 500, 0)
    finally:
        await admission.close()
        await ledger.close()


async def test_stream_usage_settles_after_iteration_and_close(
    tmp_path: Path,
) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "stream-usage.db"
    )
    response = await lifecycle.send(request("stream", stream=True))
    try:
        assert response.chunks is not None
        content = b"".join([chunk async for chunk in response.chunks])
        await response.close()

        assert content.endswith(b"data: [DONE]\n\n")
        reservation = await ledger.get("stream")
        assert reservation.status is ReservationStatus.SETTLED
        assert reservation.actual_microusd == 500
        assert await ledger.totals("tenant-a") == (10_000, 500, 0)
    finally:
        if not response.closed:
            await response.close()
        await admission.close()
        await ledger.close()


async def test_duplicate_operation_never_dispatches_twice(tmp_path: Path) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "duplicate-lifecycle.db"
    )
    incoming = request("same-operation", stream=False)
    try:
        await lifecycle.send(incoming)

        with pytest.raises(DuplicateRequest):
            await lifecycle.send(incoming)

        assert backend.calls == ["same-operation"]
        assert await ledger.totals("tenant-a") == (10_000, 500, 0)
    finally:
        await admission.close()
        await ledger.close()


async def test_queue_full_releases_undispatched_budget(tmp_path: Path) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "queue-full.db",
        max_queue_size=1,
    )
    first = await lifecycle.send(request("first", stream=True))
    waiting = asyncio.create_task(lifecycle.send(request("waiting", stream=False)))
    try:
        async with asyncio.timeout(1):
            while admission.queued != 1:
                await asyncio.sleep(0)

        with pytest.raises(QueueFull):
            await lifecycle.send(request("rejected", stream=False))

        assert (await ledger.get("rejected")).status is ReservationStatus.RELEASED
        assert backend.calls == ["first"]
    finally:
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await first.close()
        await admission.close()
        assert await ledger.totals("tenant-a") == (10_000, 1_000, 0)
        await ledger.close()


async def test_cancelled_duplicate_does_not_release_the_original_reservation(
    tmp_path: Path,
) -> None:
    lifecycle, admission, backend, ledger = await build_lifecycle(
        tmp_path / "cancelled-duplicate.db"
    )
    blocker_started = threading.Event()
    unblock = threading.Event()

    def block_owner(connection: sqlite3.Connection) -> None:
        blocker_started.set()
        assert unblock.wait(2)

    active = await lifecycle.send(request("active", stream=True))
    original = asyncio.create_task(lifecycle.send(request("same", stream=False)))
    try:
        async with asyncio.timeout(1):
            while admission.queued != 1:
                await asyncio.sleep(0)

        # Hold the ledger thread so the duplicate is cancelled mid-reserve.
        blocker = asyncio.create_task(ledger._worker.execute(block_owner))
        assert await asyncio.to_thread(blocker_started.wait, 1)
        duplicate = asyncio.create_task(lifecycle.send(request("same", stream=False)))
        await asyncio.sleep(0.01)
        duplicate.cancel()
        unblock.set()
        await blocker
        with pytest.raises(asyncio.CancelledError):
            await duplicate

        assert (await ledger.get("same")).status is ReservationStatus.RESERVED
        await active.close()
        assert (await original).status_code == 200
        assert backend.calls == ["active", "same"]
    finally:
        unblock.set()
        await active.close()
        original.cancel()
        await asyncio.gather(original, return_exceptions=True)
        await admission.close()
        await ledger.close()
