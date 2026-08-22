from experiments.day2_overload.run import run_tenant_isolation, run_transport


async def test_bounded_experiment_preserves_safety_bounds() -> None:
    result = await run_transport("bounded", requests=30)

    assert result.succeeded + result.admission_rejected == 30
    assert result.provider_failed == 0
    assert result.maximum_provider_active <= 4
    assert result.ending_active == 0
    assert result.ending_queued == 0


async def test_uncontrolled_experiment_reproduces_provider_saturation() -> None:
    result = await run_transport("uncontrolled", requests=30)

    assert result.provider_failed > 0
    assert result.maximum_provider_active > 8
    assert result.ending_active == 0


async def test_static_quota_isolates_normal_tenant_from_noisy_tenant() -> None:
    results = {result.tenant: result for result in await run_tenant_isolation()}

    assert results["noisy"].admitted == 5
    assert results["noisy"].rejected == 15
    assert results["normal"].admitted == 20
    assert results["normal"].rejected == 0
