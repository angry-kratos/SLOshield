from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol, Self, runtime_checkable

from sloshield.models import NormalizedRequest

type AsyncCloser = Callable[[], Awaitable[None]]

@dataclass(slots=True)
class UpstreamResponse:
    """Provider response with explicit buffered-or-streaming ownership."""

    status_code: int
    headers: dict[str, str]
    body: bytes | None
    chunks: AsyncIterator[bytes] | None
    _close_callback: AsyncCloser | None = field(default=None, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    _close_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock,
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        has_body = self.body is not None
        has_chunks = self.chunks is not None
        if has_body == has_chunks:
            raise ValueError("response must contain exactly one of body or chunks")
        if not 100 <= self.status_code <= 599:
            raise ValueError("status_code must be a valid HTTP status")
        if has_body:
            self._closed = True

    @classmethod
    def buffered(
        cls,
        *,
        status_code: int,
        headers: Mapping[str, str],
        body: bytes,
    ) -> Self:
        return cls(
            status_code=status_code,
            headers=dict(headers),
            body=body,
            chunks=None,
        )

    @classmethod
    def streaming_response(
        cls,
        *,
        status_code: int,
        headers: Mapping[str, str],
        chunks: AsyncIterator[bytes],
        close_callback: AsyncCloser,
    ) -> Self:
        return cls(
            status_code=status_code,
            headers=dict(headers),
            body=None,
            chunks=chunks,
            _close_callback=close_callback,
        )

    @property
    def streaming(self) -> bool:
        return self.chunks is not None

    @property
    def closed(self) -> bool:
        return self._closed

    async def close(self) -> None:
        """Close streaming resources once; retry is possible after cancellation."""

        async with self._close_lock:
            if self._closed:
                return
            if self._close_callback is not None:
                await self._close_callback()
            self._closed = True

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> None:
        await self.close()


@runtime_checkable
class Backend(Protocol):
    """Provider-independent operation required by the gateway service."""

    async def send(self, request: NormalizedRequest) -> UpstreamResponse: ...

