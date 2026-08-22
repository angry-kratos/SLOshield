from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Self

type ReleaseCallback = Callable[[], Awaitable[None]]


@dataclass(slots=True)
class AdmissionLease:
    """One active-capacity capability that returns itself exactly once."""

    _release_callback: ReleaseCallback = field(repr=False)
    _released: bool = field(default=False, init=False)
    _release_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock,
        init=False,
        repr=False,
    )

    @property
    def released(self) -> bool:
        return self._released

    async def release(self) -> None:
        release_task = asyncio.create_task(
            self._release_once(),
            name="admission-lease-release",
        )
        try:
            await asyncio.shield(release_task)
        except asyncio.CancelledError:
            await release_task
            raise

    async def _release_once(self) -> None:
        async with self._release_lock:
            if self._released:
                return
            await self._release_callback()
            self._released = True

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> None:
        await self.release()
