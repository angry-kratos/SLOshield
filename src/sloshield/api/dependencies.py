from dataclasses import dataclass

import httpx
from fastapi import Request

from sloshield.backends.base import Backend
from sloshield.admission.controller import AdmissionController
from sloshield.config import Settings
from sloshield.lifecycle import GatewayLifecycle
from sloshield.ledger.service import BudgetLedger
from sloshield.pricing.catalogue import PricingCatalogue
from sloshield.quotas.manager import QuotaManager
from sloshield.observability.logging import LifecycleLogger
from sloshield.observability.metrics import GatewayMetrics


@dataclass(slots=True)
class AppServices:
    """Long-lived resources owned by one application lifespan."""

    settings: Settings
    http_client: httpx.AsyncClient
    backend: Backend
    admission: AdmissionController
    quotas: QuotaManager
    lifecycle: GatewayLifecycle
    ledger: BudgetLedger
    pricing: PricingCatalogue
    metrics: GatewayMetrics
    lifecycle_logger: LifecycleLogger
    ready: bool = False


def get_services(request: Request) -> AppServices:
    """Return initialized services to an API route during application lifespan."""

    services = getattr(request.app.state, "services", None)
    if not isinstance(services, AppServices):
        raise RuntimeError("application services are not initialized")
    return services


def get_optional_services(request: Request) -> AppServices | None:
    """Read services without failing, for lifecycle-aware readiness checks."""

    services = getattr(request.app.state, "services", None)
    return services if isinstance(services, AppServices) else None
