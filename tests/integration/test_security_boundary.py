from pathlib import Path

import httpx
from pydantic import SecretStr

from sloshield.config import ProviderConfig, Settings
from sloshield.main import create_app


async def test_client_authorization_is_not_forwarded_and_upstream_is_configured(
    tmp_path: Path,
) -> None:
    captured: list[httpx.Request] = []

    async def provider(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            },
        )

    gateway = create_app(
        Settings(
            environment="test",
            database_path=tmp_path / "security.db",
            provider=ProviderConfig(
                base_url="https://operator-configured.example/base",
                api_key=SecretStr("configured-provider-secret"),
            ),
        ),
        client_factory=lambda settings: httpx.AsyncClient(
            transport=httpx.MockTransport(provider)
        ),
    )
    async with gateway.router.lifespan_context(gateway):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"authorization": "Bearer client-secret"},
                json={
                    "model": "fake-model",
                    "messages": [{"role": "user", "content": "private"}],
                    "max_tokens": 1,
                },
            )

    assert response.status_code == 200
    assert len(captured) == 1
    assert str(captured[0].url) == (
        "https://operator-configured.example/base/v1/chat/completions"
    )
    assert captured[0].headers["authorization"] == (
        "Bearer configured-provider-secret"
    )
    assert "client-secret" not in response.text
    assert "configured-provider-secret" not in response.text
