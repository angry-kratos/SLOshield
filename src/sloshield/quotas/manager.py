from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from time import monotonic

from sloshield.errors import (
    ProviderRPMExceeded,
    ProviderTPMExceeded,
    TenantRPMExceeded,
    TenantTPMExceeded,
    UnknownTenant,
)
from sloshield.quotas.policies import QuotaPolicy
from sloshield.quotas.token_bucket import TokenBucket


@dataclass(frozen=True, slots=True)
class QuotaSnapshot:
    requests: float
    tokens: float


@dataclass(slots=True)
class _Buckets:
    requests: TokenBucket
    tokens: TokenBucket


class QuotaManager:
    """Atomically evaluates and commits provider and tenant quotas."""

    def __init__(
        self,
        provider_policy: QuotaPolicy,
        tenant_policies: Mapping[str, QuotaPolicy],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not tenant_policies:
            raise ValueError("at least one tenant policy is required")
        self._clock = clock
        now = clock()
        self._provider = self._make_buckets(provider_policy, now)
        self._tenants = {
            tenant_id: self._make_buckets(policy, now)
            for tenant_id, policy in tenant_policies.items()
        }
        self._lock = asyncio.Lock()

    async def consume(self, tenant_id: str, estimated_tokens: int) -> None:
        if estimated_tokens <= 0:
            raise ValueError("estimated_tokens must be positive")
        async with self._lock:
            tenant = self._tenants.get(tenant_id)
            if tenant is None:
                raise UnknownTenant()
            now = self._clock()
            buckets = (
                self._provider.requests,
                self._provider.tokens,
                tenant.requests,
                tenant.tokens,
            )
            for bucket in buckets:
                bucket.available(now)

            if not tenant.requests.can_commit(1):
                raise TenantRPMExceeded(tenant.requests.retry_after(1, now))
            if not tenant.tokens.can_commit(estimated_tokens):
                raise TenantTPMExceeded(
                    tenant.tokens.retry_after(estimated_tokens, now)
                )
            if not self._provider.requests.can_commit(1):
                raise ProviderRPMExceeded(
                    self._provider.requests.retry_after(1, now)
                )
            if not self._provider.tokens.can_commit(estimated_tokens):
                raise ProviderTPMExceeded(
                    self._provider.tokens.retry_after(estimated_tokens, now)
                )

            self._provider.requests.commit(1)
            self._provider.tokens.commit(estimated_tokens)
            tenant.requests.commit(1)
            tenant.tokens.commit(estimated_tokens)

    async def snapshot(self, tenant_id: str) -> QuotaSnapshot:
        async with self._lock:
            tenant = self._tenants.get(tenant_id)
            if tenant is None:
                raise UnknownTenant()
            return self._snapshot(tenant, self._clock())

    async def provider_snapshot(self) -> QuotaSnapshot:
        async with self._lock:
            return self._snapshot(self._provider, self._clock())

    @staticmethod
    def _make_buckets(policy: QuotaPolicy, now: float) -> _Buckets:
        return _Buckets(
            requests=TokenBucket(
                policy.requests_per_minute,
                policy.requests_per_minute / 60,
                now,
            ),
            tokens=TokenBucket(
                policy.tokens_per_minute,
                policy.tokens_per_minute / 60,
                now,
            ),
        )

    @staticmethod
    def _snapshot(buckets: _Buckets, now: float) -> QuotaSnapshot:
        return QuotaSnapshot(
            requests=buckets.requests.available(now),
            tokens=buckets.tokens.available(now),
        )
