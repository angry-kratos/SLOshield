from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sloshield.admission.lease import AdmissionLease


class WorkItemState(StrEnum):
    QUEUED = "queued"
    GRANTED = "granted"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass(slots=True)
class WorkItem:
    """Mutable queue state; mutation is owned by the controller condition."""

    tenant_id: str
    request_id: str
    deadline: float
    future: asyncio.Future[AdmissionLease]
    state: WorkItemState = WorkItemState.QUEUED
    lease: AdmissionLease | None = None

    def transition(self, target: WorkItemState) -> None:
        if self.state is not WorkItemState.QUEUED:
            raise RuntimeError(f"illegal work-item transition {self.state} -> {target}")
        if target is WorkItemState.QUEUED:
            raise RuntimeError("work item cannot transition back to queued")
        self.state = target

