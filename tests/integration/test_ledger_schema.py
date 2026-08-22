from pathlib import Path

from sloshield.ledger.models import ReservationStatus
from sloshield.ledger.service import BudgetLedger


async def test_schema_and_budget_survive_reopen(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    ledger = BudgetLedger(path)
    await ledger.start()
    await ledger.ensure_budget("tenant-a", 10_000)
    assert await ledger.totals("tenant-a") == (10_000, 0, 0)
    await ledger.close()

    reopened = BudgetLedger(path)
    await reopened.start()
    assert await reopened.totals("tenant-a") == (10_000, 0, 0)
    await reopened.close()


def test_reservation_state_vocabulary_is_explicit() -> None:
    assert set(ReservationStatus) == {
        ReservationStatus.RESERVED,
        ReservationStatus.DISPATCHED,
        ReservationStatus.SETTLED,
        ReservationStatus.RELEASED,
        ReservationStatus.EXPIRED,
        ReservationStatus.OVERRUN,
    }
