import asyncio
import json

import httpx
import pytest

from fake_provider.app import FakeProviderState
from fake_provider.scenarios import FakeScenario


def request_body(*, stream: bool = False) -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "live transport"}],
        "max_tokens": 8,
        "stream": stream,
    }


async def test_live_stream_preserves_order_usage_and_done(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate({"_test_chunks": 3})
    async with httpx.AsyncClient(timeout=2.0) as client:
        async with client.stream(
            "POST",
            f"{gateway_url}/v1/chat/completions",
            json=request_body(stream=True),
        ) as response:
            lines = [
                line.removeprefix("data: ")
                async for line in response.aiter_lines()
                if line.startswith("data: ")
            ]

    assert response.status_code == 200
    assert [json.loads(line)["choices"][0]["delta"]["content"] for line in lines[:3]] == [
        "chunk-0 ",
        "chunk-1 ",
        "chunk-2 ",
    ]
    assert json.loads(lines[3])["usage"]["total_tokens"] == 29
    assert lines[4] == "[DONE]"
    assert live_provider_state.streams_closed == 1


async def test_live_stream_delivers_first_event_before_completion(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    release_remaining_chunks = asyncio.Event()
    live_provider_state.continue_after_first_chunk = release_remaining_chunks
    live_provider_state.scenario = FakeScenario.model_validate({"_test_chunks": 2})

    async with httpx.AsyncClient(timeout=2.0) as client:
        async with client.stream(
            "POST",
            f"{gateway_url}/v1/chat/completions",
            json=request_body(stream=True),
        ) as response:
            lines = response.aiter_lines()
            first_line = await anext(lines)

            assert first_line.startswith("data: ")
            assert "chunk-0" in first_line
            assert live_provider_state.streams_closed == 0

            release_remaining_chunks.set()
            remaining = [line async for line in lines]

    assert any("chunk-1" in line for line in remaining)
    assert any(line == "data: [DONE]" for line in remaining)
    assert live_provider_state.streams_closed == 1


@pytest.mark.parametrize(
    ("provider_status", "gateway_status", "error_code"),
    [(429, 429, "upstream_rate_limited"), (500, 502, "upstream_error")],
)
async def test_live_provider_errors_are_typed(
    gateway_url: str,
    live_provider_state: FakeProviderState,
    provider_status: int,
    gateway_status: int,
    error_code: str,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate(
        {"_test_fail_status": provider_status}
    )
    async with httpx.AsyncClient(timeout=2.0) as client:
        response = await client.post(
            f"{gateway_url}/v1/chat/completions",
            json=request_body(),
            headers={"X-Request-ID": "live-failure-1"},
        )

    assert response.status_code == gateway_status
    assert response.headers["x-request-id"] == "live-failure-1"
    assert response.json()["error"]["code"] == error_code


async def test_live_upstream_timeout_is_typed(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate(
        {"_test_delay_ms": 500}
    )
    async with httpx.AsyncClient(timeout=2.0) as client:
        response = await client.post(
            f"{gateway_url}/v1/chat/completions",
            json=request_body(),
        )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


async def test_live_malformed_sse_is_relayed_without_process_failure(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate(
        {"_test_malformed_sse": True}
    )
    async with httpx.AsyncClient(timeout=2.0) as client:
        response = await client.post(
            f"{gateway_url}/v1/chat/completions",
            json=request_body(stream=True),
        )
        health = await client.get(f"{gateway_url}/healthz")

    assert b"data: {malformed-json}\n\n" in response.content
    assert response.content.endswith(b"data: [DONE]\n\n")
    assert health.status_code == 200


async def test_live_client_disconnect_closes_upstream_stream(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate(
        {"_test_chunks": 100, "_test_chunk_interval_ms": 20}
    )
    async with httpx.AsyncClient(timeout=2.0) as client:
        async with client.stream(
            "POST",
            f"{gateway_url}/v1/chat/completions",
            json=request_body(stream=True),
        ) as response:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    break

    async with asyncio.timeout(2):
        await live_provider_state.stream_closed.wait()

    assert live_provider_state.streams_opened == 1
    assert live_provider_state.streams_closed == 1


async def test_live_partial_upstream_failure_terminates_stream_and_process_survives(
    gateway_url: str,
    live_provider_state: FakeProviderState,
) -> None:
    live_provider_state.scenario = FakeScenario.model_validate(
        {"_test_chunks": 4, "_test_fail_after_chunks": 2}
    )
    async with httpx.AsyncClient(timeout=2.0) as client:
        with pytest.raises(httpx.RemoteProtocolError):
            await client.post(
                f"{gateway_url}/v1/chat/completions",
                json=request_body(stream=True),
            )
        health = await client.get(f"{gateway_url}/healthz")

    async with asyncio.timeout(2):
        await live_provider_state.stream_closed.wait()

    assert live_provider_state.streams_closed == 1
    assert health.status_code == 200
