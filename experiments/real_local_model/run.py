from __future__ import annotations

import argparse
import asyncio
import json
import logging
import platform
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import httpx
from prometheus_client import generate_latest

from loadgen.reports import percentile, version_metadata
from sloshield.config import ModelPricing, ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


def _command_output(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"
    output = (result.stdout or result.stderr).strip()
    return output if result.returncode == 0 and output else "unavailable"


def _metric_value(rendered: str, sample: str) -> float:
    for line in rendered.splitlines():
        if line.startswith(f"{sample} "):
            return float(line.rsplit(" ", 1)[1])
    raise RuntimeError(f"missing Prometheus sample {sample}")


async def _require_model(base_url: str, model: str) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"{base_url.rstrip('/')}/v1/models")
        response.raise_for_status()
    names = {
        item.get("id")
        for item in response.json().get("data", [])
        if isinstance(item, dict)
    }
    if model not in names:
        raise RuntimeError(f"model {model!r} is not available at {base_url}")


async def run_experiment(
    database_path: Path,
    *,
    base_url: str,
    model: str,
    requests: int = 12,
    max_concurrency: int = 2,
    queue_capacity: int = 3,
    maximum_output_tokens: int = 48,
) -> dict[str, object]:
    if requests <= max_concurrency + queue_capacity:
        raise ValueError("requests must exceed total active plus queued capacity")
    await _require_model(base_url, model)

    app = create_app(
        Settings(
            environment="test",
            database_path=database_path,
            max_concurrency=max_concurrency,
            max_queue_size=queue_capacity,
            max_queue_wait_seconds=60,
            provider=ProviderConfig(
                kind="local",
                name="ollama",
                base_url=base_url,
                timeout_seconds=120,
                requests_per_minute=1_000,
                tokens_per_minute=1_000_000,
                model_pricing={model: ModelPricing()},
            ),
            tenant_policies={
                "default": TenantPolicy(
                    requests_per_minute=1_000,
                    tokens_per_minute=1_000_000,
                    max_tokens_per_request=maximum_output_tokens,
                )
            },
        )
    )
    lifecycle_logger = logging.getLogger("sloshield.lifecycle")
    previous_level = lifecycle_logger.level
    lifecycle_logger.setLevel(logging.CRITICAL)
    peak_active = 0
    peak_queued = 0
    monitoring = True

    try:
        async with app.router.lifespan_context(app):
            services = app.state.services

            async def monitor() -> None:
                nonlocal peak_active, peak_queued
                while monitoring:
                    peak_active = max(peak_active, services.admission.active)
                    peak_queued = max(peak_queued, services.admission.queued)
                    await asyncio.sleep(0.002)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://gateway",
                timeout=180,
            ) as client:
                gate = asyncio.Event()

                async def one(index: int) -> tuple[int, float, int]:
                    await gate.wait()
                    started = perf_counter()
                    response = await client.post(
                        "/v1/chat/completions",
                        headers={"idempotency-key": f"real-local-{index}"},
                        json={
                            "model": model,
                            "messages": [
                                {
                                    "role": "user",
                                    "content": (
                                        "Explain a bounded request queue in "
                                        "about forty words."
                                    ),
                                }
                            ],
                            "max_tokens": maximum_output_tokens,
                            "stream": False,
                        },
                    )
                    usage = response.json().get("usage", {}) if response.status_code == 200 else {}
                    return (
                        response.status_code,
                        (perf_counter() - started) * 1_000,
                        int(usage.get("total_tokens", 0)),
                    )

                monitor_task = asyncio.create_task(
                    monitor(), name="real-model-state-monitor"
                )
                tasks = [asyncio.create_task(one(index)) for index in range(requests)]
                gate.set()
                outcomes = await asyncio.gather(*tasks)
                monitoring = False
                await monitor_task

                overload_metrics = generate_latest(services.metrics.registry).decode()
                overload_ending = {
                    "active": services.admission.active,
                    "queued": services.admission.queued,
                }

                stream_started = perf_counter()
                async with client.stream(
                    "POST",
                    "/v1/chat/completions",
                    headers={"idempotency-key": "real-local-stream"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "user", "content": "Count from one to five."}
                        ],
                        "max_tokens": 32,
                        "stream": True,
                    },
                ) as response:
                    stream_body = await response.aread()
                    stream_status = response.status_code
                stream_duration_ms = (perf_counter() - stream_started) * 1_000
                final_metrics = generate_latest(services.metrics.registry).decode()
                final_state = {
                    "active": services.admission.active,
                    "queued": services.admission.queued,
                }
    finally:
        lifecycle_logger.setLevel(previous_level)

    statuses = Counter(status for status, _, _ in outcomes)
    latencies = [latency for _, latency, _ in outcomes]
    admitted = statuses[200]
    queued_counter = int(
        _metric_value(overload_metrics, "sloshield_requests_queued_total")
    )
    if peak_active > max_concurrency or peak_queued > queue_capacity:
        raise RuntimeError("configured admission bounds were exceeded")
    if overload_ending != {"active": 0, "queued": 0} or final_state != overload_ending:
        raise RuntimeError("real model experiment leaked admission state")
    if queued_counter != admitted:
        raise RuntimeError("queued metric disagrees with successful enqueue count")
    if statuses[503] == 0:
        raise RuntimeError("workload did not exercise the queue-full path")

    return {
        "experiment": "real_local_model_capacity",
        **version_metadata(),
        "runtime": {
            "ollama_version": _command_output(["ollama", "--version"]),
            "ollama_processes": _command_output(["ollama", "ps"]),
            "gpu": _command_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader",
                ]
            ),
            "host_python": sys.version.split()[0],
            "host_platform": platform.platform(),
        },
        "parameters": {
            "base_url": base_url,
            "model": model,
            "requests": requests,
            "max_concurrency": max_concurrency,
            "queue_capacity": queue_capacity,
            "maximum_output_tokens": maximum_output_tokens,
        },
        "overload": {
            "status_counts": dict(sorted(statuses.items())),
            "peak_active": peak_active,
            "peak_queued": peak_queued,
            "ending": overload_ending,
            "p50_latency_ms": round(percentile(latencies, 50), 3),
            "p95_latency_ms": round(percentile(latencies, 95), 3),
            "maximum_latency_ms": round(max(latencies), 3),
            "provider_reported_total_tokens": sum(
                total_tokens for _, _, total_tokens in outcomes
            ),
        },
        "prometheus_after_overload": {
            "requests_received": int(
                _metric_value(overload_metrics, "sloshield_requests_received_total")
            ),
            "requests_admitted": int(
                _metric_value(overload_metrics, "sloshield_requests_admitted_total")
            ),
            "requests_queued": queued_counter,
            "queue_full_rejections": int(
                _metric_value(
                    overload_metrics,
                    'sloshield_requests_rejected_total{reason="queue_full"}',
                )
            ),
            "active_requests": int(
                _metric_value(overload_metrics, "sloshield_active_requests")
            ),
            "queue_depth": int(
                _metric_value(overload_metrics, "sloshield_queue_depth")
            ),
            "upstream_observations": int(
                _metric_value(
                    overload_metrics,
                    "sloshield_upstream_duration_seconds_count",
                )
            ),
            "queue_wait_observations": int(
                _metric_value(
                    overload_metrics,
                    "sloshield_queue_wait_seconds_count",
                )
            ),
            "queue_wait_seconds_total": _metric_value(
                overload_metrics,
                "sloshield_queue_wait_seconds_sum",
            ),
            "upstream_duration_seconds_total": _metric_value(
                overload_metrics,
                "sloshield_upstream_duration_seconds_sum",
            ),
            "input_tokens": int(
                _metric_value(overload_metrics, "sloshield_input_tokens_total")
            ),
            "output_tokens": int(
                _metric_value(overload_metrics, "sloshield_output_tokens_total")
            ),
        },
        "stream": {
            "status": stream_status,
            "bytes": len(stream_body),
            "duration_ms": round(stream_duration_ms, 3),
            "contains_done_event": b"data: [DONE]" in stream_body,
            "final_active": final_state["active"],
            "final_queued": final_state["queued"],
            "ttft_observations": int(
                _metric_value(
                    final_metrics,
                    "sloshield_time_to_first_token_seconds_count",
                )
            ),
        },
        "interpretation": (
            "The existing gateway lifecycle bounded a real local model workload "
            "and exposed truthful owner-state metrics. This single-host run is "
            "not a general GPU-performance or fairness benchmark."
        ),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="Real local model capacity experiment")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="gemma3:1b")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sloshield-real-model-") as temporary:
        report = await run_experiment(
            Path(temporary) / "ledger.db",
            base_url=args.base_url,
            model=args.model,
        )
    rendered = json.dumps(report, indent=2) + "\n"
    Path(__file__).with_name("results.json").write_text(rendered, encoding="utf-8")
    print(rendered, end="")


if __name__ == "__main__":
    asyncio.run(main())
