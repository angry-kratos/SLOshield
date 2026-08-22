from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QuotaPolicy:
    requests_per_minute: int
    tokens_per_minute: int

    def __post_init__(self) -> None:
        if self.requests_per_minute <= 0 or self.tokens_per_minute <= 0:
            raise ValueError("quota limits must be positive")

