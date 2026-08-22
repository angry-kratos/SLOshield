from __future__ import annotations

import json
import platform
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


def version_metadata() -> dict[str, str]:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    return {
        "commit": result.stdout.strip() if result.returncode == 0 else "unknown",
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
    }


@dataclass(frozen=True, slots=True)
class TenantReport:
    attempts: int
    status_counts: dict[int, int]
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float


@dataclass(frozen=True, slots=True)
class WorkloadReport:
    run_id: str
    commit: str
    platform: str
    python_version: str
    parameters: dict[str, object]
    attempts: int
    worker_count: int
    duration_seconds: float
    throughput_per_second: float
    status_counts: dict[int, int]
    error_counts: dict[str, int]
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    maximum_latency_ms: float
    tenants: dict[str, TenantReport]

    def as_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True)

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.as_json() + "\n", encoding="utf-8")


def percentile(values: list[float], percentile_value: int) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, (len(ordered) * percentile_value + 99) // 100 - 1)
    return ordered[index]
