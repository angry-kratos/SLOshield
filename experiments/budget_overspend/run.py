from __future__ import annotations

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from sloshield.errors import BudgetExceeded
from sloshield.ledger.service import BudgetLedger


async def run(path: Path) -> dict[str, object]:
    ledger = BudgetLedger(path)
    await ledger.start()
    try:
        await ledger.ensure_budget("experiment", 10_000)

        async def attempt(index: int) -> str | None:
            try:
                reservation = await ledger.reserve(
                    f"operation-{index}",
                    "experiment",
                    f"fingerprint-{index}",
                    3_000,
                )
                return reservation.idempotency_key if reservation.created else None
            except BudgetExceeded:
                return None

        outcomes = await asyncio.gather(*(attempt(index) for index in range(100)))
        created = [key for key in outcomes if key is not None]
        initial = await ledger.totals("experiment")

        duplicate = await ledger.reserve(
            created[0],
            "experiment",
            "fingerprint-0",
            3_000,
        )
        after_duplicate = await ledger.totals("experiment")

        await ledger.mark_dispatched(created[0])
        await ledger.settle(created[0], 1_500)
        await ledger.release(created[1])
        await ledger.mark_dispatched(created[2])
        overrun = await ledger.settle(created[2], 3_500)
        final = await ledger.totals("experiment")

        return {
            "attempts": 100,
            "created": len(created),
            "rejected": 100 - len(created),
            "initial": {
                "limit_microusd": initial[0],
                "spent_microusd": initial[1],
                "reserved_microusd": initial[2],
                "internal_overshoot_microusd": max(
                    0,
                    initial[1] + initial[2] - initial[0],
                ),
            },
            "duplicate_created": duplicate.created,
            "duplicate_changed_totals": after_duplicate != initial,
            "final": {
                "limit_microusd": final[0],
                "spent_microusd": final[1],
                "reserved_microusd": final[2],
                "overrun_status": overrun.status.value,
                "overrun_actual_microusd": overrun.actual_microusd,
            },
        }
    finally:
        await ledger.close()


async def main() -> None:
    with TemporaryDirectory(prefix="sloshield-budget-") as temporary:
        result = await run(Path(temporary) / "ledger.db")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
