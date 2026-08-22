from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sloshield.errors import BudgetExceeded, IdempotencyConflict
from sloshield.ledger.models import (
    BudgetConfigurationConflict,
    LedgerStateError,
    RecoveryResult,
    Reservation,
    ReservationStatus,
)
from sloshield.ledger.repository import SQLiteWorker
from sloshield.ledger.schema import SCHEMA


def _now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def _immediate_transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


def _reservation_from_row(
    row: sqlite3.Row,
    *,
    created: bool = False,
) -> Reservation:
    return Reservation(
        idempotency_key=str(row["idempotency_key"]),
        tenant_id=str(row["tenant_id"]),
        fingerprint=str(row["fingerprint"]),
        reserved_microusd=int(row["reserved_microusd"]),
        actual_microusd=(
            None if row["actual_microusd"] is None else int(row["actual_microusd"])
        ),
        status=ReservationStatus(str(row["status"])),
        created_at=datetime.fromisoformat(str(row["created_at"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
        created=created,
    )


class BudgetLedger:
    """Async facade whose SQLite state is owned by one worker thread."""

    def __init__(self, path: Path) -> None:
        self._worker = SQLiteWorker(path)
        self._started = False

    async def start(self) -> None:
        if self._started:
            raise RuntimeError("budget ledger has already been started")
        try:
            await self._worker.start()

            def initialize(connection: sqlite3.Connection) -> None:
                connection.executescript(SCHEMA)

            await self._worker.execute(initialize)
        except BaseException:
            await self._worker.close()
            raise
        self._started = True

    async def close(self) -> None:
        await self._worker.close()
        self._started = False

    async def ensure_budget(self, tenant_id: str, limit_microusd: int) -> None:
        if not tenant_id:
            raise ValueError("tenant_id must not be empty")
        if limit_microusd < 0:
            raise ValueError("budget limit must be non-negative")

        def ensure(connection: sqlite3.Connection) -> None:
            existing = connection.execute(
                "SELECT limit_microusd FROM budgets WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()
            if existing is not None:
                if int(existing[0]) != limit_microusd:
                    raise BudgetConfigurationConflict(
                        f"persisted budget for {tenant_id!r} differs from configuration"
                    )
                return
            now = _now()
            connection.execute(
                """
                INSERT INTO budgets(
                    tenant_id, limit_microusd, spent_microusd,
                    reserved_microusd, created_at, updated_at
                ) VALUES (?, ?, 0, 0, ?, ?)
                """,
                (tenant_id, limit_microusd, now, now),
            )

        await self._worker.execute(ensure)

    async def reserve(
        self,
        idempotency_key: str,
        tenant_id: str,
        fingerprint: str,
        amount_microusd: int,
    ) -> Reservation:
        if not idempotency_key or not tenant_id or not fingerprint:
            raise ValueError("reservation identity fields must not be empty")
        if amount_microusd < 0:
            raise ValueError("reservation amount must be non-negative")

        def reserve_transaction(connection: sqlite3.Connection) -> Reservation:
            with _immediate_transaction(connection):
                existing = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    if (
                        str(existing["tenant_id"]) != tenant_id
                        or str(existing["fingerprint"]) != fingerprint
                    ):
                        raise IdempotencyConflict()
                    return _reservation_from_row(existing)

                budget = connection.execute(
                    "SELECT * FROM budgets WHERE tenant_id=?",
                    (tenant_id,),
                ).fetchone()
                if budget is None:
                    raise KeyError(tenant_id)
                projected = (
                    int(budget["spent_microusd"])
                    + int(budget["reserved_microusd"])
                    + amount_microusd
                )
                if projected > int(budget["limit_microusd"]):
                    raise BudgetExceeded()

                now = _now()
                connection.execute(
                    """
                    INSERT INTO reservations(
                        idempotency_key, tenant_id, fingerprint,
                        reserved_microusd, actual_microusd, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, NULL, 'reserved', ?, ?)
                    """,
                    (
                        idempotency_key,
                        tenant_id,
                        fingerprint,
                        amount_microusd,
                        now,
                        now,
                    ),
                )
                connection.execute(
                    """
                    UPDATE budgets
                    SET reserved_microusd=reserved_microusd+?, updated_at=?
                    WHERE tenant_id=?
                    """,
                    (amount_microusd, now, tenant_id),
                )
                row = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise RuntimeError("reservation disappeared inside transaction")
                return _reservation_from_row(row, created=True)

        return await self._worker.execute(reserve_transaction)

    async def get(self, idempotency_key: str) -> Reservation:
        def read(connection: sqlite3.Connection) -> Reservation:
            row = connection.execute(
                "SELECT * FROM reservations WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                raise KeyError(idempotency_key)
            return _reservation_from_row(row)

        return await self._worker.execute(read)

    async def mark_dispatched(self, idempotency_key: str) -> Reservation:
        def dispatch(connection: sqlite3.Connection) -> Reservation:
            with _immediate_transaction(connection):
                row = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise KeyError(idempotency_key)
                status = ReservationStatus(str(row["status"]))
                if status is ReservationStatus.DISPATCHED:
                    return _reservation_from_row(row)
                if status is not ReservationStatus.RESERVED:
                    raise LedgerStateError(
                        f"cannot dispatch reservation in state {status.value}"
                    )
                connection.execute(
                    """
                    UPDATE reservations SET status='dispatched', updated_at=?
                    WHERE idempotency_key=?
                    """,
                    (_now(), idempotency_key),
                )
                return self._read_reservation(connection, idempotency_key)

        return await self._worker.execute(dispatch)

    async def release(self, idempotency_key: str) -> Reservation:
        def release_transaction(connection: sqlite3.Connection) -> Reservation:
            with _immediate_transaction(connection):
                row = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise KeyError(idempotency_key)
                status = ReservationStatus(str(row["status"]))
                if status is ReservationStatus.RELEASED:
                    return _reservation_from_row(row)
                if status is not ReservationStatus.RESERVED:
                    raise LedgerStateError(
                        f"cannot release reservation in state {status.value}"
                    )
                now = _now()
                connection.execute(
                    """
                    UPDATE budgets
                    SET reserved_microusd=reserved_microusd-?, updated_at=?
                    WHERE tenant_id=?
                    """,
                    (int(row["reserved_microusd"]), now, str(row["tenant_id"])),
                )
                connection.execute(
                    """
                    UPDATE reservations SET status='released', updated_at=?
                    WHERE idempotency_key=?
                    """,
                    (now, idempotency_key),
                )
                return self._read_reservation(connection, idempotency_key)

        return await self._worker.execute(release_transaction)

    async def release_matching_reserved(
        self,
        idempotency_key: str,
        tenant_id: str,
        fingerprint: str,
    ) -> Reservation | None:
        """Compensate cancellation after an uncertain reserve completion."""

        def release_if_owned(
            connection: sqlite3.Connection,
        ) -> Reservation | None:
            with _immediate_transaction(connection):
                row = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    return None
                if (
                    str(row["tenant_id"]) != tenant_id
                    or str(row["fingerprint"]) != fingerprint
                ):
                    return None
                status = ReservationStatus(str(row["status"]))
                if status is not ReservationStatus.RESERVED:
                    return _reservation_from_row(row)
                now = _now()
                connection.execute(
                    """
                    UPDATE budgets
                    SET reserved_microusd=reserved_microusd-?, updated_at=?
                    WHERE tenant_id=?
                    """,
                    (int(row["reserved_microusd"]), now, tenant_id),
                )
                connection.execute(
                    """
                    UPDATE reservations SET status='released', updated_at=?
                    WHERE idempotency_key=?
                    """,
                    (now, idempotency_key),
                )
                return self._read_reservation(connection, idempotency_key)

        return await self._worker.execute(release_if_owned)

    async def settle(
        self,
        idempotency_key: str,
        actual_microusd: int,
    ) -> Reservation:
        if actual_microusd < 0:
            raise ValueError("actual cost must be non-negative")

        def settle_transaction(connection: sqlite3.Connection) -> Reservation:
            with _immediate_transaction(connection):
                row = connection.execute(
                    "SELECT * FROM reservations WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise KeyError(idempotency_key)
                status = ReservationStatus(str(row["status"]))
                if status in {
                    ReservationStatus.SETTLED,
                    ReservationStatus.OVERRUN,
                }:
                    if int(row["actual_microusd"]) != actual_microusd:
                        raise LedgerStateError(
                            "reservation was already settled with a different actual cost"
                        )
                    return _reservation_from_row(row)
                if status is not ReservationStatus.DISPATCHED:
                    raise LedgerStateError(
                        f"cannot settle reservation in state {status.value}"
                    )

                reserved = int(row["reserved_microusd"])
                target = (
                    ReservationStatus.OVERRUN
                    if actual_microusd > reserved
                    else ReservationStatus.SETTLED
                )
                now = _now()
                connection.execute(
                    """
                    UPDATE budgets
                    SET reserved_microusd=reserved_microusd-?,
                        spent_microusd=spent_microusd+?,
                        updated_at=?
                    WHERE tenant_id=?
                    """,
                    (reserved, actual_microusd, now, str(row["tenant_id"])),
                )
                connection.execute(
                    """
                    UPDATE reservations
                    SET actual_microusd=?, status=?, updated_at=?
                    WHERE idempotency_key=?
                    """,
                    (actual_microusd, target.value, now, idempotency_key),
                )
                return self._read_reservation(connection, idempotency_key)

        return await self._worker.execute(settle_transaction)

    async def settle_conservatively(self, idempotency_key: str) -> Reservation:
        reservation = await self.get(idempotency_key)
        return await self.settle(
            idempotency_key,
            reservation.reserved_microusd,
        )

    async def recover(self) -> RecoveryResult:
        def recover_transaction(connection: sqlite3.Connection) -> RecoveryResult:
            with _immediate_transaction(connection):
                rows = connection.execute(
                    """
                    SELECT * FROM reservations
                    WHERE status IN ('reserved', 'dispatched')
                    """
                ).fetchall()
                expired = 0
                conservatively_settled = 0
                now = _now()
                for row in rows:
                    amount = int(row["reserved_microusd"])
                    tenant_id = str(row["tenant_id"])
                    key = str(row["idempotency_key"])
                    status = ReservationStatus(str(row["status"]))
                    if status is ReservationStatus.RESERVED:
                        connection.execute(
                            """
                            UPDATE budgets
                            SET reserved_microusd=reserved_microusd-?, updated_at=?
                            WHERE tenant_id=?
                            """,
                            (amount, now, tenant_id),
                        )
                        connection.execute(
                            """
                            UPDATE reservations SET status='expired', updated_at=?
                            WHERE idempotency_key=?
                            """,
                            (now, key),
                        )
                        expired += 1
                    else:
                        connection.execute(
                            """
                            UPDATE budgets
                            SET reserved_microusd=reserved_microusd-?,
                                spent_microusd=spent_microusd+?,
                                updated_at=?
                            WHERE tenant_id=?
                            """,
                            (amount, amount, now, tenant_id),
                        )
                        connection.execute(
                            """
                            UPDATE reservations
                            SET actual_microusd=?, status='settled', updated_at=?
                            WHERE idempotency_key=?
                            """,
                            (amount, now, key),
                        )
                        conservatively_settled += 1
                return RecoveryResult(expired, conservatively_settled)

        return await self._worker.execute(recover_transaction)

    async def totals(self, tenant_id: str) -> tuple[int, int, int]:
        def read(connection: sqlite3.Connection) -> tuple[int, int, int]:
            row = connection.execute(
                """
                SELECT limit_microusd, spent_microusd, reserved_microusd
                FROM budgets WHERE tenant_id=?
                """,
                (tenant_id,),
            ).fetchone()
            if row is None:
                raise KeyError(tenant_id)
            return int(row[0]), int(row[1]), int(row[2])

        return await self._worker.execute(read)

    async def aggregate_totals(self) -> tuple[int, int, int]:
        """Return configured, spent, and reserved totals across all tenants."""

        def read(connection: sqlite3.Connection) -> tuple[int, int, int]:
            row = connection.execute(
                """
                SELECT
                    COALESCE(SUM(limit_microusd), 0),
                    COALESCE(SUM(spent_microusd), 0),
                    COALESCE(SUM(reserved_microusd), 0)
                FROM budgets
                """
            ).fetchone()
            if row is None:
                return 0, 0, 0
            return int(row[0]), int(row[1]), int(row[2])

        return await self._worker.execute(read)

    @staticmethod
    def _read_reservation(
        connection: sqlite3.Connection,
        idempotency_key: str,
    ) -> Reservation:
        row = connection.execute(
            "SELECT * FROM reservations WHERE idempotency_key=?",
            (idempotency_key,),
        ).fetchone()
        if row is None:
            raise RuntimeError("reservation disappeared inside transaction")
        return _reservation_from_row(row)
