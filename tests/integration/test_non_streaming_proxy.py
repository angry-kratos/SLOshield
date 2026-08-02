from collections.abc import Mapping

import httpx


def test_non_streaming_request_reaches_fake_provider_and_returns_response(
    gateway_url: str,
    fake_provider_requests: list[Mapping[str, object]],
) -> None:
    request_body = {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "transport-marker-7f3a"}],
        "max_tokens": 8,
        "stream": False,
    }

    response = httpx.post(
        f"{gateway_url}/v1/chat/completions",
        json=request_body,
        timeout=2.0,
    )

    assert response.status_code == 200
    assert response.json() == {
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
    }
    assert fake_provider_requests == [request_body]
