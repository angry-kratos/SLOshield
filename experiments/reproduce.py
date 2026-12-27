"""Rerun the three published experiments and compare them with the saved files.

Needs no GPU, no network and no API key, and does not overwrite saved results.

Usage: python -m experiments.reproduce
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.budget_overspend.http_run import run_http_budget_experiment
from experiments.tenant_isolation.run import run_tenant_experiment
from experiments.uncontrolled_vs_bounded.run import run_comparison

HERE = Path(__file__).parent

type Row = tuple[str, object, object, bool]


def _saved(relative_path: str) -> dict:
    return json.loads((HERE / relative_path).read_text(encoding="utf-8"))


def _statuses(counts: dict) -> dict[str, int]:
    return {str(status): count for status, count in counts.items()}


async def reproduce() -> list[Row]:
    """Return (measurement, saved value, value now, claim holds) rows."""

    rows: list[Row] = []

    def exact(label: str, saved: object, now: object) -> None:
        rows.append((label, saved, now, saved == now))

    with TemporaryDirectory(prefix="sloshield-reproduce-") as directory:
        budget = await run_http_budget_experiment(Path(directory) / "budget.db")
        tenants = await run_tenant_experiment(Path(directory) / "tenants.db")
    overload = await run_comparison()

    old = _saved("budget_overspend/http_results.json")
    exact(
        "budget: HTTP statuses",
        old["status_counts"],
        _statuses(budget["status_counts"]),
    )
    for key in ("maximum_internal_overshoot_microusd", "totals"):
        exact(f"budget: {key}", old[key], budget[key])

    old = _saved("tenant_isolation/results.json")
    for tenant in ("noisy", "normal"):
        exact(
            f"tenants: {tenant} statuses",
            old[tenant]["status_counts"],
            _statuses(tenants[tenant]["status_counts"]),
        )

    old = _saved("uncontrolled_vs_bounded/results.json")
    bounded, uncontrolled = overload["bounded"], overload["uncontrolled"]
    exact(
        "overload, bounded: provider failures",
        old["bounded"]["provider_failed"],
        bounded["provider_failed"],
    )
    for label, key, limit in (
        ("most active calls (limit 4)", "maximum_provider_active", 4),
        ("deepest queue (limit 16)", "maximum_queue_depth", 16),
    ):
        rows.append(
            (
                f"overload, bounded: {label}",
                old["bounded"][key],
                bounded[key],
                bounded[key] <= limit,
            )
        )
    rows.append(
        (
            "overload, uncontrolled: provider failures (varies)",
            old["uncontrolled"]["provider_failed"],
            uncontrolled["provider_failed"],
            uncontrolled["provider_failed"] > 0,
        )
    )
    return rows


def main() -> None:
    logging.getLogger("sloshield.lifecycle").setLevel(logging.CRITICAL)
    rows = asyncio.run(reproduce())
    for label, saved, now, holds in rows:
        print(f"{'ok  ' if holds else 'FAIL'} {label}\n       saved {saved}\n       now   {now}")
    if not all(holds for *_, holds in rows):
        sys.exit("at least one published claim did not hold")


if __name__ == "__main__":
    main()
