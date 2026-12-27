from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal, cast

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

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
    UnknownTenant,
)
from sloshield.models import JsonObject, NormalizedRequest, new_request_id
from sloshield.pricing.estimator import estimate_input_tokens, maximum_output_tokens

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
    max_completion_tokens: Annotated[int | None, Field(gt=0)] = None
    stream: bool = False

    @model_validator(mode="after")
    def output_bound_must_be_unambiguous(self) -> "ChatRequest":
        if self.max_tokens is not None and self.max_completion_tokens is not None:
            raise ValueError("specify only one output-token bound")
        return self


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


def _estimate_cost_microusd(
    *,
    model_name: str,
    input_tokens: int,
    maximum_output_tokens: int,
    services: AppServices,
) -> int:
    return services.pricing.estimate(
        model_name,
        input_tokens,
        maximum_output_tokens,
    )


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

    tenant_policy = services.settings.tenant_policies.get(tenant_id)
    if tenant_policy is None:
        raise UnknownTenant()
    policy_maximum = tenant_policy.max_tokens_per_request
    requested_output = (
        ingress.max_completion_tokens
        if ingress.max_completion_tokens is not None
        else ingress.max_tokens
    )
    bounded_output = maximum_output_tokens(requested_output, policy_maximum)
    normalized_body = ingress.model_dump(mode="json", exclude_none=True)
    if ingress.max_completion_tokens is not None:
        normalized_body["max_completion_tokens"] = bounded_output
    else:
        normalized_body["max_tokens"] = bounded_output
    normalized_body["stream"] = ingress.stream
    input_tokens = estimate_input_tokens(
        (message.role, message.content) for message in ingress.messages
    )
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
        maximum_output_tokens=bounded_output,
        estimated_cost_microusd=_estimate_cost_microusd(
            model_name=ingress.model,
            input_tokens=input_tokens,
            maximum_output_tokens=bounded_output,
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


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _send_while_connected(
    request: Request,
    normalized: NormalizedRequest,
    services: AppServices,
) -> UpstreamResponse | None:
    """Run the lifecycle, cancelling it if the client leaves; None if it left.

    An ASGI server does not cancel the handler on disconnect, it only delivers
    ``http.disconnect``. Without this watcher an abandoned request would keep its
    queue slot and still be dispatched. Once a stream has started,
    ``StreamingResponse`` watches for the disconnect instead.
    """

    work = asyncio.create_task(
        services.lifecycle.send(normalized), name="gateway-lifecycle"
    )
    watcher = asyncio.create_task(
        _wait_for_disconnect(request), name="client-disconnect-watcher"
    )
    delivered = False
    try:
        await asyncio.wait({work, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            upstream = work.result()
            delivered = True
            return upstream
        watcher.result()
        return None
    finally:
        watcher.cancel()
        if not delivered:
            work.cancel()
            outcome, _ = await asyncio.gather(work, watcher, return_exceptions=True)
            if isinstance(outcome, UpstreamResponse):
                await outcome.close()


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
    tenant_id = _bounded_header(
        request.headers.get("x-tenant-id"),
        default="default",
        name="x-tenant-id",
    )
    request.state.tenant_id = tenant_id
    request.state.lifecycle_started = False
    services.metrics.requests_received.inc()
    services.lifecycle_logger.event(
        "request_received",
        request_id=request_id,
        tenant_id=tenant_id,
        backend=services.settings.provider.name,
    )
    body = await _read_json_object(
        request,
        services.settings.max_request_body_bytes,
    )
    normalized = _normalize_request(body, request, services, request_id)
    request.state.lifecycle_started = True
    upstream = await _send_while_connected(request, normalized, services)
    if upstream is None:
        # Nobody is left to read this; 499 is the conventional access-log status.
        return Response(status_code=499)
    await _raise_for_upstream_error(upstream)

    response_headers = {**upstream.headers, "x-request-id": normalized.request_id}
    if normalized.stream:
        if upstream.chunks is None:
            await upstream.close()
            raise InternalInvariantViolation()

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.chunks:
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
