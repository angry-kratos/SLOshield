from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

T = TypeVar("T")


async def run_to_completion(awaitable: Awaitable[T]) -> T:
    """Finish ``awaitable`` even if the caller is cancelled, then re-raise.

    Starlette ends an abandoned stream through an anyio cancel scope, which
    cancels the task again at every ``await`` until it exits. Multi-step cleanup
    (read the reservation, settle it, record it, return the lease) therefore
    never gets past its first step unless it runs in a task of its own.
    """

    task = asyncio.ensure_future(awaitable)
    cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            if not task.cancelled():
                cancellation = error
        except BaseException:
            break
    result = task.result()
    if cancellation is not None:
        raise cancellation
    return result
