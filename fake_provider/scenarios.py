from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FakeScenario(BaseModel):
    """Validated local-only fault controls embedded in a test request body."""

    model_config = ConfigDict(extra="ignore")

    delay_ms: int = Field(default=0, ge=0, le=60_000, alias="_test_delay_ms")
    chunk_interval_ms: int = Field(
        default=0,
        ge=0,
        le=60_000,
        alias="_test_chunk_interval_ms",
    )
    chunks: int = Field(default=4, ge=1, le=100, alias="_test_chunks")
    fail_status: int | None = Field(
        default=None,
        ge=400,
        le=599,
        alias="_test_fail_status",
    )
    fail_after_chunks: int | None = Field(
        default=None,
        ge=1,
        le=100,
        alias="_test_fail_after_chunks",
    )
    malformed_sse: bool = Field(default=False, alias="_test_malformed_sse")
    connection_reset: bool = Field(
        default=False,
        alias="_test_connection_reset",
    )

    @model_validator(mode="after")
    def failure_point_must_fit_stream(self) -> Self:
        if (
            self.fail_after_chunks is not None
            and self.fail_after_chunks > self.chunks
        ):
            raise ValueError("fail_after_chunks cannot exceed chunks")
        return self

    @property
    def delay_seconds(self) -> float:
        return self.delay_ms / 1_000

    @property
    def chunk_interval_seconds(self) -> float:
        return self.chunk_interval_ms / 1_000

