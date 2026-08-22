from typing import Annotated

from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from sloshield.api.dependencies import AppServices, get_services

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
async def metrics(
    services: Annotated[AppServices, Depends(get_services)],
) -> Response:
    return Response(
        content=generate_latest(services.metrics.registry),
        media_type=CONTENT_TYPE_LATEST,
    )
