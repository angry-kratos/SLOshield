from __future__ import annotations

import math


class TokenBucket:
    """A lock-free token bucket whose caller owns synchronization."""

    def __init__(
        self,
        capacity: int,
        refill_per_second: float,
        now: float,
    ) -> None:
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("token bucket limits must be positive")
        self._capacity = float(capacity)
        self._refill_per_second = refill_per_second
        self._tokens = float(capacity)
        self._updated_at = now

    def available(self, now: float) -> float:
        self._refill(now)
        return self._tokens

    def can_commit(self, amount: int) -> bool:
        if amount <= 0:
            raise ValueError("token amount must be positive")
        return self._tokens >= amount

    def commit(self, amount: int) -> None:
        if amount <= 0:
            raise ValueError("token amount must be positive")
        if self._tokens < amount:
            raise RuntimeError("token bucket commit exceeds available capacity")
        self._tokens -= amount

    def retry_after(self, amount: int, now: float) -> int:
        self._refill(now)
        if amount <= 0:
            raise ValueError("token amount must be positive")
        deficit = max(0.0, amount - self._tokens)
        return max(1, math.ceil(deficit / self._refill_per_second))

    def _refill(self, now: float) -> None:
        if now < self._updated_at:
            raise ValueError("monotonic clock moved backwards")
        elapsed = now - self._updated_at
        self._tokens = min(
            self._capacity,
            self._tokens + elapsed * self._refill_per_second,
        )
        self._updated_at = now

