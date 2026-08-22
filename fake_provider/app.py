from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import cast

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from fake_provider.scenarios import FakeScenario
from sloshield.models import JsonObject

type Sleep = Callable[[float], Awaitable[None]]


@dataclass(slots=True)
class FakeProviderState:
    """Observable state owned by one fake-provider application instance."""

    received_requests: list[JsonObject] = field(default_factory=list)
    streams_opened: int = 0
    streams_closed: int = 0
    scenario: FakeScenario | None = None
    stream_closed: asyncio.Event = field(default_factory=asyncio.Event)
    continue_after_first_chunk: asyncio.Event | None = None


def _usage(chunks: int) -> dict[str, int]:
    completion_tokens = chunks * 3
    return {
        "prompt_tokens": 20,
        "completion_tokens": completion_tokens,
        "total_tokens": 20 + completion_tokens,
    }


def _model_name(body: JsonObject) -> str:
    model = body.get("model")
    return model if isinstance(model, str) else "fake-model"


def _normal_response(body: JsonObject, chunks: int) -> dict[str, object]:
    return {
        "id": "fake-completion-1",
        "object": "chat.completion",
        "model": _model_name(body),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "fake response"},
                "finish_reason": "stop",
            }
        ],
        "usage": _usage(chunks),
    }


def create_app(
    *,
    sleep: Sleep = asyncio.sleep,
    state: FakeProviderState | None = None,
) -> FastAPI:
    """Create an isolated deterministic provider for tests or local use."""

    provider_state = state or FakeProviderState()
    application = FastAPI(title="SLOShield Fake Provider")
    application.state.fake_provider = provider_state

    @application.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> object:
        raw_body: object = await request.json()
        if not isinstance(raw_body, dict) or not all(
            isinstance(key, str) for key in raw_body
        ):
            raise HTTPException(status_code=400, detail="JSON object required")

        body = cast(JsonObject, raw_body)
        try:
            scenario = provider_state.scenario or FakeScenario.model_validate(body)
        except ValidationError as error:
            raise HTTPException(
                status_code=422,
                detail=error.errors(include_context=False),
            ) from error

        provider_state.received_requests.append(deepcopy(body))
        await sleep(scenario.delay_seconds)

        if scenario.connection_reset:
            raise ConnectionResetError("injected connection reset")

        if scenario.fail_status is not None:
            return JSONResponse(
                status_code=scenario.fail_status,
                content={
                    "error": {
                        "message": "injected provider failure",
                        "type": "injected_error",
                    }
                },
            )

        if body.get("stream") is not True:
            return _normal_response(body, scenario.chunks)

        async def generate_events() -> AsyncIterator[bytes]:
            provider_state.streams_opened += 1
            try:
                for index in range(scenario.chunks):
                    await sleep(scenario.chunk_interval_seconds)
                    chunk = {
                        "id": "fake-completion-1",
                        "object": "chat.completion.chunk",
                        "model": _model_name(body),
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": f"chunk-{index} "},
                                "finish_reason": None,
                            }
                        ],
                    }
                    yield f"data: {json.dumps(chunk, separators=(',', ':'))}\n\n".encode()

                    if index == 0 and provider_state.continue_after_first_chunk is not None:
                        await provider_state.continue_after_first_chunk.wait()

                    if scenario.fail_after_chunks == index + 1:
                        raise ConnectionResetError(
                            "injected connection reset during stream"
                        )

                if scenario.malformed_sse:
                    yield b"data: {malformed-json}\n\n"

                usage_event = {
                    "id": "fake-completion-1",
                    "object": "chat.completion.chunk",
                    "model": _model_name(body),
                    "choices": [],
                    "usage": _usage(scenario.chunks),
                }
                yield (
                    f"data: {json.dumps(usage_event, separators=(',', ':'))}\n\n"
                ).encode()
                yield b"data: [DONE]\n\n"
            finally:
                provider_state.streams_closed += 1
                provider_state.stream_closed.set()

        return StreamingResponse(
            generate_events(),
            media_type="text/event-stream",
        )

    return application


app = create_app()
