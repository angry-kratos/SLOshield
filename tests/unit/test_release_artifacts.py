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

