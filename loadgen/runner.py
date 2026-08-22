from __future__ import annotations

import asyncio
import platform
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from time import perf_counter
from uuid import uuid4

import httpx

from loadgen.reports import TenantReport, WorkloadReport, percentile
from loadgen.scenarios import WorkloadConfig


async def run_workload(
    config: WorkloadConfig,
    *,
    client: httpx.AsyncClient | None = None,
    run_id: str | None = None,
    commit: str = "unknown",
) -> WorkloadReport:
    """Run logical requests with exactly ``concurrency`` long-lived workers."""

    owned_client = client is None
    active_client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(config.timeout_seconds)
    )
    resolved_run_id = run_id or uuid4().hex
    queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue(
        maxsize=config.concurrency * 2
    )
    statuses: Counter[int] = Counter()
    errors: Counter[str] = Counter()
    latencies: list[float] = []
    tenant_statuses: dict[str, Counter[int]] = defaultdict(Counter)
    tenant_latencies: dict[str, list[float]] = defaultdict(list)

    async def one(index: int, tenant: str) -> None:
        started = perf_counter()
        status = 0
        try:
            async with active_client.stream(
                "POST",
                config.url,
                headers={
                    "x-tenant-id": tenant,
                    "idempotency-key": f"{resolved_run_id}-{index}",
                },
                json=config.request_body(),
            ) as response:
                status = response.status_code
                async for _ in response.aiter_bytes():
                    pass
        except httpx.HTTPError as error:
            errors[type(error).__name__] += 1
        finally:
            latency = (perf_counter() - started) * 1_000
            statuses[status] += 1
            latencies.append(latency)
            tenant_statuses[tenant][status] += 1
            tenant_latencies[tenant].append(latency)

    async def worker() -> None:
        while True:
            job = await queue.get()
            try:
                if job is None:
                    return
                await one(*job)
            finally:
                queue.task_done()

    workers = [
        asyncio.create_task(worker(), name=f"loadgen-worker-{index}")
        for index in range(config.concurrency)
    ]
    started = perf_counter()
    try:
        for index in range(config.requests):
            await queue.put((index, config.tenant_for(index)))
        await queue.join()
        for _ in workers:
            await queue.put(None)
        await asyncio.gather(*workers)
    finally:
        for task in workers:
            if not task.done():
                task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        if owned_client:
            await active_client.aclose()

    duration = perf_counter() - started
    tenant_reports = {
        tenant: TenantReport(
            attempts=len(tenant_latencies[tenant]),
            status_counts=dict(sorted(tenant_statuses[tenant].items())),
            p50_latency_ms=round(percentile(tenant_latencies[tenant], 50), 3),
            p95_latency_ms=round(percentile(tenant_latencies[tenant], 95), 3),
            p99_latency_ms=round(percentile(tenant_latencies[tenant], 99), 3),
        )
        for tenant in sorted(tenant_latencies)
    }
    return WorkloadReport(
        run_id=resolved_run_id,
        commit=commit,
        platform=platform.platform(),
        python_version=sys.version.split()[0],
        parameters=asdict(config),
        attempts=len(latencies),
        worker_count=len(workers),
        duration_seconds=round(duration, 6),
        throughput_per_second=round(config.requests / duration, 3),
        status_counts=dict(sorted(statuses.items())),
        error_counts=dict(sorted(errors.items())),
        p50_latency_ms=round(percentile(latencies, 50), 3),
        p95_latency_ms=round(percentile(latencies, 95), 3),
        p99_latency_ms=round(percentile(latencies, 99), 3),
        maximum_latency_ms=round(max(latencies, default=0.0), 3),
        tenants=tenant_reports,
    )
