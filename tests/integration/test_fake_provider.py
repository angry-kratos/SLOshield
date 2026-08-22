import json
from collections.abc import AsyncIterator

import httpx
import pytest

from fake_provider.app import FakeProviderState, create_app


def request_body(**test_controls: object) -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 8,
        "stream": False,
        **test_controls,
    }


def completion_response() -> dict[str, object]:
    return {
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


@pytest.fixture
def provider_state() -> FakeProviderState:
    return FakeProviderState()


@pytest.fixture
async def provider_client(
    provider_state: FakeProviderState,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(state=provider_state)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake-provider",
    ) as client:
        yield client


async def test_non_streaming_response_includes_usage_and_records_request(
    provider_client: httpx.AsyncClient,
    provider_state: FakeProviderState,
) -> None:
    body = request_body()

    response = await provider_client.post("/v1/chat/completions", json=body)

    assert response.status_code == 200
    assert response.json() == completion_response()
    assert provider_state.received_requests == [body]


@pytest.mark.parametrize("status_code", [429, 500])
async def test_injected_status_is_returned_deterministically(
    provider_client: httpx.AsyncClient,
    status_code: int,
) -> None:
    response = await provider_client.post(
        "/v1/chat/completions",
        json=request_body(_test_fail_status=status_code),
    )

    assert response.status_code == status_code
    assert response.json() == {
        "error": {
            "message": "injected provider failure",
            "type": "injected_error",
        }
    }


async def test_injected_delay_uses_controllable_sleep() -> None:
    observed_delays: list[float] = []

    async def record_sleep(delay_seconds: float) -> None:
        observed_delays.append(delay_seconds)

    app = create_app(sleep=record_sleep)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake-provider",
    ) as client:
        response = await client.post(
            "/v1/chat/completions",
            json=request_body(_test_delay_ms=125),
        )

    assert response.status_code == 200
    assert observed_delays == [0.125]


async def test_streaming_emits_ordered_events_usage_and_done(
    provider_state: FakeProviderState,
) -> None:
    app = create_app(state=provider_state)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake-provider",
    ) as client:
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            json=request_body(stream=True, _test_chunks=3),
        ) as response:
            data_lines = [
                line.removeprefix("data: ")
                async for line in response.aiter_lines()
                if line.startswith("data: ")
            ]

    chunk_contents = [
        json.loads(line)["choices"][0]["delta"]["content"]
        for line in data_lines[:3]
    ]
    usage_event = json.loads(data_lines[3])

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert chunk_contents == ["chunk-0 ", "chunk-1 ", "chunk-2 "]
    assert usage_event["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 9,
        "total_tokens": 29,
    }
    assert data_lines[4] == "[DONE]"
    assert provider_state.streams_opened == 1
    assert provider_state.streams_closed == 1


async def test_malformed_sse_scenario_emits_invalid_json_event(
    provider_client: httpx.AsyncClient,
) -> None:
    async with provider_client.stream(
        "POST",
        "/v1/chat/completions",
        json=request_body(stream=True, _test_malformed_sse=True),
    ) as response:
        body = await response.aread()

    assert b"data: {malformed-json}\n\n" in body
    assert body.endswith(b"data: [DONE]\n\n")


async def test_partial_stream_failure_still_closes_stream(
    provider_state: FakeProviderState,
) -> None:
    app = create_app(state=provider_state)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake-provider",
    ) as client:
        with pytest.raises(
            ConnectionResetError,
            match="injected connection reset during stream",
        ):
            await client.post(
                "/v1/chat/completions",
                json=request_body(
                    stream=True,
                    _test_chunks=4,
                    _test_fail_after_chunks=2,
                ),
            )

    assert provider_state.streams_opened == 1
    assert provider_state.streams_closed == 1


async def test_connection_reset_before_response_is_injectable(
    provider_client: httpx.AsyncClient,
) -> None:
    with pytest.raises(ConnectionResetError, match="injected connection reset"):
        await provider_client.post(
            "/v1/chat/completions",
            json=request_body(_test_connection_reset=True),
        )
