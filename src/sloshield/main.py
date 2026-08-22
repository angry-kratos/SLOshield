from __future__ import annotations

from collections.abc import Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi import Request
from fastapi.responses import JSONResponse

from sloshield.api.dependencies import AppServices
from sloshield.api.chat import router as chat_router
from sloshield.api.health import router as health_router
from sloshield.api.metrics import router as metrics_router
from sloshield.admission.controller import AdmissionController
from sloshield.backends.base import Backend
from sloshield.backends.fake import FakeBackend
from sloshield.backends.local import LocalBackend
from sloshield.backends.openai import OpenAIBackend
from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import Settings
from sloshield.errors import SLOShieldError
from sloshield.lifecycle import GatewayLifecycle
from sloshield.ledger.service import BudgetLedger
from sloshield.pricing.catalogue import PricingCatalogue
from sloshield.quotas.manager import QuotaManager
from sloshield.quotas.policies import QuotaPolicy
from sloshield.observability.logging import LifecycleLogger, configure_logging
from sloshield.observability.metrics import GatewayMetrics

type HttpClientFactory = Callable[[Settings], httpx.AsyncClient]
type BackendFactory = Callable[[httpx.AsyncClient, Settings], Backend]


def _create_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.provider.timeout_seconds),
        limits=httpx.Limits(
            max_connections=100,
            max_keepalive_connections=20,
        ),
    )


def _create_backend(
    client: httpx.AsyncClient,
    settings: Settings,
) -> Backend:
    provider = settings.provider
    if provider.kind == "fake":
        return FakeBackend(client, provider)
    if provider.kind == "local":
        return LocalBackend(client, provider)
    if provider.kind == "openai":
        return OpenAIBackend(client, provider)
    return OpenAICompatibleBackend(client, provider)


def create_app(
    settings: Settings | None = None,
    client_factory: HttpClientFactory | None = None,
    backend_factory: BackendFactory | None = None,
) -> FastAPI:
    """Compose the gateway without allocating network resources at import time."""

    resolved_settings = settings if settings is not None else Settings()
    resolved_client_factory = client_factory or _create_http_client
    resolved_backend_factory = backend_factory or _create_backend
    configure_logging()
    metrics = GatewayMetrics()
    lifecycle_logger = LifecycleLogger()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        http_client = resolved_client_factory(resolved_settings)
        services: AppServices | None = None
        admission: AdmissionController | None = None
        ledger: BudgetLedger | None = None
        try:
            backend = resolved_backend_factory(http_client, resolved_settings)

            def observe_enqueue(tenant_id: str, request_id: str) -> None:
                metrics.requests_queued.inc()
                lifecycle_logger.event(
                    "queued",
                    request_id=request_id,
                    tenant_id=tenant_id,
                    backend=resolved_settings.provider.name,
                )

            admission = AdmissionController(
                resolved_settings.max_concurrency,
                resolved_settings.max_queue_size,
                observer=lambda queued, active: metrics.observe_admission(
                    queued=queued,
                    active=active,
                ),
                enqueue_observer=observe_enqueue,
            )
            quotas = QuotaManager(
                provider_policy=QuotaPolicy(
                    resolved_settings.provider.requests_per_minute,
                    resolved_settings.provider.tokens_per_minute,
                ),
                tenant_policies={
                    tenant_id: QuotaPolicy(
                        policy.requests_per_minute,
                        policy.tokens_per_minute,
                    )
                    for tenant_id, policy in resolved_settings.tenant_policies.items()
                },
            )
            pricing = PricingCatalogue(resolved_settings.provider.model_pricing)
            ledger = BudgetLedger(resolved_settings.database_path)
            await ledger.start()
            for tenant_id, policy in resolved_settings.tenant_policies.items():
                await ledger.ensure_budget(tenant_id, policy.budget_microusd)
            recovery = await ledger.recover()
            _, spent_microusd, reserved_microusd = await ledger.aggregate_totals()
            metrics.settled_budget_microusd.set(spent_microusd)
            metrics.reserved_budget_microusd.set(reserved_microusd)
            lifecycle_logger.event(
                "ledger_recovered",
                request_id="system",
                tenant_id="system",
                backend=resolved_settings.provider.name,
                reason=(
                    f"expired={recovery.expired},"
                    f"conservative={recovery.conservatively_settled}"
                ),
            )
            lifecycle = GatewayLifecycle(
                admission,
                quotas,
                backend,
                ledger,
                pricing.actual,
                metrics=metrics,
                logger=lifecycle_logger,
            )
            services = AppServices(
                settings=resolved_settings,
                http_client=http_client,
                backend=backend,
                admission=admission,
                quotas=quotas,
                lifecycle=lifecycle,
                ledger=ledger,
                pricing=pricing,
                metrics=metrics,
                lifecycle_logger=lifecycle_logger,
            )
            application.state.services = services
            await admission.start()
            services.ready = True
            yield
        finally:
            if services is not None:
                services.ready = False
            try:
                if admission is not None:
                    await admission.close()
                    await admission.wait_for_idle(
                        resolved_settings.shutdown_grace_seconds
                    )
            finally:
                try:
                    await http_client.aclose()
                finally:
                    if ledger is not None:
                        await ledger.close()

    application = FastAPI(title="SLOShield", lifespan=lifespan)

    @application.exception_handler(SLOShieldError)
    async def handle_domain_error(
        request: Request,
        error: SLOShieldError,
    ) -> JSONResponse:
        headers = (
            {"Retry-After": str(error.retry_after_seconds)}
            if error.retry_after_seconds is not None
            else None
        )
        request_id = getattr(request.state, "request_id", None)
        if isinstance(request_id, str):
            headers = {**(headers or {}), "x-request-id": request_id}
        lifecycle_started = bool(
            getattr(request.state, "lifecycle_started", False)
        )
        if not lifecycle_started and isinstance(request_id, str):
            tenant_id = getattr(request.state, "tenant_id", "unknown")
            if not isinstance(tenant_id, str):
                tenant_id = "unknown"
            metrics.requests_rejected.labels(reason=error.code.value).inc()
            metrics.requests_completed.labels(outcome="rejected").inc()
            lifecycle_logger.event(
                "request_failed",
                request_id=request_id,
                tenant_id=tenant_id,
                backend=resolved_settings.provider.name,
                reason=error.code.value,
                status_code=error.status_code,
            )
        return JSONResponse(
            status_code=error.status_code,
            headers=headers,
            content={
                "error": {
                    "code": error.code.value,
                    "message": error.message,
                }
            },
        )

    application.include_router(health_router)
    application.include_router(metrics_router)
    application.include_router(chat_router)
    return application


app = create_app()
