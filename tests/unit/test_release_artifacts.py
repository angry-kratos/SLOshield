import re
from pathlib import Path


ROOT = Path(__file__).parents[2]


def test_docker_image_is_non_root_and_explicitly_single_worker() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert dockerfile.startswith("FROM python:3.12-slim")
    assert "USER appuser" in dockerfile
    assert '"--workers", "1"' in dockerfile
    assert "COPY .env" not in dockerfile


def test_compose_uses_fake_provider_and_persistent_ledger_volume() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "fake-provider:" in compose
    assert "gateway:" in compose
    assert "sloshield-data:/data" in compose
    assert "SLOSHIELD_DATABASE_PATH: /data/sloshield.db" in compose
    assert "http://127.0.0.1:8080/readyz" in compose
    assert "--workers" in compose and '"1"' in compose
    assert "kubernetes" not in compose.lower()


def test_ci_runs_deterministic_tests_compile_and_image_build() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "python-version: \"3.12\"" in workflow
    assert "pytest -q" in workflow
    assert "compileall -q src fake_provider loadgen experiments" in workflow
    assert "docker build" in workflow
    assert "SLOSHIELD_RUN_LIVE_OPENAI" not in workflow
    assert "OPENAI_API_KEY" not in workflow


def test_readme_is_runnable_evidence_backed_and_honest() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    for required in (
        "docker compose up --build",
        "http://127.0.0.1:8080/readyz",
        "experiments/uncontrolled_vs_bounded/results.json",
        "experiments/tenant_isolation/results.json",
        "experiments/budget_overspend/http_results.json",
        "single-process",
        "one Uvicorn worker",
        "demo-level identity",
        "docs/threat-model.md",
        "docs/runbook.md",
        "docs/benchmark-methodology.md",
        "docs/roadmap.md",
    ):
        assert required in readme

    assert "production-ready" not in readme.lower()
    assert "prevents provider overspend" not in readme.lower()


def test_post_alpha_scope_is_classified_explicitly() -> None:
    roadmap = (ROOT / "docs/roadmap.md").read_text(encoding="utf-8")

    statement = "Post-alpha extension. Not required for `v0.1.0-alpha`."
    assert roadmap.count(statement) >= 3
    assert "Kubernetes" in roadmap
    assert "dashboard" in roadmap
    assert "OpenTelemetry" in roadmap


def test_demo_waits_for_compose_readiness_before_sending_work() -> None:
    demo = (ROOT / "scripts/demo.py").read_text(encoding="utf-8")

    assert "wait_until_ready" in demo
    assert "time.monotonic() + timeout_seconds" in demo
    assert "RemoteDisconnected" in demo


def test_every_test_named_in_the_docs_exists() -> None:
    defined = {
        name
        for path in (ROOT / "tests").rglob("test_*.py")
        for name in re.findall(r"def (test_\w+)", path.read_text(encoding="utf-8"))
    }
    files = {path.stem for path in (ROOT / "tests").rglob("test_*.py")}
    named = {
        name
        for path in (ROOT / "docs").glob("*.md")
        for name in re.findall(r"\btest_\w+", path.read_text(encoding="utf-8"))
    }

    assert named - defined - files == set()
