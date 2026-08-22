from __future__ import annotations

import asyncio
import json
import tracemalloc
from dataclasses import asdict, dataclass
from time import perf_counter

from sloshield.admission.controller import AdmissionController
from sloshield.errors import QueueDeadlineExceeded, QueueFull, SLOShieldError
from sloshield.quotas.manager import QuotaManager
from sloshield.quotas.policies import QuotaPolicy


@dataclass(slots=True)
class TransportResult:
    mode: str
    requests: int
    succeeded: int
    provider_failed: int
    admission_rejected: int
    maximum_provider_active: int
    maximum_queue_depth: int
    peak_traced_memory_bytes: int
    ending_active: int
    ending_queued: int
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    p95_queue_wait_ms: float
    throughput_per_second: float


@dataclass(slots=True)
class TenantResult:
    tenant: str
    admitted: int
    rejected: int


class SimulatedProvider:
    """Deterministic saturation model, not a model-performance benchmark."""

    def __init__(self, latency_seconds: float, failure_threshold: int) -> None:
        self._latency_seconds = latency_seconds
        self._failure_threshold = failure_threshold
        self.active = 0
        self.maximum_active = 0

    async def call(self) -> None:
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        overloaded = self.active > self._failure_threshold
        try:
            await asyncio.sleep(self._latency_seconds)
            if overloaded:
                raise RuntimeError("simulated provider saturation")
        finally:
            self.active -= 1


def percentile(values: list[float], percentile_value: int) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, (len(ordered) * percentile_value + 99) // 100 - 1)
    return ordered[index]


async def run_transport(mode: str, requests: int = 100) -> TransportResult:
    provider = SimulatedProvider(latency_seconds=0.02, failure_threshold=8)
    maximum_queue_depth = 0

    def observe_admission(queued: int, active: int) -> None:
        nonlocal maximum_queue_depth
        maximum_queue_depth = max(maximum_queue_depth, queued)

    admission = (
        AdmissionController(
            max_concurrency=4,
            max_queue_size=16,
            observer=observe_admission,
        )
        if mode == "bounded"
        else None
    )
    if admission is not None:
        await admission.start()

    latencies: list[float] = []
    queue_waits: list[float] = []
    succeeded = 0
    provider_failed = 0
    rejected = 0
    started_at = perf_counter()

    async def one(index: int) -> None:
        nonlocal succeeded, provider_failed, rejected
        request_started = perf_counter()
        try:
            if admission is None:
                await provider.call()
            else:
                queue_started = perf_counter()
                lease = await admission.acquire(
                    "experiment",
                    f"request-{index}",
                    timeout_seconds=0.25,
                )
                queue_waits.append((perf_counter() - queue_started) * 1_000)
                async with lease:
                    await provider.call()
            succeeded += 1
        except (QueueFull, QueueDeadlineExceeded):
            rejected += 1
        except RuntimeError:
            provider_failed += 1
        finally:
            latencies.append((perf_counter() - request_started) * 1_000)

    tracemalloc.start()
    try:
        tasks: list[asyncio.Task[None]] = []
        for index in range(requests):
            tasks.append(asyncio.create_task(one(index)))
            await asyncio.sleep(0.001)
        await asyncio.gather(*tasks)
        _, peak_memory = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    duration = perf_counter() - started_at

    ending_active = admission.active if admission is not None else provider.active
    ending_queued = admission.queued if admission is not None else 0
    if admission is not None:
        await admission.close()
    if ending_active != 0 or ending_queued != 0 or provider.active != 0:
        raise RuntimeError("experiment ended with leaked capacity")

    return TransportResult(
        mode=mode,
        requests=requests,
        succeeded=succeeded,
        provider_failed=provider_failed,
        admission_rejected=rejected,
        maximum_provider_active=provider.maximum_active,
        maximum_queue_depth=maximum_queue_depth,
        peak_traced_memory_bytes=peak_memory,
        ending_active=ending_active,
        ending_queued=ending_queued,
        p50_latency_ms=round(percentile(latencies, 50), 2),
        p95_latency_ms=round(percentile(latencies, 95), 2),
        p99_latency_ms=round(percentile(latencies, 99), 2),
        p95_queue_wait_ms=round(percentile(queue_waits, 95), 2),
        throughput_per_second=round(succeeded / duration, 2),
    )


async def run_tenant_isolation() -> list[TenantResult]:
    quotas = QuotaManager(
        provider_policy=QuotaPolicy(100, 100_000),
        tenant_policies={
            "noisy": QuotaPolicy(5, 100_000),
            "normal": QuotaPolicy(20, 100_000),
        },
    )

    async def tenant_run(tenant: str, attempts: int) -> TenantResult:
        admitted = 0
        rejected = 0
        for _ in range(attempts):
            try:
                await quotas.consume(tenant, 1)
                admitted += 1
            except SLOShieldError:
                rejected += 1
        return TenantResult(tenant, admitted, rejected)

    return await asyncio.gather(
        tenant_run("noisy", 20),
        tenant_run("normal", 20),
    )


async def main() -> None:
    output = {
        "transport": [
            asdict(await run_transport("uncontrolled")),
            asdict(await run_transport("bounded")),
        ],
        "tenant_isolation": [
            asdict(result) for result in await run_tenant_isolation()
        ],
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
