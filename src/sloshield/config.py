from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ModelPricing(BaseModel):
    """User-configured integer rates; values are not provider facts."""

    model_config = ConfigDict(extra="forbid")

    input_microusd_per_million_tokens: int = Field(default=0, ge=0)
    output_microusd_per_million_tokens: int = Field(default=0, ge=0)


class ProviderConfig(BaseModel):
    """Connection and pricing policy for one configured upstream provider."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="fake", min_length=1)
    kind: Literal["fake", "local", "openai", "openai_compatible"] = "fake"
    base_url: HttpUrl = HttpUrl("http://127.0.0.1:9001")
    api_key: SecretStr | None = None
    timeout_seconds: float = Field(default=90.0, gt=0)
    requests_per_minute: int = Field(default=600, gt=0)
    tokens_per_minute: int = Field(default=1_000_000, gt=0)
    model_pricing: dict[str, ModelPricing] = Field(
        default_factory=lambda: {"fake-model": ModelPricing()}
    )

    @model_validator(mode="after")
    def validate_profile_and_pricing(self) -> Self:
        if self.kind == "openai" and (
            self.api_key is None or not self.api_key.get_secret_value()
        ):
            raise ValueError("hosted OpenAI profile requires an API key")
        if not self.model_pricing or any(
            not model_name.strip() for model_name in self.model_pricing
        ):
            raise ValueError("at least one named model price is required")
        if self.kind == "openai" and any(
            price.input_microusd_per_million_tokens == 0
            or price.output_microusd_per_million_tokens == 0
            for price in self.model_pricing.values()
        ):
            raise ValueError("hosted OpenAI model prices must be positive")
        return self


class TenantPolicy(BaseModel):
    """Static limits applied to a tenant by the alpha policy layer."""

    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int = Field(default=60, gt=0)
    tokens_per_minute: int = Field(default=100_000, gt=0)
    budget_microusd: int = Field(default=10_000_000, ge=0)
    max_tokens_per_request: int = Field(default=8_192, gt=0)


class Settings(BaseSettings):
    """Validated process configuration loaded once by the future app lifespan."""

    model_config = SettingsConfigDict(
        env_prefix="SLOSHIELD_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_default=True,
    )

    environment: Literal["dev", "test", "prod"] = "dev"
    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=8080, ge=1, le=65_535)
    max_concurrency: int = Field(default=4, gt=0)
    max_queue_size: int = Field(default=64, gt=0)
    max_queue_wait_seconds: float = Field(default=10.0, gt=0)
    shutdown_grace_seconds: float = Field(default=10.0, gt=0)
    max_request_body_bytes: int = Field(default=1_048_576, gt=0)
    database_path: Path = Path("./sloshield.db")
    admin_token: SecretStr = SecretStr("dev-admin-token")
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    tenant_policies: dict[str, TenantPolicy] = Field(
        default_factory=lambda: {"default": TenantPolicy()}
    )

    @model_validator(mode="after")
    def require_non_default_production_admin_token(self) -> Self:
        if (
            self.environment == "prod"
            and self.admin_token.get_secret_value() == "dev-admin-token"
        ):
            raise ValueError("replace the default admin token in production")
        if any(not tenant_id.strip() for tenant_id in self.tenant_policies):
            raise ValueError("tenant policy identifiers must not be blank")
        if not self.tenant_policies:
            raise ValueError("at least one tenant policy is required")
        return self
