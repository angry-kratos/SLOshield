import pytest

from sloshield.errors import (
    ProviderRPMExceeded,
    ProviderTPMExceeded,
    TenantRPMExceeded,
    TenantTPMExceeded,
    UnknownTenant,
)
from sloshield.quotas.manager import QuotaManager
from sloshield.quotas.policies import QuotaPolicy


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def manager(
    clock: Clock,
    *,
    provider: QuotaPolicy = QuotaPolicy(requests_per_minute=100, tokens_per_minute=1_000),
    tenant: QuotaPolicy = QuotaPolicy(requests_per_minute=10, tokens_per_minute=100),
) -> QuotaManager:
    return QuotaManager(
        provider_policy=provider,
        tenant_policies={"tenant-a": tenant, "tenant-b": tenant},
        clock=clock,
    )


@pytest.mark.parametrize(
    ("provider", "tenant", "tenant_id", "tokens", "error_type"),
    [
        (QuotaPolicy(100, 1_000), QuotaPolicy(1, 100), "tenant-a", 1, TenantRPMExceeded),
        (QuotaPolicy(100, 1_000), QuotaPolicy(10, 5), "tenant-a", 5, TenantTPMExceeded),
        (QuotaPolicy(1, 1_000), QuotaPolicy(10, 100), "tenant-b", 1, ProviderRPMExceeded),
        (QuotaPolicy(100, 5), QuotaPolicy(10, 100), "tenant-b", 5, ProviderTPMExceeded),
    ],
)
async def test_each_quota_layer_is_enforced(
    provider: QuotaPolicy,
    tenant: QuotaPolicy,
    tenant_id: str,
    tokens: int,
    error_type: type[Exception],
) -> None:
    clock = Clock()
    quotas = manager(clock, provider=provider, tenant=tenant)
    await quotas.consume("tenant-a", tokens)

    with pytest.raises(error_type) as caught:
        await quotas.consume(tenant_id, tokens)

    assert getattr(caught.value, "retry_after_seconds") >= 1


async def test_failed_hierarchical_admission_consumes_no_bucket() -> None:
    clock = Clock()
    quotas = manager(
        clock,
        provider=QuotaPolicy(100, 1_000),
        tenant=QuotaPolicy(1, 100),
    )
    await quotas.consume("tenant-a", 10)
    before = await quotas.snapshot("tenant-a")

    with pytest.raises(TenantRPMExceeded):
        await quotas.consume("tenant-a", 20)

    assert await quotas.snapshot("tenant-a") == before


async def test_provider_limit_is_shared_across_tenants() -> None:
    clock = Clock()
    quotas = manager(clock, provider=QuotaPolicy(1, 1_000))
    await quotas.consume("tenant-a", 1)

    with pytest.raises(ProviderRPMExceeded):
        await quotas.consume("tenant-b", 1)


async def test_decision_refills_deterministically() -> None:
    clock = Clock()
    quotas = manager(clock, tenant=QuotaPolicy(1, 60))
    await quotas.consume("tenant-a", 60)

    clock.now = 60.0
    await quotas.consume("tenant-a", 60)


async def test_unknown_tenant_is_rejected_without_provider_consumption() -> None:
    clock = Clock()
    quotas = manager(clock)
    before = await quotas.provider_snapshot()

    with pytest.raises(UnknownTenant):
        await quotas.consume("missing", 1)

    assert await quotas.provider_snapshot() == before


async def test_concurrent_attempts_cannot_exceed_shared_provider_rpm() -> None:
    clock = Clock()
    quotas = manager(clock, provider=QuotaPolicy(7, 10_000))

    async def attempt(index: int) -> bool:
        try:
            await quotas.consume(
                "tenant-a" if index % 2 == 0 else "tenant-b",
                1,
            )
            return True
        except ProviderRPMExceeded:
            return False

    results = await __import__("asyncio").gather(
        *(attempt(index) for index in range(100))
    )

    assert sum(results) == 7
