from pathlib import Path

import pytest
from pydantic import ValidationError

from sloshield.config import ProviderConfig, Settings, TenantPolicy


def test_zero_concurrency_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(max_concurrency=0)


def test_provider_api_key_is_redacted() -> None:
    provider = ProviderConfig(api_key="provider-secret-value")

    assert "provider-secret-value" not in repr(provider)
    assert str(provider.api_key) == "**********"


def test_nested_provider_and_database_values_load_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "configured.db"
    monkeypatch.setenv("SLOSHIELD_DATABASE_PATH", str(database_path))
    monkeypatch.setenv(
        "SLOSHIELD_PROVIDER__BASE_URL",
        "http://127.0.0.1:9101",
    )
    monkeypatch.setenv("SLOSHIELD_PROVIDER__TIMEOUT_SECONDS", "3.5")

    settings = Settings(_env_file=None)

    assert settings.database_path == database_path
    assert str(settings.provider.base_url) == "http://127.0.0.1:9101/"
    assert settings.provider.timeout_seconds == 3.5


def test_default_admin_token_is_rejected_in_production() -> None:
    with pytest.raises(ValidationError, match="replace the default admin token"):
        Settings(environment="prod")


def test_invalid_nested_provider_timeout_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SLOSHIELD_PROVIDER__TIMEOUT_SECONDS", "0")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_static_tenant_policy_mapping_is_validated() -> None:
    settings = Settings(
        tenant_policies={
            "tenant-a": TenantPolicy(
                requests_per_minute=12,
                tokens_per_minute=345,
            )
        }
    )

    assert settings.tenant_policies["tenant-a"].requests_per_minute == 12
    assert settings.tenant_policies["tenant-a"].tokens_per_minute == 345
