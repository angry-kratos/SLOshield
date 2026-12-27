from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import Backend, UpstreamResponse
from sloshield.cancellation import run_to_completion
from sloshield.errors import DuplicateRequest, SLOShieldError
from sloshield.ledger.models import Reservation, ReservationStatus
from sloshield.ledger.service import BudgetLedger
from sloshield.models import NormalizedRequest, Usage
from sloshield.quotas.manager import QuotaManager
from sloshield.usage import UsageCapturingStream, usage_from_json
from sloshield.observability.logging import LifecycleLogger
from sloshield.observability.metrics import GatewayMetrics

type ActualCost = Callable[[str, Usage], int]


class GatewayLifecycle:
    """Compose policy and transport while preserving resource ownership."""

    def __init__(
        self,
        admission: AdmissionController,
        quotas: QuotaManager,
        backend: Backend,
        ledger: BudgetLedger,
        actual_cost: ActualCost,
        *,
        metrics: GatewayMetrics | None = None,
        logger: LifecycleLogger | None = None,
    ) -> None:
        self._admission = admission
        self._quotas = quotas
        self._backend = backend
        self._ledger = ledger
        self._actual_cost = actual_cost
        self._metrics = metrics or GatewayMetrics()
        self._logger = logger or LifecycleLogger()

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        try:
            return await self._send(request)
        except asyncio.CancelledError:
            self._metrics.client_cancellations.inc()
            self._metrics.requests_completed.labels(outcome="cancelled").inc()
            self._logger.event(
                "request_cancelled",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
            )
            raise
        except SLOShieldError as error:
            self._metrics.requests_rejected.labels(reason=error.code.value).inc()
            self._metrics.requests_completed.labels(outcome="rejected").inc()
            self._logger.event(
                "request_failed",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
                reason=error.code.value,
                status_code=error.status_code,
                level=logging.WARNING,
            )
            raise
        except BaseException:
            self._metrics.requests_completed.labels(outcome="error").inc()
            self._logger.event(
                "request_failed",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
                reason="internal_error",
                level=logging.ERROR,
            )
            raise

    async def _send(self, request: NormalizedRequest) -> UpstreamResponse:
        loop = asyncio.get_running_loop()
        self._metrics.estimated_cost_microusd.inc(
            request.estimated_cost_microusd
        )
        await self._quotas.consume(
            request.tenant_id,
            request.estimated_total_tokens,
        )
        self._logger.event(
            "quota_checked",
            request_id=request.request_id,
            tenant_id=request.tenant_id,
            backend=request.backend_name,
        )
        reserve = asyncio.ensure_future(
            self._ledger.reserve(
                request.idempotency_key,
                request.tenant_id,
                request.fingerprint,
                request.estimated_cost_microusd,
            )
        )
        try:
            reservation = await run_to_completion(reserve)
        except asyncio.CancelledError:
            # Only undo a hold this request created; a cancelled duplicate must
            # not release the budget of the original request.
            if not reserve.cancelled() and reserve.result().created:
                await run_to_completion(
                    self._ledger.release(request.idempotency_key)
                )
            raise
        if not reservation.created:
            raise DuplicateRequest()
        self._metrics.reserved_budget_microusd.inc(
            reservation.reserved_microusd
        )
        self._logger.event(
            "budget_reserved",
            request_id=request.request_id,
            tenant_id=request.tenant_id,
            backend=request.backend_name,
            amount_microusd=reservation.reserved_microusd,
        )

        timeout_seconds = max(
            0.0,
            request.queue_deadline - asyncio.get_running_loop().time(),
        )
        queue_started = loop.time()
        try:
            lease = await self._admission.acquire(
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                timeout_seconds=timeout_seconds,
            )
        except BaseException:

            async def release_reservation() -> None:
                released = await self._ledger.release(request.idempotency_key)
                self._metrics.reserved_budget_microusd.dec(
                    released.reserved_microusd
                )

            await run_to_completion(release_reservation())
            raise
        queue_wait = loop.time() - queue_started
        self._metrics.queue_wait_seconds.observe(queue_wait)
        self._metrics.requests_admitted.inc()
        self._logger.event(
            "admitted",
            request_id=request.request_id,
            tenant_id=request.tenant_id,
            backend=request.backend_name,
            duration_seconds=queue_wait,
        )

        try:
            await self._ledger.mark_dispatched(request.idempotency_key)
        except BaseException:
            try:
                await run_to_completion(self._resolve_failed_dispatch(request))
            finally:
                await lease.release()
            raise

        try:
            self._logger.event(
                "provider_dispatched",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
            )
            upstream_started = loop.time()
            upstream = await self._backend.send(request)
            self._metrics.upstream_duration_seconds.observe(
                loop.time() - upstream_started
            )
        except BaseException:
            try:
                await run_to_completion(self._settle_and_record(request, None))
            finally:
                await lease.release()
            raise

        if not upstream.streaming:
            try:
                usage = usage_from_json(upstream.body or b"")
                await run_to_completion(self._settle_and_record(request, usage))
            finally:
                await lease.release()
            self._record_provider_status(upstream.status_code)
            outcome = "success" if upstream.status_code < 400 else "provider_error"
            self._metrics.requests_completed.labels(outcome=outcome).inc()
            self._logger.event(
                "request_completed",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
                status_code=upstream.status_code,
            )
            return upstream

        if upstream.chunks is None:
            await lease.release()
            raise RuntimeError("streaming response has no chunk iterator")

        capture = UsageCapturingStream(upstream.chunks)
        settlement_lock = asyncio.Lock()
        terminal_lock = asyncio.Lock()
        settled = False
        terminal_recorded = False
        stream_started = loop.time()
        first_chunk_seen = False

        async def settle_once() -> None:
            nonlocal settled
            async with settlement_lock:
                if settled:
                    return
                await self._settle_and_record(request, capture.usage)
                settled = True

        async def record_terminal(
            outcome: str,
            duration: float,
            reason: str | None = None,
        ) -> None:
            nonlocal terminal_recorded
            async with terminal_lock:
                if terminal_recorded:
                    return
                terminal_recorded = True
                self._metrics.requests_completed.labels(outcome=outcome).inc()
                if outcome == "cancelled":
                    self._metrics.client_cancellations.inc()
                    self._logger.event(
                        "request_cancelled",
                        request_id=request.request_id,
                        tenant_id=request.tenant_id,
                        backend=request.backend_name,
                        duration_seconds=duration,
                    )
                    return
                if outcome == "stream_error":
                    self._logger.event(
                        "request_failed",
                        request_id=request.request_id,
                        tenant_id=request.tenant_id,
                        backend=request.backend_name,
                        reason=reason or "partial_stream_failure",
                        duration_seconds=duration,
                        level=logging.ERROR,
                    )
                    return
                self._record_provider_status(upstream.status_code)
                self._logger.event(
                    "stream_completed",
                    request_id=request.request_id,
                    tenant_id=request.tenant_id,
                    backend=request.backend_name,
                    status_code=upstream.status_code,
                    duration_seconds=duration,
                )
                self._logger.event(
                    "request_completed",
                    request_id=request.request_id,
                    tenant_id=request.tenant_id,
                    backend=request.backend_name,
                    status_code=upstream.status_code,
                )

        async def finish_stream(outcome: str, reason: str | None) -> None:
            await settle_once()
            duration = loop.time() - stream_started
            self._metrics.stream_duration_seconds.observe(duration)
            await record_terminal(outcome, duration, reason)

        async def governed_chunks():
            nonlocal first_chunk_seen
            outcome = (
                "success" if upstream.status_code < 400 else "provider_error"
            )
            reason: str | None = None
            try:
                async for chunk in capture:
                    if not first_chunk_seen:
                        first_chunk_seen = True
                        first_token = loop.time() - stream_started
                        self._metrics.time_to_first_token_seconds.observe(first_token)
                        self._logger.event(
                            "first_token",
                            request_id=request.request_id,
                            tenant_id=request.tenant_id,
                            backend=request.backend_name,
                            duration_seconds=first_token,
                        )
                    yield chunk
            except (GeneratorExit, asyncio.CancelledError):
                outcome = "cancelled"
                reason = "client_cancelled"
                raise
            except BaseException:
                outcome = "stream_error"
                reason = "partial_stream_failure"
                raise
            finally:
                await run_to_completion(finish_stream(outcome, reason))

        async def close_owned_resources() -> None:
            try:
                await upstream.close()
            finally:
                try:
                    await settle_once()
                finally:
                    try:
                        await lease.release()
                    finally:
                        await record_terminal(
                            "cancelled",
                            loop.time() - stream_started,
                            "client_cancelled",
                        )

        return UpstreamResponse.streaming_response(
            status_code=upstream.status_code,
            headers=upstream.headers,
            chunks=governed_chunks(),
            close_callback=lambda: run_to_completion(close_owned_resources()),
        )

    async def _settle_and_record(
        self,
        request: NormalizedRequest,
        usage: Usage | None,
    ) -> None:
        if usage is None:
            reservation = await self._ledger.settle_conservatively(
                request.idempotency_key
            )
        else:
            reservation = await self._ledger.settle(
                request.idempotency_key,
                self._actual_cost(request.model_name, usage),
            )
        self._record_settlement(request, reservation, usage)

    def _record_settlement(
        self,
        request: NormalizedRequest,
        reservation: Reservation,
        usage: Usage | None,
    ) -> None:
        actual = reservation.actual_microusd or 0
        self._metrics.reserved_budget_microusd.dec(
            reservation.reserved_microusd
        )
        self._metrics.settled_budget_microusd.inc(actual)
        self._metrics.actual_cost_microusd.inc(actual)
        if usage is not None:
            self._metrics.input_tokens.inc(usage.input_tokens)
            self._metrics.output_tokens.inc(usage.output_tokens)
        if reservation.status is ReservationStatus.OVERRUN:
            self._metrics.reservation_overruns.inc()
        self._logger.event(
            "budget_settled",
            request_id=request.request_id,
            tenant_id=request.tenant_id,
            backend=request.backend_name,
            amount_microusd=actual,
            input_tokens=usage.input_tokens if usage is not None else None,
            output_tokens=usage.output_tokens if usage is not None else None,
            level=(
                logging.ERROR
                if reservation.status is ReservationStatus.OVERRUN
                else logging.INFO
            ),
        )

    def _record_provider_status(self, status_code: int) -> None:
        if status_code == 429:
            self._metrics.provider_429.inc()
        elif status_code >= 500:
            self._metrics.provider_5xx.inc()

    async def _resolve_failed_dispatch(self, request: NormalizedRequest) -> None:
        reservation = await self._ledger.get(request.idempotency_key)
        if reservation.status is ReservationStatus.RESERVED:
            released = await self._ledger.release(request.idempotency_key)
            self._metrics.reserved_budget_microusd.dec(
                released.reserved_microusd
            )
            self._logger.event(
                "budget_released",
                request_id=request.request_id,
                tenant_id=request.tenant_id,
                backend=request.backend_name,
                amount_microusd=released.reserved_microusd,
            )
        elif reservation.status is ReservationStatus.DISPATCHED:
            settled = await self._ledger.settle_conservatively(
                request.idempotency_key
            )
            self._record_settlement(request, settled, None)
