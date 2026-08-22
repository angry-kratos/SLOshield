from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderConfig(BaseModel):
    """Connection and pricing policy for one configured upstream provider."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="fake", min_length=1)
    kind: Literal["fake", "openai_compatible"] = "fake"
    base_url: HttpUrl = HttpUrl("http://127.0.0.1:9001")
    api_key: SecretStr | None = None
    timeout_seconds: float = Field(default=90.0, gt=0)
    input_microusd_per_million_tokens: int = Field(default=0, ge=0)
    output_microusd_per_million_tokens: int = Field(default=0, ge=0)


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
    max_request_body_bytes: int = Field(default=1_048_576, gt=0)
    database_path: Path = Path("./sloshield.db")
    admin_token: SecretStr = SecretStr("dev-admin-token")
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    default_tenant_policy: TenantPolicy = Field(default_factory=TenantPolicy)

    @model_validator(mode="after")
    def require_non_default_production_admin_token(self) -> Self:
        if (
            self.environment == "prod"
            and self.admin_token.get_secret_value() == "dev-admin-token"
        ):
            raise ValueError("replace the default admin token in production")
        return self
