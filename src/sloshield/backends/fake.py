import httpx

from sloshield.backends.openai_compatible import OpenAICompatibleBackend
from sloshield.config import ProviderConfig


class FakeBackend(OpenAICompatibleBackend):
    """OpenAI-compatible deterministic provider profile used for tests."""

    def __init__(self, client: httpx.AsyncClient, provider: ProviderConfig) -> None:
        super().__init__(client, provider)

