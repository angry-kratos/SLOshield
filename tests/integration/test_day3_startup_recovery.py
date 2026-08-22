from pathlib import Path

import httpx

from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.ledger.models import ReservationStatus
from sloshield.ledger.service import BudgetLedger
from sloshield.main import create_app


async def test_startup_recovers_incomplete_reservations_before_readiness(
    tmp_path: Path,
) -> None:
    path = tmp_path / "startup-recovery.db"
    original = BudgetLedger(path)
    await original.start()
    try:
        await original.ensure_budget("default", 1_000)
        await original.reserve("waiting", "default", "waiting-fingerprint", 100)
        await original.reserve("sent", "default", "sent-fingerprint", 200)
        await original.mark_dispatched("sent")
    finally:
        await original.close()

    settings = Settings(
        environment="test",
        database_path=path,
        provider=ProviderConfig(base_url="http://unused-provider"),
        tenant_policies={"default": TenantPolicy(budget_microusd=1_000)},
    )
    app = create_app(
        settings=settings,
        client_factory=lambda app_settings: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(500, request=request)
            )
        ),
    )

    async with app.router.lifespan_context(app):
        assert app.state.services.ready is True
        assert await app.state.services.ledger.totals("default") == (1_000, 200, 0)
        assert (
            await app.state.services.ledger.get("waiting")
        ).status is ReservationStatus.EXPIRED
        assert (
            await app.state.services.ledger.get("sent")
        ).status is ReservationStatus.SETTLED
