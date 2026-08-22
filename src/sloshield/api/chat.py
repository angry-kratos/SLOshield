from __future__ import annotations

import json
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal, cast

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sloshield.api.dependencies import AppServices, get_services
from sloshield.backends.base import UpstreamResponse
from sloshield.errors import (
    InternalInvariantViolation,
    InvalidRequest,
    RequestBodyTooLarge,
    UpstreamInvalidResponse,
    UpstreamProviderError,
    UpstreamRateLimited,
    UnsupportedRequestShape,
)
from sloshield.models import JsonObject, NormalizedRequest, new_request_id
from sloshield.usage import UsageCapturingStream

router = APIRouter()


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    """Cost-bounded request subset supported by the Day 1 transport."""

    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(min_length=1, max_length=200)]
    messages: Annotated[list[ChatMessage], Field(min_length=1, max_length=1_000)]
    max_tokens: Annotated[int | None, Field(gt=0)] = None
    stream: bool = False


def _bounded_header(
    value: str | None,
    *,
    default: str,
    name: str,
) -> str:
    resolved = value.strip() if value is not None else default
    if not resolved or len(resolved) > 128 or not resolved.isascii():
        raise InvalidRequest(f"{name} must be 1-128 ASCII characters")
    return resolved


async def _read_json_object(request: Request, maximum_bytes: int) -> object:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > maximum_bytes:
                raise RequestBodyTooLarge()
        except ValueError as error:
            raise InvalidRequest("content-length header is invalid") from error

    raw_body = await request.body()
    if len(raw_body) > maximum_bytes:
        raise RequestBodyTooLarge()
    try:
        return json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise InvalidRequest("request body is invalid JSON") from error


def _estimate_input_tokens(request: ChatRequest) -> int:
    """Conservative temporary byte bound, replaced by Day 2 estimation work."""

    byte_count = sum(
        len(message.role.encode("utf-8")) + len(message.content.encode("utf-8"))
        for message in request.messages
    )
    return max(1, byte_count)


def _estimate_cost_microusd(
    *,
    input_tokens: int,
    maximum_output_tokens: int,
    services: AppServices,
) -> int:
    provider = services.settings.provider
    numerator = (
        input_tokens * provider.input_microusd_per_million_tokens
        + maximum_output_tokens * provider.output_microusd_per_million_tokens
    )
    return (numerator + 999_999) // 1_000_000


def _normalize_request(
    body: object,
    request: Request,
    services: AppServices,
    request_id: str,
) -> NormalizedRequest:
    try:
        ingress = ChatRequest.model_validate(body)
    except ValidationError as error:
        raise UnsupportedRequestShape(
            "request does not match the supported alpha shape"
        ) from error

    tenant_id = _bounded_header(
        request.headers.get("x-tenant-id"),
        default="default",
        name="x-tenant-id",
    )
    idempotency_key = _bounded_header(
        request.headers.get("idempotency-key"),
        default=request_id,
        name="idempotency-key",
    )

    policy_maximum = services.settings.default_tenant_policy.max_tokens_per_request
    maximum_output_tokens = min(ingress.max_tokens or policy_maximum, policy_maximum)
    normalized_body = ingress.model_dump(mode="json")
    normalized_body["max_tokens"] = maximum_output_tokens
    normalized_body["stream"] = ingress.stream
    input_tokens = _estimate_input_tokens(ingress)
    now = monotonic()

    return NormalizedRequest(
        request_id=request_id,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        backend_name=services.settings.provider.name,
        model_name=ingress.model,
        received_at=datetime.now(UTC),
        queue_deadline=now + services.settings.max_queue_wait_seconds,
        provider_deadline=now + services.settings.provider.timeout_seconds,
        estimated_input_tokens=input_tokens,
        maximum_output_tokens=maximum_output_tokens,
        estimated_cost_microusd=_estimate_cost_microusd(
            input_tokens=input_tokens,
            maximum_output_tokens=maximum_output_tokens,
            services=services,
        ),
        stream=ingress.stream,
        body=cast(JsonObject, normalized_body),
    )


async def _raise_for_upstream_error(upstream: UpstreamResponse) -> None:
    if upstream.status_code < 400:
        return
    try:
        if upstream.status_code == 429:
            raw_retry_after = upstream.headers.get("retry-after")
            retry_after = (
                int(raw_retry_after)
                if raw_retry_after is not None and raw_retry_after.isdigit()
                else None
            )
            raise UpstreamRateLimited(retry_after)
        if upstream.status_code >= 500:
            raise UpstreamProviderError()
        raise UpstreamInvalidResponse()
    finally:
        await upstream.close()


@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    services: Annotated[AppServices, Depends(get_services)],
) -> Response:
    request_id = _bounded_header(
        request.headers.get("x-request-id"),
        default=new_request_id(),
        name="x-request-id",
    )
    request.state.request_id = request_id
    body = await _read_json_object(
        request,
        services.settings.max_request_body_bytes,
    )
    normalized = _normalize_request(body, request, services, request_id)
    upstream = await services.backend.send(normalized)
    await _raise_for_upstream_error(upstream)

    response_headers = {**upstream.headers, "x-request-id": normalized.request_id}
    if normalized.stream:
        if upstream.chunks is None:
            await upstream.close()
            raise InternalInvariantViolation()

        async def relay() -> AsyncIterator[bytes]:
            capture = UsageCapturingStream(upstream.chunks)
            try:
                async for chunk in capture:
                    yield chunk
            finally:
                await upstream.close()

        return StreamingResponse(
            relay(),
            status_code=upstream.status_code,
            headers=response_headers,
            media_type="text/event-stream",
        )

    if upstream.body is None:
        await upstream.close()
        raise InternalInvariantViolation()

    return Response(
        content=upstream.body,
        status_code=upstream.status_code,
        headers=response_headers,
    )
