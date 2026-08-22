from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from fake_provider.scenarios import FakeScenario
from loadgen.runner import run_workload
from loadgen.reports import version_metadata
from loadgen.scenarios import WorkloadConfig
from sloshield.config import ModelPricing, ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


async def run_http_budget_experiment(database_path: Path) -> dict[str, object]:
    provider_state = FakeProviderState(
        scenario=FakeScenario.model_validate(
            {"_test_delay_ms": 20, "_test_chunks": 2}
        )
    )
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )
    gateway = create_app(
        Settings(
            environment="test",
            database_path=database_path,
            max_concurrency=3,
            max_queue_size=100,
            provider=ProviderConfig(
                base_url="http://fake-provider",
                requests_per_minute=1_000,
                tokens_per_minute=1_000_000,
                model_pricing={
                    "fake-model": ModelPricing(
                        input_microusd_per_million_tokens=0,
                        output_microusd_per_million_tokens=375_000_000,
                    )
                },
            ),
            tenant_policies={
                "default": TenantPolicy(
                    requests_per_minute=1_000,
                    tokens_per_minute=1_000_000,
                    budget_microusd=10_000,
                    max_tokens_per_request=8,
                )
            },
        ),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )
    maximum_overshoot = 0
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            workload = asyncio.create_task(
                run_workload(
                    WorkloadConfig(
                        url="http://gateway/v1/chat/completions",
                        requests=100,
                        concurrency=100,
                        prompt_characters=1,
                        maximum_output_tokens=8,
                    ),
                    client=client,
                    run_id="http-budget",
                )
            )
            while not workload.done():
                limit, spent, reserved = await gateway.state.services.ledger.totals(
                    "default"
                )
                maximum_overshoot = max(
                    maximum_overshoot,
                    spent + reserved - limit,
                )
                await asyncio.sleep(0)
            load_report = await workload
            duplicate = await client.post(
                "/v1/chat/completions",
                headers={"idempotency-key": "http-budget-0"},
                json=WorkloadConfig(
                    requests=1,
                    concurrency=1,
                    prompt_characters=1,
                    maximum_output_tokens=8,
                ).request_body(),
            )

        limit, spent, reserved = await gateway.state.services.ledger.totals(
            "default"
        )
        ending_active = gateway.state.services.admission.active
        ending_queued = gateway.state.services.admission.queued

    return {
        "experiment": "budget_overspend_http",
        **version_metadata(),
        "hypothesis": "atomic HTTP reservations produce zero internal overshoot",
        "attempts": load_report.attempts,
        "reservation_microusd": 3_000,
        "status_counts": dict(Counter(load_report.status_counts)),
        "duplicate_status": duplicate.status_code,
        "totals": {
            "limit_microusd": limit,
            "settled_microusd": spent,
            "reserved_microusd": reserved,
        },
        "maximum_internal_overshoot_microusd": max(0, maximum_overshoot),
        "ending_active": ending_active,
        "ending_queued": ending_queued,
        "limitation": (
            "This proves gateway-internal accounting, not reconciliation with "
            "an external provider invoice."
        ),
    }


async def main() -> None:
    with TemporaryDirectory(prefix="sloshield-http-budget-") as temporary:
        report = await run_http_budget_experiment(Path(temporary) / "ledger.db")
    rendered = json.dumps(report, indent=2) + "\n"
    Path(__file__).with_name("http_results.json").write_text(
        rendered,
        encoding="utf-8",
    )
    print(rendered, end="")


if __name__ == "__main__":
    asyncio.run(main())
