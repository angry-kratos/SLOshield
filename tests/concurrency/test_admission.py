import asyncio

import pytest

from sloshield.admission.controller import AdmissionController
from sloshield.errors import AdmissionClosed, QueueDeadlineExceeded, QueueFull


async def wait_until_queued(controller: AdmissionController, expected: int) -> None:
    async with asyncio.timeout(1):
        while controller.queued != expected:
            await asyncio.sleep(0)


async def test_queue_full_rejects_without_exceeding_bound() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    first = await controller.acquire("tenant", "first", timeout_seconds=1)
    second_task = asyncio.create_task(
        controller.acquire("tenant", "second", timeout_seconds=1)
    )
    await wait_until_queued(controller, 1)

    with pytest.raises(QueueFull):
        await controller.acquire("tenant", "third", timeout_seconds=1)

    assert controller.queued == 1
    assert controller.active == 1
    await first.release()
    second = await second_task
    await second.release()
    await controller.close()
    assert controller.queued == 0
    assert controller.active == 0


async def test_fifo_order_and_active_bound_hold_for_many_requests() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=100)
    await controller.start()
    admitted: list[int] = []
    maximum_seen = 0

    async def worker(index: int) -> None:
        nonlocal maximum_seen
        async with await controller.acquire(
            "tenant",
            f"request-{index}",
            timeout_seconds=2,
        ):
            admitted.append(index)
            maximum_seen = max(maximum_seen, controller.active)
            await asyncio.sleep(0)

    await asyncio.gather(*(worker(index) for index in range(100)))

    assert admitted == list(range(100))
    assert maximum_seen <= 1
    assert controller.active == 0
    assert controller.queued == 0
    await controller.close()


async def test_active_count_never_exceeds_configured_concurrency() -> None:
    controller = AdmissionController(max_concurrency=3, max_queue_size=100)
    await controller.start()
    maximum_seen = 0

    async def worker(index: int) -> None:
        nonlocal maximum_seen
        async with await controller.acquire(
            "tenant", f"bounded-{index}", timeout_seconds=2
        ):
            maximum_seen = max(maximum_seen, controller.active)
            await asyncio.sleep(0)

    await asyncio.gather(*(worker(index) for index in range(100)))

    assert maximum_seen == 3
    assert controller.active == 0
    assert controller.queued == 0
    await controller.close()


async def test_cancelled_queued_request_is_removed_and_following_work_progresses() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=2)
    await controller.start()
    first = await controller.acquire("tenant", "first", timeout_seconds=1)
    cancelled_task = asyncio.create_task(
        controller.acquire("tenant", "cancelled", timeout_seconds=1)
    )
    await wait_until_queued(controller, 1)

    cancelled_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_task

    assert controller.queued == 0
    following_task = asyncio.create_task(
        controller.acquire("tenant", "following", timeout_seconds=1)
    )
    await first.release()
    following = await following_task
    await following.release()
    await controller.close()
    assert controller.active == 0


async def test_expired_item_is_removed_without_capacity_leak() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    first = await controller.acquire("tenant", "first", timeout_seconds=1)

    with pytest.raises(QueueDeadlineExceeded):
        await controller.acquire("tenant", "expired", timeout_seconds=0)

    assert controller.queued == 0
    assert controller.active == 1
    await first.release()
    await controller.close()
    assert controller.active == 0


async def test_double_lease_release_is_idempotent() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    lease = await controller.acquire("tenant", "request", timeout_seconds=1)

    await asyncio.gather(lease.release(), lease.release())

    assert controller.active == 0
    next_lease = await controller.acquire("tenant", "next", timeout_seconds=1)
    assert controller.active == 1
    await next_lease.release()
    await controller.close()


async def test_cancellation_cannot_interrupt_lease_release() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    lease = await controller.acquire("tenant", "request", timeout_seconds=1)
    original_release = lease._release_callback
    callback_started = asyncio.Event()
    allow_callback = asyncio.Event()

    async def paused_release() -> None:
        callback_started.set()
        await allow_callback.wait()
        await original_release()

    lease._release_callback = paused_release
    release_task = asyncio.create_task(lease.release())
    await callback_started.wait()
    release_task.cancel()
    await asyncio.sleep(0)
    allow_callback.set()

    with pytest.raises(asyncio.CancelledError):
        await release_task
    assert lease.released is True
    assert controller.active == 0
    await controller.close()


async def test_shutdown_wakes_queued_callers_and_stops_dispatcher() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    active = await controller.acquire("tenant", "active", timeout_seconds=1)
    queued = asyncio.create_task(
        controller.acquire("tenant", "queued", timeout_seconds=10)
    )
    await wait_until_queued(controller, 1)

    await controller.close()

    with pytest.raises(AdmissionClosed):
        await queued
    assert controller.queued == 0
    assert controller.dispatcher_running is False
    with pytest.raises(AdmissionClosed):
        await controller.acquire("tenant", "new", timeout_seconds=1)
    await active.release()
    assert controller.active == 0


async def test_shutdown_drain_waits_for_active_lease() -> None:
    controller = AdmissionController(max_concurrency=1, max_queue_size=1)
    await controller.start()
    active = await controller.acquire("tenant", "active", timeout_seconds=1)
    await controller.close()

    drain = asyncio.create_task(controller.wait_for_idle(timeout_seconds=1))
    await asyncio.sleep(0)
    assert drain.done() is False

    await active.release()
    assert await drain is True


async def test_cancellation_racing_with_grant_leaks_no_capacity() -> None:
    for iteration in range(100):
        controller = AdmissionController(max_concurrency=1, max_queue_size=1)
        await controller.start()
        active = await controller.acquire("tenant", "active", timeout_seconds=1)
        racing = asyncio.create_task(
            controller.acquire("tenant", "racing", timeout_seconds=1)
        )
        await wait_until_queued(controller, 1)

        racing.cancel()
        await active.release()
        with pytest.raises(asyncio.CancelledError):
            await racing

        async with asyncio.timeout(1):
            while controller.active or controller.queued:
                await asyncio.sleep(0)
        await controller.close()
        assert controller.active == 0, iteration
