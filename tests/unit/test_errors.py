import subprocess
import sys

import pytest

from sloshield.errors import (
    ErrorCode,
    IdempotencyConflict,
    ProviderTPMExceeded,
    QueueFull,
    SLOShieldError,
    UnsupportedRequestShape,
)


def test_failure_exposes_machine_readable_fields() -> None:
    failure = QueueFull()

    assert isinstance(failure, SLOShieldError)
    assert failure.code is ErrorCode.QUEUE_FULL
    assert failure.status_code == 503
    assert failure.retry_after_seconds == 1
    assert str(failure) == "admission queue is full"


def test_quota_failure_carries_retry_after() -> None:
    failure = ProviderTPMExceeded(retry_after_seconds=7)

    assert failure.code is ErrorCode.PROVIDER_TPM_EXCEEDED
    assert failure.status_code == 429
    assert failure.retry_after_seconds == 7


def test_retry_after_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        ProviderTPMExceeded(retry_after_seconds=0)


@pytest.mark.parametrize(
    ("failure", "expected_code", "expected_status"),
    [
        (
            UnsupportedRequestShape("tool calls are unsupported"),
            ErrorCode.UNSUPPORTED_REQUEST_SHAPE,
            422,
        ),
        (IdempotencyConflict(), ErrorCode.IDEMPOTENCY_CONFLICT, 409),
    ],
)
def test_distinct_failures_remain_distinguishable(
    failure: SLOShieldError,
    expected_code: ErrorCode,
    expected_status: int,
) -> None:
    assert failure.code is expected_code
    assert failure.status_code == expected_status


def test_domain_modules_import_without_fastapi_or_httpx() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "sys.modules['fastapi'] = None; "
                "sys.modules['httpx'] = None; "
                "import sloshield.models, sloshield.errors"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
