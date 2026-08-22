import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest

from sloshield.ledger.repository import SQLiteWorker


async def wait_for_thread_event(event: threading.Event) -> None:
    observed = await asyncio.to_thread(event.wait, 1)
    assert observed is True


async def test_cancellation_does_not_transfer_connection_ownership_early(
    tmp_path: Path,
) -> None:
    worker = SQLiteWorker(tmp_path / "owner.db")
    await worker.start()
    first_started = threading.Event()
    allow_first_to_finish = threading.Event()
    second_started = threading.Event()

    def first_command(connection: sqlite3.Connection) -> None:
        first_started.set()
        assert allow_first_to_finish.wait(1)
        connection.execute("CREATE TABLE ownership_proof(value INTEGER)")

    def second_command(connection: sqlite3.Connection) -> int:
        second_started.set()
        connection.execute("INSERT INTO ownership_proof(value) VALUES (7)")
        return int(
            connection.execute("SELECT value FROM ownership_proof").fetchone()[0]
        )

    first = asyncio.create_task(worker.execute(first_command))
    await wait_for_thread_event(first_started)
    first.cancel()
    await asyncio.sleep(0)
    first.cancel()
    second = asyncio.create_task(worker.execute(second_command))
    await asyncio.sleep(0)

    assert second_started.is_set() is False

    allow_first_to_finish.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second == 7
    await worker.close()


async def test_worker_connection_is_created_and_closed_by_its_thread(
    tmp_path: Path,
) -> None:
    worker = SQLiteWorker(tmp_path / "thread.db")
    await worker.start()

    owner_thread = await worker.execute(lambda connection: threading.get_ident())
    assert owner_thread != threading.get_ident()

    await worker.close()
    assert worker.running is False
