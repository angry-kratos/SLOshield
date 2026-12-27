from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from sloshield.backends.base import UpstreamResponse
from sloshield.config import ProviderConfig
from sloshield.errors import UpstreamTimeout, UpstreamUnavailable
from sloshield.models import NormalizedRequest

_PUBLIC_RESPONSE_HEADERS = frozenset({"content-type", "retry-after"})


def _public_headers(headers: httpx.Headers) -> dict[str, str]:
    return {
        key.lower(): value
        for key, value in headers.items()
        if key.lower() in _PUBLIC_RESPONSE_HEADERS
        or key.lower().startswith("x-ratelimit-")
    }


def _upstream_url(provider: ProviderConfig) -> str:
    return f"{str(provider.base_url).rstrip('/')}/v1/chat/completions"


class OpenAICompatibleBackend:
    """HTTP mechanics for one configured OpenAI-compatible provider.

    The caller owns the injected client. Application lifespan will create and
    close it in Chapter 10; this adapter owns only per-response resources.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        provider: ProviderConfig,
    ) -> None:
        self._client = client
        self._provider = provider

    async def send(self, request: NormalizedRequest) -> UpstreamResponse:
        headers = {"content-type": "application/json"}
        if self._provider.api_key is not None:
            secret = self._provider.api_key.get_secret_value()
            headers["authorization"] = f"Bearer {secret}"

        upstream_body = {**request.body, "stream": request.stream}
        if request.stream and self._provider.kind == "openai":
            upstream_body["stream_options"] = {"include_usage": True}
        upstream_request = self._client.build_request(
            "POST",
            _upstream_url(self._provider),
            headers=headers,
            json=upstream_body,
            timeout=self._provider.timeout_seconds,
        )

        response = await self._send_streaming(upstream_request)
        public_headers = _public_headers(response.headers)

        if request.stream:
            return UpstreamResponse.streaming_response(
                status_code=response.status_code,
                headers=public_headers,
                chunks=self._translate_chunks(response),
                close_callback=response.aclose,
            )

        try:
            body = await self._read_body(response)
        finally:
            await response.aclose()

        return UpstreamResponse.buffered(
            status_code=response.status_code,
            headers=public_headers,
            body=body,
        )

    async def _send_streaming(self, request: httpx.Request) -> httpx.Response:
        try:
            return await self._client.send(request, stream=True)
        except httpx.TimeoutException as error:
            raise UpstreamTimeout() from error
        except httpx.TransportError as error:
            raise UpstreamUnavailable() from error
        except OSError as error:
            raise UpstreamUnavailable() from error

    @staticmethod
    async def _read_body(response: httpx.Response) -> bytes:
        try:
            return await response.aread()
        except httpx.TimeoutException as error:
            raise UpstreamTimeout() from error
        except httpx.TransportError as error:
            raise UpstreamUnavailable() from error

    @staticmethod
    async def _translate_chunks(response: httpx.Response) -> AsyncIterator[bytes]:
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.TimeoutException as error:
            raise UpstreamTimeout() from error
        except httpx.TransportError as error:
            raise UpstreamUnavailable() from error
