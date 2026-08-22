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
from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import Settings
from sloshield.errors import SLOShieldError

type HttpClientFactory = Callable[[Settings], httpx.AsyncClient]


def _create_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.provider.timeout_seconds),
        limits=httpx.Limits(
            max_connections=100,
            max_keepalive_connections=20,
        ),
    )


def create_app(
    settings: Settings | None = None,
    client_factory: HttpClientFactory | None = None,
) -> FastAPI:
    """Compose the gateway without allocating network resources at import time."""

    resolved_settings = settings if settings is not None else Settings()
    resolved_client_factory = client_factory or _create_http_client

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        http_client = resolved_client_factory(resolved_settings)
        services: AppServices | None = None
        try:
            backend = OpenAICompatibleBackend(
                http_client,
                resolved_settings.provider,
            )
            services = AppServices(
                settings=resolved_settings,
                http_client=http_client,
                backend=backend,
            )
            application.state.services = services
            services.ready = True
            yield
        finally:
            if services is not None:
                services.ready = False
            await http_client.aclose()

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
