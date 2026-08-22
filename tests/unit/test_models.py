from dataclasses import replace
from datetime import UTC, datetime

import pytest

from sloshield.models import NormalizedRequest, Usage, new_request_id


def make_request(
    *,
    request_id: str = "request-1",
    idempotency_key: str = "operation-1",
    backend_name: str = "fake",
    maximum_output_tokens: int = 100,
    body: dict[str, object] | None = None,
) -> NormalizedRequest:
    return NormalizedRequest(
        request_id=request_id,
        tenant_id="tenant-a",
        idempotency_key=idempotency_key,
        backend_name=backend_name,
        model_name="fake-model",
        received_at=datetime(2026, 8, 3, tzinfo=UTC),
        queue_deadline=10.0,
        provider_deadline=20.0,
        estimated_input_tokens=12,
        maximum_output_tokens=maximum_output_tokens,
        estimated_cost_microusd=500,
        stream=False,
        body=body
        or {
            "model": "fake-model",
            "messages": [{"role": "user", "content": "hello"}],
            "max_tokens": maximum_output_tokens,
            "stream": False,
        },
    )


def test_equivalent_json_produces_stable_fingerprint() -> None:
    first = make_request(
        body={
            "model": "fake-model",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": False,
            "max_tokens": 100,
        }
    )
    reordered = make_request(
        body={
            "max_tokens": 100,
            "stream": False,
            "messages": [{"content": "hello", "role": "user"}],
            "model": "fake-model",
        }
    )

    assert first.fingerprint == reordered.fingerprint


def test_semantic_execution_change_changes_fingerprint() -> None:
    original = make_request(maximum_output_tokens=100)
    changed = make_request(maximum_output_tokens=1_000)

    assert original.fingerprint != changed.fingerprint


def test_generated_lifecycle_metadata_does_not_change_fingerprint() -> None:
    first = make_request(request_id="request-1", idempotency_key="retry-key")
    retry = replace(
        first,
        request_id="request-2",
        received_at=datetime(2026, 8, 4, tzinfo=UTC),
        queue_deadline=30.0,
        provider_deadline=40.0,
    )

    assert first.fingerprint == retry.fingerprint


def test_backend_change_changes_fingerprint() -> None:
    assert make_request(backend_name="fake").fingerprint != make_request(
        backend_name="hosted"
    ).fingerprint


@pytest.mark.parametrize(
    ("input_tokens", "output_tokens"),
    [(-1, 0), (0, -1)],
)
def test_usage_rejects_negative_token_counts(
    input_tokens: int,
    output_tokens: int,
) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        Usage(input_tokens=input_tokens, output_tokens=output_tokens)


def test_request_ids_are_unique_hex_values() -> None:
    first = new_request_id()
    second = new_request_id()

    assert first != second
    assert len(first) == 32
    assert int(first, 16) >= 0
