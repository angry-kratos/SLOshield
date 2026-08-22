from __future__ import annotations

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from fake_provider.app import create_app as create_provider_app
from loadgen.runner import run_workload
from loadgen.reports import version_metadata
from loadgen.scenarios import WorkloadConfig
from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


async def run_tenant_experiment(database_path: Path) -> dict[str, object]:
    provider_transport = httpx.ASGITransport(app=create_provider_app())
    gateway = create_app(
        Settings(
            environment="test",
            database_path=database_path,
            max_concurrency=4,
            max_queue_size=16,
            provider=ProviderConfig(
                base_url="http://fake-provider",
                requests_per_minute=100,
                tokens_per_minute=1_000_000,
            ),
            tenant_policies={
                "noisy": TenantPolicy(
                    requests_per_minute=5,
                    tokens_per_minute=1_000_000,
                ),
                "normal": TenantPolicy(
                    requests_per_minute=20,
                    tokens_per_minute=1_000_000,
                ),
            },
        ),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            report = await run_workload(
                WorkloadConfig(
                    url="http://gateway/v1/chat/completions",
                    requests=40,
                    concurrency=10,
                    tenants=("noisy", "normal"),
                    maximum_output_tokens=8,
                ),
                client=client,
                run_id="tenant-isolation",
            )

        if gateway.state.services.admission.active != 0:
            raise RuntimeError("tenant experiment leaked active capacity")
        if gateway.state.services.admission.queued != 0:
            raise RuntimeError("tenant experiment leaked queued work")

    return {
        "experiment": "tenant_isolation",
        **version_metadata(),
        "hypothesis": "the noisy tenant is capped without consuming normal quota",
        "parameters": report.parameters,
        "noisy": {
            "status_counts": report.tenants["noisy"].status_counts,
            "p95_latency_ms": report.tenants["noisy"].p95_latency_ms,
        },
        "normal": {
            "status_counts": report.tenants["normal"].status_counts,
            "p95_latency_ms": report.tenants["normal"].p95_latency_ms,
        },
        "claim": "quota_isolation_not_scheduling_fairness",
        "limitation": (
            "FIFO service order can still let already-queued noisy work delay "
            "another tenant; starvation freedom is not claimed."
        ),
    }


async def main() -> None:
    with TemporaryDirectory(prefix="sloshield-tenant-") as temporary:
        report = await run_tenant_experiment(Path(temporary) / "ledger.db")
    rendered = json.dumps(report, indent=2) + "\n"
    Path(__file__).with_name("results.json").write_text(
        rendered,
        encoding="utf-8",
    )
    print(rendered, end="")


if __name__ == "__main__":
    asyncio.run(main())
