import json
from pathlib import Path

import httpx
import pytest

from sloshield.backends.local import LocalBackend
from sloshield.backends.openai import OpenAIBackend
from sloshield.config import ModelPricing, ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app


def response_body() -> bytes:
    return b'{"choices":[],"usage":{"prompt_tokens":1,"completion_tokens":1}}'


def request_body(*, stream: bool = False) -> dict[str, object]:
    return {
        "model": "fake-model",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 1,
        "stream": stream,
    }


class OneChunkStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content

    async def __aiter__(self):
        yield self._content


@pytest.mark.parametrize("kind", ["local", "openai"])
async def test_configured_backend_profile_uses_same_gateway_lifecycle(
    tmp_path: Path,
    kind: str,
) -> None:
    observed: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, content=response_body(), request=request)

    provider = ProviderConfig(
        kind=kind,  # type: ignore[arg-type]
        base_url="http://configured-upstream",
        api_key="gateway-provider-secret" if kind == "openai" else None,
        model_pricing={
            "fake-model": ModelPricing(
                input_microusd_per_million_tokens=1,
                output_microusd_per_million_tokens=1,
            )
        },
    )
    settings = Settings(
        environment="test",
        database_path=tmp_path / f"{kind}.db",
        provider=provider,
        tenant_policies={"default": TenantPolicy(budget_microusd=1_000)},
    )
    app = create_app(
        settings=settings,
        client_factory=lambda app_settings: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
    )

    async with app.router.lifespan_context(app):
        expected_type = OpenAIBackend if kind == "openai" else LocalBackend
        assert isinstance(app.state.services.backend, expected_type)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(),
                headers={"Authorization": "Bearer client-controlled-secret"},
            )

    assert response.status_code == 200
    if kind == "openai":
        assert observed[0].headers["authorization"] == "Bearer gateway-provider-secret"
    else:
        assert "authorization" not in observed[0].headers


async def test_hosted_stream_requests_usage_metadata(tmp_path: Path) -> None:
    observed_body: list[dict[str, object]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        observed_body.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=OneChunkStream(
                b'data: {"choices":[],"usage":{"prompt_tokens":1,'
                b'"completion_tokens":1}}\n\ndata: [DONE]\n\n'
            ),
            request=request,
        )

    settings = Settings(
        environment="test",
        database_path=tmp_path / "hosted-stream.db",
        provider=ProviderConfig(
            kind="openai",
            base_url="http://configured-upstream",
            api_key="gateway-provider-secret",
            model_pricing={
                "fake-model": ModelPricing(
                    input_microusd_per_million_tokens=1,
                    output_microusd_per_million_tokens=1,
                )
            },
        ),
    )
    app = create_app(
        settings=settings,
        client_factory=lambda app_settings: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=request_body(stream=True),
            )

    assert response.status_code == 200
    assert observed_body[0]["stream_options"] == {"include_usage": True}
