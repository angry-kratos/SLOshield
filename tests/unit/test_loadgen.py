from __future__ import annotations

import asyncio

import httpx

from loadgen.scenarios import WorkloadConfig
from loadgen.runner import run_workload


async def test_load_generator_uses_fixed_worker_bound() -> None:
    active = 0
    maximum_active = 0
    release = asyncio.Event()

    async def provider(request: httpx.Request) -> httpx.Response:
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        try:
            if maximum_active == 3:
                release.set()
            await release.wait()
            return httpx.Response(200, json={"ok": True})
        finally:
            active -= 1

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(provider)
    ) as client:
        report = await run_workload(
            WorkloadConfig(requests=2_000, concurrency=3),
            client=client,
            run_id="bounded-workers",
        )

    assert report.attempts == 2_000
    assert report.status_counts == {200: 2_000}
    assert maximum_active == 3
    assert report.worker_count == 3


async def test_load_generator_counts_transport_failures_and_tenant_results() -> None:
    calls = 0

    async def provider(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls % 2:
            raise httpx.ConnectError("injected", request=request)
        return httpx.Response(429)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(provider)
    ) as client:
        report = await run_workload(
            WorkloadConfig(
                requests=6,
                concurrency=2,
                tenants=("noisy", "normal"),
            ),
            client=client,
            run_id="failure-counting",
        )

    assert report.status_counts == {0: 3, 429: 3}
    assert report.error_counts == {"ConnectError": 3}
    assert sum(result.attempts for result in report.tenants.values()) == 6
    assert set(report.tenants) == {"noisy", "normal"}


def test_invalid_workload_is_rejected_before_tasks_are_created() -> None:
    for values in (
        {"requests": 0},
        {"concurrency": 0},
        {"concurrency": 11, "requests": 10},
        {"tenants": ()},
    ):
        try:
            WorkloadConfig(**values)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted invalid workload: {values}")

