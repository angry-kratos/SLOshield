import httpx

from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import ProviderConfig


class OpenAIBackend(OpenAICompatibleBackend):
    """Hosted OpenAI profile using only the gateway-owned configured key."""

    def __init__(self, client: httpx.AsyncClient, provider: ProviderConfig) -> None:
        if provider.api_key is None:
            raise ValueError("hosted OpenAI backend requires an API key")
        super().__init__(client, provider)

