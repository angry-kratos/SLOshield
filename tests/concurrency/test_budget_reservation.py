import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest

from sloshield.errors import BudgetExceeded, IdempotencyConflict
from sloshield.ledger.models import ReservationStatus
from sloshield.ledger.service import BudgetLedger


async def test_one_hundred_concurrent_reservations_cannot_overspend(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "flagship.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)

        async def attempt(index: int) -> str | None:
            try:
                result = await ledger.reserve(
                    f"key-{index}",
                    "tenant",
                    f"fingerprint-{index}",
                    3_000,
                )
                return result.idempotency_key if result.created else None
            except BudgetExceeded:
                return None

        accepted = await asyncio.gather(*(attempt(index) for index in range(100)))

        created = [key for key in accepted if key is not None]
        assert len(created) == 3
        assert await ledger.totals("tenant") == (10_000, 0, 9_000)

        await ledger.mark_dispatched(created[0])
        await ledger.settle(created[0], 1_500)
        await ledger.release(created[1])
        await ledger.mark_dispatched(created[2])
        overrun = await ledger.settle(created[2], 3_500)

        assert overrun.status is ReservationStatus.OVERRUN
        assert await ledger.totals("tenant") == (10_000, 5_000, 0)
    finally:
        await ledger.close()


async def test_same_key_and_fingerprint_reserve_once_under_concurrency(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "duplicate.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        reservations = await asyncio.gather(
            *(
                ledger.reserve("same-key", "tenant", "same-fingerprint", 3_000)
                for _ in range(100)
            )
        )

        assert sum(item.created for item in reservations) == 1
        assert {item.idempotency_key for item in reservations} == {"same-key"}
        assert await ledger.totals("tenant") == (10_000, 0, 3_000)
    finally:
        await ledger.close()


async def test_same_key_with_different_fingerprint_conflicts(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "conflict.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)
        await ledger.reserve("same-key", "tenant", "fingerprint-a", 1_000)

        with pytest.raises(IdempotencyConflict):
            await ledger.reserve("same-key", "tenant", "fingerprint-b", 1_000)

        assert await ledger.totals("tenant") == (10_000, 0, 1_000)
    finally:
        await ledger.close()


async def test_failed_reservation_leaves_budget_unchanged(tmp_path: Path) -> None:
    ledger = BudgetLedger(tmp_path / "rollback.db")
    await ledger.start()
    try:
        await ledger.ensure_budget("tenant", 10_000)

        with pytest.raises(BudgetExceeded):
            await ledger.reserve("too-large", "tenant", "fingerprint", 10_001)

        assert await ledger.totals("tenant") == (10_000, 0, 0)
    finally:
        await ledger.close()


async def test_cancellation_during_reservation_keeps_connection_serialized(
    tmp_path: Path,
) -> None:
    ledger = BudgetLedger(tmp_path / "cancelled-reserve.db")
    await ledger.start()
    blocker_started = threading.Event()
    unblock = threading.Event()

    def block_owner(connection: sqlite3.Connection) -> None:
        blocker_started.set()
        assert unblock.wait(1)

    try:
        await ledger.ensure_budget("tenant", 10_000)
        blocker = asyncio.create_task(ledger._worker.execute(block_owner))
        assert await asyncio.to_thread(blocker_started.wait, 1)
        reservation = asyncio.create_task(
            ledger.reserve("cancelled", "tenant", "fingerprint", 3_000)
        )
        await asyncio.sleep(0)
        reservation.cancel()
        assert reservation.done() is False

        unblock.set()
        await blocker
        with pytest.raises(asyncio.CancelledError):
            await reservation

        assert await ledger.totals("tenant") == (10_000, 0, 3_000)
        await ledger.release("cancelled")
        followup = await ledger.reserve(
            "followup", "tenant", "followup-fingerprint", 1_000
        )
        assert followup.created is True
        assert await ledger.totals("tenant") == (10_000, 0, 1_000)
    finally:
        unblock.set()
        await ledger.close()
