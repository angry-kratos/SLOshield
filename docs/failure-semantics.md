# Failure semantics contract

Internal code uses typed failures, and the HTTP layer maps them deliberately
instead of turning every failure into status 500. Day 1 through Day 3
transport, quota, queue, timeout, cancellation, and budget paths have
executable coverage.

| Failure | Status / behavior | Retryable | Required cleanup |
|---|---:|---|---|
| Malformed request | 400 | No | No quota, budget, queue, or upstream state acquired |
| Unsupported or unbounded request shape | 422 | No | Reject before reservation or dispatch |
| Unknown model pricing | 422 | No | Reject before quota, reservation, or dispatch |
| Unknown tenant | 403 | No | Reject before policy consumption |
| Tenant RPM or estimated TPM exhausted | 429 with bounded `Retry-After` | Yes | Hierarchical decision consumes nothing |
| Provider RPM or estimated TPM exhausted | 429 with bounded `Retry-After` | Yes | Hierarchical decision consumes nothing |
| Queue full | 503 | Yes | Release undispatched monetary reservation |
| Queue deadline exceeded | 504 | Yes | Remove work item and release undispatched reservation |
| Internal budget exhausted | 402 | Not until budget changes | Do not enqueue or dispatch |
| Idempotency key reused with different fingerprint | 409 | No without correcting request | Preserve original reservation |
| Matching duplicate operation | 409 | No response replay in alpha | Preserve original terminal or active reservation; never redispatch |
| Upstream rate limit | 429 | Yes, subject to client policy | Close response; settle conservatively if dispatched |
| Upstream timeout | 504 | Yes | Close response/stream, release lease, preserve cancellation and ledger semantics |
| Upstream unavailable or connection failure | 503 | Yes | Same post-dispatch cleanup; do not expose secrets |
| Upstream invalid response before downstream bytes | 502 | Maybe | Close response and classify failure |
| Upstream 5xx | 502 | Yes | Count provider failure; safely redact body |
| Client cancellation | No response | No | Remove queued work or close upstream; release lease; release only if undispatched |
| Stream failure before first downstream byte | Map typed upstream failure | Depends on cause | Close upstream and finalize ledger state |
| Stream failure after partial output | Terminate stream; no replacement JSON status | Client decides | Log ambiguous usage, close upstream, settle conservatively |
| Actual cost exceeds reservation | Preserve provider response if otherwise valid; ledger state `OVERRUN` | No automatic retry | Store actual cost, increment metric, emit high-severity audit log |
| Internal invariant violation | 500 | No | Best-effort cleanup plus high-severity structured log |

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
