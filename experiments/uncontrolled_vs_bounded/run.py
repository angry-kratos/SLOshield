from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from experiments.day2_overload.run import run_transport
from loadgen.reports import version_metadata

async def run_comparison(requests: int = 100) -> dict[str, object]:
    uncontrolled = await run_transport("uncontrolled", requests=requests)
    bounded = await run_transport("bounded", requests=requests)
    return {
        "experiment": "uncontrolled_vs_bounded",
        "hypothesis": (
            "a 4-active/16-queued gateway converts simulated provider "
            "saturation into bounded early rejection"
        ),
        **version_metadata(),
        "parameters": {
            "requests": requests,
            "provider_latency_seconds": 0.02,
            "provider_failure_threshold": 8,
            "bounded_max_concurrency": 4,
            "bounded_max_queue_size": 16,
            "queue_deadline_seconds": 0.25,
        },
        "uncontrolled": asdict(uncontrolled),
        "bounded": asdict(bounded),
        "interpretation": (
            "This deterministic saturation model demonstrates bounded concurrency "
            "and explicit rejection; it is not a real-model throughput benchmark."
        ),
    }


async def main() -> None:
    report = await run_comparison()
    rendered = json.dumps(report, indent=2) + "\n"
    Path(__file__).with_name("results.json").write_text(
        rendered,
        encoding="utf-8",
    )
    print(rendered, end="")


if __name__ == "__main__":
    asyncio.run(main())
