from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WorkloadConfig:
    url: str = "http://127.0.0.1:8080/v1/chat/completions"
    requests: int = 100
    concurrency: int = 20
    tenants: tuple[str, ...] = ("default",)
    stream: bool = False
    prompt_characters: int = 64
    maximum_output_tokens: int = 64
    timeout_seconds: float = 120.0

    def __post_init__(self) -> None:
        if self.requests <= 0:
            raise ValueError("requests must be positive")
        if self.concurrency <= 0 or self.concurrency > self.requests:
            raise ValueError("concurrency must be between one and requests")
        if not self.tenants or any(not tenant for tenant in self.tenants):
            raise ValueError("at least one non-empty tenant is required")
        if self.prompt_characters <= 0 or self.maximum_output_tokens <= 0:
            raise ValueError("token-bound workload values must be positive")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

    def tenant_for(self, index: int) -> str:
        return self.tenants[index % len(self.tenants)]

    def request_body(self) -> dict[str, object]:
        return {
            "model": "fake-model",
            "messages": [
                {"role": "user", "content": "x" * self.prompt_characters}
            ],
            "max_tokens": self.maximum_output_tokens,
            "stream": self.stream,
        }
