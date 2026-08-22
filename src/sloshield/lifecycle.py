from __future__ import annotations

import asyncio
from collections.abc import Callable

from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import Backend, UpstreamResponse
from sloshield.errors import DuplicateRequest
from sloshield.ledger.models import ReservationStatus
from sloshield.ledger.service import BudgetLedger
from sloshield.models import NormalizedRequest, Usage
from sloshield.quotas.manager import QuotaManager
from sloshield.usage import UsageCapturingStream, usage_from_json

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
    ) -> None:
        self._admission = admission
        self._quotas = quotas
        self._backend = backend
        self._ledger = ledger
        self._actual_cost = actual_cost

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        await self._quotas.consume(
            request.tenant_id,
            request.estimated_total_tokens,
        )
        try:
            reservation = await self._ledger.reserve(
                request.idempotency_key,
                request.tenant_id,
                request.fingerprint,
                request.estimated_cost_microusd,
            )
        except asyncio.CancelledError:
            await self._ledger.release_matching_reserved(
                request.idempotency_key,
                request.tenant_id,
                request.fingerprint,
            )
            raise
        if not reservation.created:
            raise DuplicateRequest()

        timeout_seconds = max(
            0.0,
            request.queue_deadline - asyncio.get_running_loop().time(),
        )
        try:
            lease = await self._admission.acquire(
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                timeout_seconds=timeout_seconds,
            )
        except BaseException:
            await self._ledger.release(request.idempotency_key)
            raise

        try:
            await self._ledger.mark_dispatched(request.idempotency_key)
        except BaseException:
            try:
                await self._resolve_failed_dispatch(request.idempotency_key)
            finally:
                await lease.release()
            raise

        try:
            upstream = await self._backend.send(request)
        except BaseException:
            try:
                await self._ledger.settle_conservatively(request.idempotency_key)
            finally:
                await lease.release()
            raise

        if not upstream.streaming:
            try:
                usage = usage_from_json(upstream.body or b"")
                await self._settle(
                    request.idempotency_key,
                    request.model_name,
                    usage,
                )
            finally:
                await lease.release()
            return upstream

        if upstream.chunks is None:
            await lease.release()
            raise RuntimeError("streaming response has no chunk iterator")

        capture = UsageCapturingStream(upstream.chunks)
        settlement_lock = asyncio.Lock()
        settled = False

        async def settle_once() -> None:
            nonlocal settled
            async with settlement_lock:
                if settled:
                    return
                await self._settle(
                    request.idempotency_key,
                    request.model_name,
                    capture.usage,
                )
                settled = True

        async def governed_chunks():
            try:
                async for chunk in capture:
                    yield chunk
            finally:
                await settle_once()

        async def close_owned_resources() -> None:
            try:
                await upstream.close()
            finally:
                try:
                    await settle_once()
                finally:
                    await lease.release()

        return UpstreamResponse.streaming_response(
            status_code=upstream.status_code,
            headers=upstream.headers,
            chunks=governed_chunks(),
            close_callback=close_owned_resources,
        )

    async def _settle(
        self,
        idempotency_key: str,
        model_name: str,
        usage: Usage | None,
    ) -> None:
        if usage is None:
            await self._ledger.settle_conservatively(idempotency_key)
            return
        await self._ledger.settle(
            idempotency_key,
            self._actual_cost(model_name, usage),
        )

    async def _resolve_failed_dispatch(self, idempotency_key: str) -> None:
        reservation = await self._ledger.get(idempotency_key)
        if reservation.status is ReservationStatus.RESERVED:
            await self._ledger.release(idempotency_key)
        elif reservation.status is ReservationStatus.DISPATCHED:
            await self._ledger.settle_conservatively(idempotency_key)
