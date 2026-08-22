from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    DISPATCHED = "dispatched"
    SETTLED = "settled"
    RELEASED = "released"
    EXPIRED = "expired"
    OVERRUN = "overrun"


@dataclass(frozen=True, slots=True)
class Reservation:
    idempotency_key: str
    tenant_id: str
    fingerprint: str
    reserved_microusd: int
    actual_microusd: int | None
    status: ReservationStatus
    created_at: datetime
    updated_at: datetime
    created: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    expired: int
    conservatively_settled: int


class LedgerStateError(RuntimeError):
    """A requested operation violates the persisted reservation state machine."""


class BudgetConfigurationConflict(LedgerStateError):
    """A persisted budget differs from static startup configuration."""
