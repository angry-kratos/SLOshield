import httpx

from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import ProviderConfig


class LocalBackend(OpenAICompatibleBackend):
    """Configured local OpenAI-compatible inference endpoint."""

    def __init__(self, client: httpx.AsyncClient, provider: ProviderConfig) -> None:
        super().__init__(client, provider)

