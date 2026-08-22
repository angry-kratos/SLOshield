from __future__ import annotations

from pathlib import Path

from experiments.budget_overspend.http_run import run_http_budget_experiment
from experiments.tenant_isolation.run import run_tenant_experiment
from experiments.uncontrolled_vs_bounded.run import run_comparison


async def test_uncontrolled_vs_bounded_report_proves_declared_bounds() -> None:
    report = await run_comparison(requests=30)
    uncontrolled = report["uncontrolled"]
    bounded = report["bounded"]

    assert uncontrolled["maximum_provider_active"] > 8
    assert uncontrolled["provider_failed"] > 0
    assert bounded["maximum_provider_active"] <= 4
    assert bounded["maximum_queue_depth"] <= 16
    assert bounded["provider_failed"] == 0
    assert bounded["ending_active"] == bounded["ending_queued"] == 0


async def test_tenant_experiment_reports_quota_isolation_not_fairness(
    tmp_path: Path,
) -> None:
    report = await run_tenant_experiment(tmp_path / "tenant.db")

    assert report["noisy"]["status_counts"] == {200: 5, 429: 15}
    assert report["normal"]["status_counts"] == {200: 20}
    assert report["claim"] == "quota_isolation_not_scheduling_fairness"


async def test_http_budget_experiment_agrees_with_direct_ledger_proof(
    tmp_path: Path,
) -> None:
    report = await run_http_budget_experiment(tmp_path / "http-budget.db")

    assert report["attempts"] == 100
    assert report["status_counts"] == {200: 3, 402: 97}
    assert report["totals"]["reserved_microusd"] == 0
    assert report["totals"]["settled_microusd"] == 6_750
    assert report["maximum_internal_overshoot_microusd"] == 0
    assert report["ending_active"] == report["ending_queued"] == 0

