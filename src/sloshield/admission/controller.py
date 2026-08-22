from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from collections import deque
from contextlib import suppress

from sloshield.admission.lease import AdmissionLease
from sloshield.admission.work_item import WorkItem, WorkItemState
from sloshield.errors import AdmissionClosed, QueueDeadlineExceeded, QueueFull


type AdmissionObserver = Callable[[int, int], None]
type EnqueueObserver = Callable[[str, str], None]


class AdmissionController:
    """Single-owner FIFO dispatcher with bounded waiting and active work."""

    def __init__(
        self,
        max_concurrency: int,
        max_queue_size: int,
        observer: AdmissionObserver | None = None,
        enqueue_observer: EnqueueObserver | None = None,
    ) -> None:
        if max_concurrency <= 0 or max_queue_size <= 0:
            raise ValueError("admission bounds must be positive")
        self._max_concurrency = max_concurrency
        self._max_queue_size = max_queue_size
        self._available = max_concurrency
        self._queue: deque[WorkItem] = deque()
        self._condition = asyncio.Condition()
        self._dispatcher: asyncio.Task[None] | None = None
        self._closed = False
        self._observer = observer
        self._enqueue_observer = enqueue_observer

    @property
    def queued(self) -> int:
        return len(self._queue)

    @property
    def active(self) -> int:
        return self._max_concurrency - self._available

    @property
    def dispatcher_running(self) -> bool:
        return self._dispatcher is not None and not self._dispatcher.done()

    async def start(self) -> None:
        async with self._condition:
            if self._closed:
                raise AdmissionClosed()
            if self._dispatcher is None:
                self._dispatcher = asyncio.create_task(
                    self._dispatch_loop(),
                    name="admission-dispatcher",
                )

    async def acquire(
        self,
        tenant_id: str,
        request_id: str,
        timeout_seconds: float,
    ) -> AdmissionLease:
        if timeout_seconds < 0:
            raise ValueError("timeout_seconds must be non-negative")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[AdmissionLease] = loop.create_future()
        item = WorkItem(
            tenant_id=tenant_id,
            request_id=request_id,
            deadline=loop.time() + timeout_seconds,
            future=future,
        )
        async with self._condition:
            if self._closed:
                raise AdmissionClosed()
            if not self.dispatcher_running:
                raise RuntimeError("admission controller has not started")
            if len(self._queue) >= self._max_queue_size:
                raise QueueFull()
            self._queue.append(item)
            self._observe_state()
            self._observe_enqueue(item)
            self._condition.notify_all()

        try:
            async with asyncio.timeout_at(item.deadline):
                return await future
        except TimeoutError as error:
            await self._abandon(item, WorkItemState.EXPIRED)
            raise QueueDeadlineExceeded() from error
        except asyncio.CancelledError:
            await asyncio.shield(self._abandon(item, WorkItemState.CANCELLED))
            raise

    async def close(self) -> None:
        dispatcher: asyncio.Task[None] | None
        async with self._condition:
            if self._closed:
                dispatcher = self._dispatcher
            else:
                self._closed = True
                while self._queue:
                    item = self._queue.popleft()
                    if item.state is WorkItemState.QUEUED:
                        item.transition(WorkItemState.CANCELLED)
                    if not item.future.done():
                        item.future.set_exception(AdmissionClosed())
                self._observe_state()
                self._condition.notify_all()
                dispatcher = self._dispatcher

        if dispatcher is not None and not dispatcher.done():
            dispatcher.cancel()
            with suppress(asyncio.CancelledError):
                await dispatcher

    async def wait_for_idle(self, timeout_seconds: float) -> bool:
        """Wait for granted leases to return during bounded shutdown drain."""

        if timeout_seconds < 0:
            raise ValueError("timeout_seconds must be non-negative")
        try:
            async with asyncio.timeout(timeout_seconds):
                async with self._condition:
                    await self._condition.wait_for(lambda: self.active == 0)
            return True
        except TimeoutError:
            return False

    async def _abandon(self, item: WorkItem, target: WorkItemState) -> None:
        lease: AdmissionLease | None = None
        async with self._condition:
            if item.state is WorkItemState.QUEUED:
                with suppress(ValueError):
                    self._queue.remove(item)
                item.transition(target)
                if not item.future.done():
                    item.future.cancel()
            elif item.state is WorkItemState.GRANTED:
                lease = item.lease
            self._condition.notify_all()
            self._observe_state()
        if lease is not None:
            await lease.release()

    async def _release(self) -> None:
        async with self._condition:
            if self._available >= self._max_concurrency:
                raise RuntimeError("admission capacity released too many times")
            self._available += 1
            self._observe_state()
            self._condition.notify_all()

    async def _dispatch_loop(self) -> None:
        while True:
            async with self._condition:
                await self._condition.wait_for(
                    lambda: self._closed
                    or (bool(self._queue) and self._available > 0)
                )
                if self._closed:
                    return
                while self._queue and self._available > 0:
                    item = self._queue.popleft()
                    if item.state is not WorkItemState.QUEUED:
                        continue
                    if item.future.done():
                        item.transition(WorkItemState.CANCELLED)
                        self._observe_state()
                        continue
                    if asyncio.get_running_loop().time() >= item.deadline:
                        item.transition(WorkItemState.EXPIRED)
                        item.future.set_exception(QueueDeadlineExceeded())
                        self._observe_state()
                        continue

                    self._available -= 1
                    lease = AdmissionLease(self._release)
                    item.lease = lease
                    item.transition(WorkItemState.GRANTED)
                    item.future.set_result(lease)
                    self._observe_state()

    def _observe_state(self) -> None:
        if self._observer is not None:
            self._observer(self.queued, self.active)

    def _observe_enqueue(self, item: WorkItem) -> None:
        if self._enqueue_observer is None:
            return
        try:
            self._enqueue_observer(item.tenant_id, item.request_id)
        except Exception:
            logging.getLogger(__name__).exception(
                "admission enqueue observer failed"
            )
