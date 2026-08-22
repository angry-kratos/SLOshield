from __future__ import annotations

import asyncio

from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import Backend, UpstreamResponse
from sloshield.models import NormalizedRequest
from sloshield.quotas.manager import QuotaManager


class GatewayLifecycle:
    """Compose policy and transport while preserving resource ownership."""

    def __init__(
        self,
        admission: AdmissionController,
        quotas: QuotaManager,
        backend: Backend,
    ) -> None:
        self._admission = admission
        self._quotas = quotas
        self._backend = backend

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        await self._quotas.consume(
            request.tenant_id,
            request.estimated_total_tokens,
        )
        timeout_seconds = max(
            0.0,
            request.queue_deadline - asyncio.get_running_loop().time(),
        )
        lease = await self._admission.acquire(
            tenant_id=request.tenant_id,
            request_id=request.request_id,
            timeout_seconds=timeout_seconds,
        )
        try:
            upstream = await self._backend.send(request)
        except BaseException:
            await lease.release()
            raise

        if not upstream.streaming:
            await lease.release()
            return upstream

        if upstream.chunks is None:
            await lease.release()
            raise RuntimeError("streaming response has no chunk iterator")

        async def close_owned_resources() -> None:
            try:
                await upstream.close()
            finally:
                await lease.release()

        return UpstreamResponse.streaming_response(
            status_code=upstream.status_code,
            headers=upstream.headers,
            chunks=upstream.chunks,
            close_callback=close_owned_resources,
        )
