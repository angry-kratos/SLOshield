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

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        http_client = resolved_client_factory(resolved_settings)
        services: AppServices | None = None
        admission: AdmissionController | None = None
        ledger: BudgetLedger | None = None
        try:
            backend = resolved_backend_factory(http_client, resolved_settings)
            admission = AdmissionController(
                resolved_settings.max_concurrency,
                resolved_settings.max_queue_size,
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
            await ledger.recover()
            lifecycle = GatewayLifecycle(
                admission,
                quotas,
                backend,
                ledger,
                pricing.actual,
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
    application.include_router(chat_router)
    return application


app = create_app()
