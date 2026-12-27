import gzip
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest

from fake_provider.app import FakeProviderState, create_app
from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import ProviderConfig
from sloshield.errors import UpstreamTimeout, UpstreamUnavailable
from sloshield.models import NormalizedRequest


def normalized_request(*, stream: bool = False) -> NormalizedRequest:
    return NormalizedRequest(
        request_id="request-1",
        tenant_id="tenant-a",
        idempotency_key="operation-1",
        backend_name="fake",
        model_name="fake-model",
        received_at=datetime(2026, 8, 3, tzinfo=UTC),
        queue_deadline=10.0,
        provider_deadline=20.0,
        estimated_input_tokens=5,
        maximum_output_tokens=8,
        estimated_cost_microusd=0,
        stream=stream,
        body={
            "model": "fake-model",
            "messages": [{"role": "user", "content": "hello"}],
            "max_tokens": 8,
            "stream": stream,
        },
    )


def provider_config(*, api_key: str | None = None) -> ProviderConfig:
    return ProviderConfig(
        name="fake",
        base_url="http://fake-provider",
        api_key=api_key,
        timeout_seconds=2.0,
    )


async def test_normal_response_is_buffered_and_upstream_is_closed() -> None:
    state = FakeProviderState()
    transport = httpx.ASGITransport(app=create_app(state=state))
    async with httpx.AsyncClient(transport=transport) as client:
        backend = OpenAICompatibleBackend(client, provider_config())

        response = await backend.send(normalized_request())

    assert response.status_code == 200
    assert response.streaming is False
    assert response.closed is True
    assert response.body is not None
    assert json.loads(response.body) == {
        "id": "fake-completion-1",
        "object": "chat.completion",
        "model": "fake-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "fake response"},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 20,
            "completion_tokens": 12,
            "total_tokens": 32,
        },
    }
    assert state.received_requests == [normalized_request().body]


class TrackingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.close_calls = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.close_calls += 1


async def test_stream_stays_open_until_idempotent_explicit_close() -> None:
    stream = TrackingStream([b"data: one\n\n", b"data: [DONE]\n\n"])

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=stream,
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(client, provider_config())
        response = await backend.send(normalized_request(stream=True))

        assert response.streaming is True
        assert response.closed is False
        assert response.chunks is not None
        assert await anext(response.chunks) == b"data: one\n\n"
        assert stream.close_calls == 0

        await response.close()
        await response.close()

    assert response.closed is True
    assert stream.close_calls == 1


async def test_only_safe_headers_are_exposed() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={
                "content-type": "application/json",
                "retry-after": "3",
                "x-ratelimit-remaining-requests": "0",
                "set-cookie": "provider-secret=cookie",
                "server": "private-provider-name",
                "connection": "close",
            },
            content=b'{"error":"limited"}',
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(client, provider_config())
        response = await backend.send(normalized_request())

    assert response.status_code == 429
    assert response.headers == {
        "content-type": "application/json",
        "retry-after": "3",
        "x-ratelimit-remaining-requests": "0",
    }


async def test_authorization_comes_only_from_provider_configuration() -> None:
    observed_headers: list[httpx.Headers] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        observed_headers.append(request.headers)
        return httpx.Response(200, content=b"{}", request=request)

    original = normalized_request()
    request = replace(
        original,
        body={
            **original.body,
            "authorization": "Bearer client-controlled-value",
        },
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(
            client,
            provider_config(api_key="trusted-provider-key"),
        )
        await backend.send(request)

    assert observed_headers[0]["authorization"] == "Bearer trusted-provider-key"
    assert "client-controlled-value" not in observed_headers[0]["authorization"]


@pytest.mark.parametrize(
    ("transport_error", "domain_error"),
    [
        (httpx.ReadTimeout("slow provider"), UpstreamTimeout),
        (httpx.ConnectError("provider refused connection"), UpstreamUnavailable),
    ],
)
async def test_transport_failures_are_mapped_without_generic_500(
    transport_error: httpx.TransportError,
    domain_error: type[Exception],
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        transport_error.request = request
        raise transport_error

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(client, provider_config())

        with pytest.raises(domain_error):
            await backend.send(normalized_request())


async def test_compressed_stream_is_decoded_before_relay() -> None:
    plain = b'data: {"usage":{"prompt_tokens":2,"completion_tokens":3}}\n\n'

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "content-encoding": "gzip"},
            stream=TrackingStream([gzip.compress(plain)]),
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        backend = OpenAICompatibleBackend(client, provider_config())
        response = await backend.send(normalized_request(stream=True))
        assert response.chunks is not None
        relayed = b"".join([chunk async for chunk in response.chunks])
        await response.close()

    assert "content-encoding" not in response.headers
    assert relayed == plain
