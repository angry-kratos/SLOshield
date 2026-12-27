# Failure semantics contract

Internal code uses typed failures, and the HTTP layer maps them deliberately
instead of turning every failure into status 500. Day 1 through Day 3
transport, quota, queue, timeout, cancellation, and budget paths have
executable coverage.

| Trigger | API status / behavior | Retryable | Ledger action | Lease / stream action | Observable signal |
|---|---:|---|---|---|---|
| Malformed request | 400 `invalid_request` | No | None acquired | None acquired | rejection reason log/counter |
| Oversized body | 413 `request_body_too_large` | No | None acquired | None acquired | rejection reason log/counter |
| Unsupported or unbounded shape | 422 `unsupported_request_shape` | No | None acquired | None acquired | rejection reason log/counter |
| Unknown pricing | 422 `unknown_pricing` | No | None acquired | None acquired | rejection reason log/counter |
| Unknown tenant | 403 `unknown_tenant` | No | None acquired | None acquired | rejection reason log/counter |
| Tenant or provider RPM/TPM exhausted | 429 plus bounded `Retry-After` | Yes | None acquired | None acquired | typed quota rejection |
| Queue full | 503 `queue_full` | Yes | `RESERVED -> RELEASED` | No lease granted | rejection; zero gauges |
| Queue deadline | 504 `queue_deadline_exceeded` | Maybe | `RESERVED -> RELEASED` | Remove item; no lease | rejection; zero gauges |
| Internal budget exhausted | 402 `budget_exhausted` | After policy change | No row created | Never queued | budget rejection |
| Same key, changed fingerprint | 409 `idempotency_conflict` | No | Original row unchanged | Never queued | conflict rejection |
| Matching duplicate | 409 `duplicate_request` | No replay in alpha | Original row unchanged | Never redispatched | duplicate rejection |
| Provider 429 | 429 `upstream_rate_limited` | Yes | Conservative settlement | Close response; release once | provider-429 counter |
| Provider 5xx | 502 `upstream_error` | Yes | Conservative settlement | Close response; release once | provider-5xx counter |
| Provider timeout | 504 `upstream_timeout` | Yes | Conservative settlement | Close if opened; release once | typed failure log/counter |
| Connection/reset before response | 503 `upstream_unavailable` | Yes | Conservative settlement | Release once | typed failure log/counter |
| Invalid response before bytes | 502 `upstream_invalid_response` | Maybe | Conservative settlement | Close and release once | typed failure log/counter |
| Queued client cancellation | No response | No | `RESERVED -> RELEASED` | Remove item | cancellation counter; zero queue |
| Active/stream cancellation | No response | No | Conservative post-dispatch settlement | Close upstream; release once | cancellation counter/log |
| Malformed SSE event | Relay; process stays healthy | Client decides | Use later usage or conservative amount | Close once | stream completion |
| Failure after partial bytes | Terminate; status cannot change | Client decides | Conservative if usage unknown | Close and release once | `stream_error` + failure log |
| Actual exceeds reservation | Valid provider response; `OVERRUN` | No automatic retry | Store full actual | Normal release | overrun counter + error log |
| Internal invariant violation | 500 | No | Path-specific best effort | Path-specific best effort | error log |

## Dispatch and monetary ambiguity

Before billable dispatch, failure or cancellation releases the reservation.
After billable dispatch, the gateway cannot infer that the provider charged
nothing merely because no complete response arrived. Known actual usage is
settled. Unknown post-dispatch usage is conservatively settled at the reserved
ceiling, preserving an auditable terminal record.

The alpha must never silently clamp actual cost to reserved cost.

## Streaming response limitation

HTTP status and headers are normally committed before the full stream is known.
If the provider fails after downstream bytes have been sent, the gateway cannot
replace the partial stream with a clean JSON error response. It terminates the
stream, closes upstream resources, records a structured lifecycle failure, and
leaves interpretation of partial output to the client.

## Safe upstream propagation

Provider status is classified rather than blindly copied. Provider bodies may
contain implementation details and are not forwarded or logged unless an
explicit safe schema allows it. API keys, authorization headers, full prompts,
and raw request identifiers are never exposed in error details or metric labels.

## Retry scope

`Retryable` describes whether a client may reasonably try a new operation. The
alpha does not automatically retry provider calls: doing so could duplicate
billable dispatch after an ambiguous failure. Automatic retry orchestration is
a post-alpha extension and is not required for `v0.1.0-alpha`.

## Executable evidence

- `tests/integration/test_failure_matrix.py` couples HTTP behavior, reservation
  state, capacity cleanup, stream closure, and metrics for transport and partial
  streaming failures.
- `tests/integration/test_chat_route.py` injects provider 429/500, timeout, and
  malformed SSE behavior.
- `tests/integration/test_day2_admission_route.py` proves queue full, deadline,
  and queued cancellation cleanup at the HTTP boundary.
- `tests/integration/test_live_client_disconnect.py` drops real client sockets
  while a request is queued and while it streams, through Uvicorn.
- `tests/integration/test_day3_budget_route.py` proves budget exhaustion,
  idempotency behavior, conservative settlement, and honest overruns.
- `tests/concurrency/test_admission.py` and
  `tests/concurrency/test_gateway_lifecycle.py` exercise the races behind the
  table rather than relying on timing alone.
