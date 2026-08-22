import os
from pathlib import Path

import httpx
import pytest

from sloshield.config import ModelPricing, ProviderConfig, Settings, TenantPolicy
from sloshield.main import create_app

RUN_HOSTED = os.getenv("SLOSHIELD_RUN_LIVE_OPENAI") == "1"
RUN_LOCAL = os.getenv("SLOSHIELD_RUN_LOCAL_MODEL") == "1"


def live_body(model: str, *, stream: bool) -> dict[str, object]:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with only: ok"}],
        "max_tokens": 8,
        "stream": stream,
    }


@pytest.mark.skipif(not RUN_HOSTED, reason="live OpenAI smoke test is opt-in")
@pytest.mark.parametrize("stream", [False, True])
async def test_live_openai_normal_and_streaming_smoke(
    tmp_path: Path,
    stream: bool,
) -> None:
    api_key = os.environ["OPENAI_API_KEY"]
    model = os.environ["SLOSHIELD_LIVE_OPENAI_MODEL"]
    provider = ProviderConfig(
        kind="openai",
        name="openai",
        base_url=os.getenv("SLOSHIELD_LIVE_OPENAI_BASE_URL", "https://api.openai.com"),
        api_key=api_key,
        model_pricing={
            model: ModelPricing(
                input_microusd_per_million_tokens=int(
                    os.environ["SLOSHIELD_LIVE_INPUT_MICROUSD_PER_MILLION"]
                ),
                output_microusd_per_million_tokens=int(
                    os.environ["SLOSHIELD_LIVE_OUTPUT_MICROUSD_PER_MILLION"]
                ),
            )
        },
    )
    app = create_app(
        settings=Settings(
            environment="test",
            database_path=tmp_path / f"hosted-{stream}.db",
            provider=provider,
            tenant_policies={"default": TenantPolicy(budget_microusd=1_000)},
        )
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=live_body(model, stream=stream),
            )
    assert response.status_code == 200


@pytest.mark.skipif(not RUN_LOCAL, reason="local model smoke test is opt-in")
@pytest.mark.parametrize("stream", [False, True])
async def test_local_openai_compatible_model_uses_full_gateway_lifecycle(
    tmp_path: Path,
    stream: bool,
) -> None:
    model = os.environ["SLOSHIELD_LOCAL_MODEL_NAME"]
    provider = ProviderConfig(
        kind="local",
        name="local",
        base_url=os.environ["SLOSHIELD_LOCAL_MODEL_BASE_URL"],
        model_pricing={model: ModelPricing()},
    )
    app = create_app(
        settings=Settings(
            environment="test",
            database_path=tmp_path / "local-model.db",
            provider=provider,
        )
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://gateway",
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                json=live_body(model, stream=stream),
            )
    assert response.status_code == 200
