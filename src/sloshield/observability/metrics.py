from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class GatewayMetrics:
    """Low-cardinality process-local metrics for gateway reliability questions."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.requests_received = Counter(
            "sloshield_requests_received",
            "Chat requests accepted at the normalized gateway boundary.",
            registry=self.registry,
        )
        self.requests_admitted = Counter(
            "sloshield_requests_admitted",
            "Requests granted an admission lease.",
            registry=self.registry,
        )
        self.requests_queued = Counter(
            "sloshield_requests_queued",
            "Requests submitted to the bounded admission queue.",
            registry=self.registry,
        )
        self.requests_rejected = Counter(
            "sloshield_requests_rejected",
            "Requests rejected by stable bounded reason code.",
            ("reason",),
            registry=self.registry,
        )
        self.requests_completed = Counter(
            "sloshield_requests_completed",
            "Terminal request outcomes.",
            ("outcome",),
            registry=self.registry,
        )
        self.active_requests = Gauge(
            "sloshield_active_requests",
            "Admission leases currently owned by requests.",
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "sloshield_queue_depth",
            "Work items currently owned by the admission queue.",
            registry=self.registry,
        )
        self.queue_wait_seconds = Histogram(
            "sloshield_queue_wait_seconds",
            "Time between queue submission and lease grant.",
            buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5, 15, 30),
            registry=self.registry,
        )
        self.upstream_duration_seconds = Histogram(
            "sloshield_upstream_duration_seconds",
            "Time until the upstream response headers are received.",
            buckets=(0.005, 0.01, 0.05, 0.1, 0.5, 1, 2, 5, 15, 30, 60),
            registry=self.registry,
        )
        self.time_to_first_token_seconds = Histogram(
            "sloshield_time_to_first_token_seconds",
            "Time from stream ownership to the first upstream chunk.",
            buckets=(0.005, 0.01, 0.05, 0.1, 0.5, 1, 2, 5, 15, 30),
            registry=self.registry,
        )
        self.stream_duration_seconds = Histogram(
            "sloshield_stream_duration_seconds",
            "Duration for which a streaming response owns resources.",
            buckets=(0.01, 0.05, 0.1, 0.5, 1, 2, 5, 15, 30, 60, 120),
            registry=self.registry,
        )
        self.input_tokens = Counter(
            "sloshield_input_tokens",
            "Provider-reported input tokens settled by the gateway.",
            registry=self.registry,
        )
        self.output_tokens = Counter(
            "sloshield_output_tokens",
            "Provider-reported output tokens settled by the gateway.",
            registry=self.registry,
        )
        self.estimated_cost_microusd = Counter(
            "sloshield_estimated_cost_microusd",
            "Worst-case monetary amount reserved for requests.",
            registry=self.registry,
        )
        self.actual_cost_microusd = Counter(
            "sloshield_actual_cost_microusd",
            "Actual or conservative monetary amount settled.",
            registry=self.registry,
        )
        self.reserved_budget_microusd = Gauge(
            "sloshield_reserved_budget_microusd",
            "Current budget reserved across configured tenants.",
            registry=self.registry,
        )
        self.settled_budget_microusd = Gauge(
            "sloshield_settled_budget_microusd",
            "Budget settled across configured tenants.",
            registry=self.registry,
        )
        self.reservation_overruns = Counter(
            "sloshield_reservation_overruns",
            "Settlements whose actual cost exceeded their reservation.",
            registry=self.registry,
        )
        self.provider_429 = Counter(
            "sloshield_provider_429",
            "Rate-limit responses received from the provider.",
            registry=self.registry,
        )
        self.provider_5xx = Counter(
            "sloshield_provider_5xx",
            "5xx responses received from the provider.",
            registry=self.registry,
        )
        self.client_cancellations = Counter(
            "sloshield_client_cancellations",
            "Requests cancelled by the downstream client.",
            registry=self.registry,
        )

    def observe_admission(self, *, queued: int, active: int) -> None:
        self.queue_depth.set(queued)
        self.active_requests.set(active)
