from collections.abc import AsyncIterator

import httpx
import pytest
from pathlib import Path

from fake_provider.app import FakeProviderState, create_app as create_provider_app
from fake_provider.scenarios import FakeScenario
from sloshield.config import ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


def gateway_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_path": Path(":memory:"),
        "provider": ProviderConfig(
            base_url="http://fake-provider",
            timeout_seconds=2.0,
        ),
        "tenant_policies": {
            "default": TenantPolicy(max_tokens_per_request=64),
            "tenant-a": TenantPolicy(max_tokens_per_request=64),
        },
        "max_request_body_bytes": 2_048,
    }
    values.update(overrides)
    return Settings.model_validate(values)


def request_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 8,
        "stream": False,
    }
    body.update(overrides)
    return body


@pytest.fixture
def provider_state() -> FakeProviderState:
    return FakeProviderState()


@pytest.fixture
async def gateway_client(
    provider_state: FakeProviderState,
) -> AsyncIterator[httpx.AsyncClient]:
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )

    def upstream_client_factory(settings: Settings) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=provider_transport)

    gateway = create_app(
        settings=gateway_settings(),
        client_factory=upstream_client_factory,
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            yield client


async def test_non_streaming_request_reaches_provider_and_returns_response(
    gateway_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
) -> None:
    response = await gateway_client.post(
        "/v1/chat/completions",
        json=request_body(),
        headers={"Idempotency-Key": "operation-1", "X-Tenant-ID": "tenant-a"},
    )

    assert response.status_code == 200
    assert response.headers["x-request-id"]
    assert len(response.headers["x-request-id"]) == 32
    assert response.json()["choices"][0]["message"]["content"] == "fake response"
    assert response.json()["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 12,
        "total_tokens": 32,
    }
    assert provider_state.received_requests == [request_body()]


async def test_valid_client_request_id_is_returned(
    gateway_client: httpx.AsyncClient,
) -> None:
    response = await gateway_client.post(
        "/v1/chat/completions",
        json=request_body(),
        headers={"X-Request-ID": "client-request-123"},
    )

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "client-request-123"


async def test_invalid_json_is_a_typed_client_error(
    gateway_client: httpx.AsyncClient,
) -> None:
    response = await gateway_client.post(
        "/v1/chat/completions",
        content=b'{"model":',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": {"code": "invalid_request", "message": "request body is invalid JSON"}
    }


@pytest.mark.parametrize(
    "unsupported",
    [
        {"tools": [{"type": "function"}]},
        {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
    ],
)
async def test_unsupported_shape_is_rejected_before_dispatch(
    gateway_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
    unsupported: dict[str, object],
) -> None:
    response = await gateway_client.post(
        "/v1/chat/completions",
        json=request_body(**unsupported),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_request_shape"
    assert provider_state.received_requests == []


async def test_output_bound_is_clamped_before_dispatch(
    gateway_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
) -> None:
    response = await gateway_client.post(
        "/v1/chat/completions",
        json=request_body(max_tokens=10_000),
    )

    assert response.status_code == 200
    assert provider_state.received_requests[0]["max_tokens"] == 64


async def test_oversized_body_is_rejected_before_dispatch(
    provider_state: FakeProviderState,
) -> None:
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )
    gateway = create_app(
        settings=gateway_settings(max_request_body_bytes=80),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )

    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(),
            )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_body_too_large"
    assert provider_state.received_requests == []


async def test_client_authorization_is_not_forwarded_upstream() -> None:
    observed_authorization: list[str | None] = []

    async def upstream_handler(request: httpx.Request) -> httpx.Response:
        observed_authorization.append(request.headers.get("authorization"))
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b"{}",
            request=request,
        )

    gateway = create_app(
        settings=gateway_settings(),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=httpx.MockTransport(upstream_handler)
        ),
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(),
                headers={"Authorization": "Bearer client-secret"},
            )

    assert response.status_code == 200
    assert observed_authorization == [None]


async def test_streaming_response_preserves_order_usage_done_and_cleanup(
    gateway_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
) -> None:
    async with gateway_client.stream(
        "POST",
        "/v1/chat/completions",
        json=request_body(stream=True),
    ) as response:
        data_lines = [
            line.removeprefix("data: ")
            async for line in response.aiter_lines()
            if line.startswith("data: ")
        ]

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [
        __import__("json").loads(line)["choices"][0]["delta"]["content"]
        for line in data_lines[:4]
    ] == ["chunk-0 ", "chunk-1 ", "chunk-2 ", "chunk-3 "]
    assert __import__("json").loads(data_lines[4])["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 12,
        "total_tokens": 32,
    }
    assert data_lines[5] == "[DONE]"
    assert provider_state.streams_opened == 1
    assert provider_state.streams_closed == 1


async def test_malformed_sse_is_relayed_and_upstream_closes(
    gateway_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
) -> None:
    provider_state.scenario = FakeScenario.model_validate(
        {"_test_malformed_sse": True}
    )
    async with gateway_client.stream(
        "POST",
        "/v1/chat/completions",
        json=request_body(stream=True),
    ) as response:
        content = await response.aread()

    assert response.status_code == 200
    assert b"data: {malformed-json}\n\n" in content
    assert content.endswith(b"data: [DONE]\n\n")
    assert provider_state.streams_closed == 1


@pytest.mark.parametrize(
    ("provider_status", "gateway_status", "error_code"),
    [
        (429, 429, "upstream_rate_limited"),
        (500, 502, "upstream_error"),
    ],
)
async def test_provider_status_is_classified_with_request_id(
    provider_state: FakeProviderState,
    provider_status: int,
    gateway_status: int,
    error_code: str,
) -> None:
    provider_state.scenario = FakeScenario.model_validate(
        {"_test_fail_status": provider_status}
    )
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )
    gateway = create_app(
        settings=gateway_settings(),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )

    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(),
                headers={"X-Request-ID": "failure-request-1"},
            )

    assert response.status_code == gateway_status
    assert response.headers["x-request-id"] == "failure-request-1"
    assert response.json()["error"]["code"] == error_code


async def test_upstream_timeout_is_typed_and_preserves_request_id() -> None:
    async def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("injected timeout", request=request)

    gateway = create_app(
        settings=gateway_settings(),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=httpx.MockTransport(timeout_handler)
        ),
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(),
                headers={"X-Request-ID": "timeout-request-1"},
            )

    assert response.status_code == 504
    assert response.headers["x-request-id"] == "timeout-request-1"
    assert response.json() == {
        "error": {
            "code": "upstream_timeout",
            "message": "upstream provider timed out",
        }
    }


async def test_tenant_rpm_is_enforced_before_provider_dispatch(
    provider_state: FakeProviderState,
) -> None:
    provider_transport = httpx.ASGITransport(
        app=create_provider_app(state=provider_state)
    )
    settings = gateway_settings(
        tenant_policies={
            "default": TenantPolicy(
                requests_per_minute=1,
                tokens_per_minute=10_000,
                max_tokens_per_request=64,
            )
        }
    )
    gateway = create_app(
        settings=settings,
        client_factory=lambda settings: httpx.AsyncClient(
            transport=provider_transport
        ),
    )

    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            first = await client.post("/v1/chat/completions", json=request_body())
            second = await client.post("/v1/chat/completions", json=request_body())

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["retry-after"] == "60"
    assert second.json()["error"]["code"] == "tenant_rpm_exceeded"
    assert len(provider_state.received_requests) == 1
