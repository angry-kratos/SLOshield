from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    REQUEST_BODY_TOO_LARGE = "request_body_too_large"
    UNSUPPORTED_REQUEST_SHAPE = "unsupported_request_shape"
    UNKNOWN_PRICING = "unknown_pricing"
    UNKNOWN_TENANT = "unknown_tenant"
    TENANT_RPM_EXCEEDED = "tenant_rpm_exceeded"
    TENANT_TPM_EXCEEDED = "tenant_tpm_exceeded"
    PROVIDER_RPM_EXCEEDED = "provider_rpm_exceeded"
    PROVIDER_TPM_EXCEEDED = "provider_tpm_exceeded"
    QUEUE_FULL = "queue_full"
    QUEUE_DEADLINE_EXCEEDED = "queue_deadline_exceeded"
    ADMISSION_CLOSED = "admission_closed"
    BUDGET_EXHAUSTED = "budget_exhausted"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    DUPLICATE_REQUEST = "duplicate_request"
    UPSTREAM_RATE_LIMITED = "upstream_rate_limited"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    UPSTREAM_INVALID_RESPONSE = "upstream_invalid_response"
    UPSTREAM_ERROR = "upstream_error"
    INTERNAL_INVARIANT_VIOLATION = "internal_invariant_violation"


class SLOShieldError(Exception):
    """Expected domain failure that the future API layer can map safely."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int,
        retry_after_seconds: int | None = None,
    ) -> None:
        if retry_after_seconds is not None and retry_after_seconds <= 0:
            raise ValueError("retry_after_seconds must be positive")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


class InvalidRequest(SLOShieldError):
    def __init__(self, message: str = "request is invalid") -> None:
        super().__init__(ErrorCode.INVALID_REQUEST, message, 400)


class RequestBodyTooLarge(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.REQUEST_BODY_TOO_LARGE,
            "request body exceeds the configured limit",
            413,
        )


class UnsupportedRequestShape(SLOShieldError):
    def __init__(self, message: str = "request shape is unsupported") -> None:
        super().__init__(ErrorCode.UNSUPPORTED_REQUEST_SHAPE, message, 422)


class UnknownPricing(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.UNKNOWN_PRICING,
            "model pricing is not configured",
            422,
        )


class UnknownTenant(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(ErrorCode.UNKNOWN_TENANT, "tenant is not configured", 403)


class _QuotaExceeded(SLOShieldError):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        retry_after_seconds: int,
    ) -> None:
        super().__init__(code, message, 429, retry_after_seconds)


class TenantRPMExceeded(_QuotaExceeded):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.TENANT_RPM_EXCEEDED,
            "tenant request quota exceeded",
            retry_after_seconds,
        )


class TenantTPMExceeded(_QuotaExceeded):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.TENANT_TPM_EXCEEDED,
            "tenant token quota exceeded",
            retry_after_seconds,
        )


class ProviderRPMExceeded(_QuotaExceeded):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.PROVIDER_RPM_EXCEEDED,
            "provider request quota exceeded",
            retry_after_seconds,
        )


class ProviderTPMExceeded(_QuotaExceeded):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            ErrorCode.PROVIDER_TPM_EXCEEDED,
            "provider token quota exceeded",
            retry_after_seconds,
        )


class QueueFull(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.QUEUE_FULL,
            "admission queue is full",
            503,
            retry_after_seconds=1,
        )


class QueueDeadlineExceeded(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.QUEUE_DEADLINE_EXCEEDED,
            "request deadline expired while waiting for capacity",
            504,
        )


class AdmissionClosed(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.ADMISSION_CLOSED,
            "gateway admission is shutting down",
            503,
            retry_after_seconds=1,
        )


class BudgetExceeded(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.BUDGET_EXHAUSTED,
            "tenant budget is exhausted",
            402,
        )


class IdempotencyConflict(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            "idempotency key was reused with a different request",
            409,
        )


class DuplicateRequest(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.DUPLICATE_REQUEST,
            "request already exists and response replay is unavailable",
            409,
        )


class UpstreamRateLimited(SLOShieldError):
    def __init__(self, retry_after_seconds: int | None = None) -> None:
        super().__init__(
            ErrorCode.UPSTREAM_RATE_LIMITED,
            "upstream provider rate limited the request",
            429,
            retry_after_seconds,
        )


class UpstreamTimeout(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.UPSTREAM_TIMEOUT,
            "upstream provider timed out",
            504,
        )


class UpstreamUnavailable(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "upstream provider is unavailable",
            503,
        )


class UpstreamInvalidResponse(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.UPSTREAM_INVALID_RESPONSE,
            "upstream provider returned an invalid response",
            502,
        )


class UpstreamProviderError(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.UPSTREAM_ERROR,
            "upstream provider returned an error",
            502,
        )


class InternalInvariantViolation(SLOShieldError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.INTERNAL_INVARIANT_VIOLATION,
            "internal invariant violation",
            500,
        )
