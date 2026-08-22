from pathlib import Path

import pytest

from sloshield.ledger.models import (
    BudgetConfigurationConflict,
    LedgerStateError,
    ReservationStatus,
)
from sloshield.ledger.service import BudgetLedger


async def test_release_refunds_only_undispatched_reservation(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "release.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("waiting", "tenant", "fingerprint", 3_000)

        first = await ledger.release("waiting")
        second = await ledger.release("waiting")

        assert first.status is ReservationStatus.RELEASED
        assert second.status is ReservationStatus.RELEASED
        assert await ledger.totals("tenant") == (10_000, 0, 0)
    finally:
        await ledger.close()


async def test_dispatched_reservation_cannot_be_released(tmp_path: Path) -> None:
    ledger = BudgetLedger(tmp_path / "dispatch.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("sent", "tenant", "fingerprint", 3_000)
        await ledger.mark_dispatched("sent")

        with pytest.raises(LedgerStateError, match="cannot release"):
            await ledger.release("sent")

        assert await ledger.totals("tenant") == (10_000, 0, 3_000)
    finally:
        await ledger.close()


async def test_settlement_is_idempotent_and_refunds_unused_reservation(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "settle.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("sent", "tenant", "fingerprint", 3_000)
        await ledger.mark_dispatched("sent")

        first = await ledger.settle("sent", 1_500)
        second = await ledger.settle("sent", 1_500)

        assert first.status is ReservationStatus.SETTLED
        assert second.status is ReservationStatus.SETTLED
        assert first.actual_microusd == 1_500
        assert await ledger.totals("tenant") == (10_000, 1_500, 0)
        with pytest.raises(LedgerStateError, match="different actual"):
            await ledger.settle("sent", 1_501)
    finally:
        await ledger.close()


async def test_actual_cost_above_reservation_is_recorded_as_overrun(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "overrun.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("sent", "tenant", "fingerprint", 9_000)
        await ledger.mark_dispatched("sent")

        result = await ledger.settle("sent", 11_000)

        assert result.status is ReservationStatus.OVERRUN
        assert result.actual_microusd == 11_000
        assert result.reserved_microusd == 9_000
        assert await ledger.totals("tenant") == (10_000, 11_000, 0)
    finally:
        await ledger.close()


async def test_recovery_expires_reserved_and_conservatively_settles_dispatched(
    tmp_path: Path,
) -> None:
    path = tmp_path / "recovery.db"
    ledger = BudgetLedger(path)
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("waiting", "tenant", "waiting-fingerprint", 2_000)
        await ledger.reserve("sent", "tenant", "sent-fingerprint", 3_000)
        await ledger.mark_dispatched("sent")
    finally:
        await ledger.close()

    reopened = BudgetLedger(path)
    await reopened.start()
    try:
        assert await reopened.totals("tenant") == (10_000, 0, 5_000)

        result = await reopened.recover()

        assert result.expired == 1
        assert result.conservatively_settled == 1
        assert await reopened.totals("tenant") == (10_000, 3_000, 0)
        assert (await reopened.get("waiting")).status is ReservationStatus.EXPIRED
        assert (await reopened.get("sent")).status is ReservationStatus.SETTLED
        assert await reopened.recover() == type(result)(0, 0)
    finally:
        await reopened.close()


async def test_existing_budget_cannot_silently_change_limit(tmp_path: Path) -> None:
    ledger = BudgetLedger(tmp_path / "configuration.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)

        with pytest.raises(BudgetConfigurationConflict):
            await ledger.ensure_budget("tenant", 9_000)

        assert await ledger.totals("tenant") == (10_000, 0, 0)
    finally:
        await ledger.close()
