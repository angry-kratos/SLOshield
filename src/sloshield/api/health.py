from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sloshield.api.dependencies import get_optional_services

router = APIRouter()


@router.get("/healthz")
async def health() -> dict[str, str]:
    """Report process liveness without claiming dependency readiness."""

    return {"status": "ok"}


@router.get("/readyz")
async def readiness(request: Request) -> JSONResponse:
    """Report whether lifespan resources can currently serve gateway traffic."""

    services = get_optional_services(request)
    if services is None or not services.ready:
        return JSONResponse(status_code=503, content={"status": "not_ready"})
    return JSONResponse(status_code=200, content={"status": "ready"})

