# Architecture contract

## Purpose

SLOShield is a resource-governance gateway, not a general API gateway or model
router. It presents one OpenAI-compatible chat-completions ingress and applies a
common lifecycle to heterogeneous inference backends.

The alpha has one process, one Uvicorn worker, and one owner for each mutable
in-memory subsystem.

## Trust boundary

```text
untrusted client
    -> SLOShield (policy enforcement and payload visibility)
    -> configured upstream provider
```

The gateway reads request payloads because it proxies them. It must bound body
size, reject unsupported shapes, redact prompts from logs, keep provider keys
out of responses and logs, and apply queue and upstream deadlines.

## Two-resource model

Local and hosted inference share a governance lifecycle, but their scarce
resources are not identical.

| Constraint | Primary owner | Alpha mechanism |
|---|---|---|
| Local GPU/concurrency capacity | Local provider; bounded indirectly by gateway | Configured active-concurrency limit and observed behavior |
| Queue memory and waiting time | Gateway process | Bounded FIFO queue and monotonic deadline |
| Hosted provider RPM/TPM | Gateway process models an account-wide allowance | Provider-wide token buckets plus upstream response classification |
| Tenant RPM/TPM | Gateway process | Per-tenant token buckets |
| Internal monetary budget | SQLite ledger | Atomic reservation before dispatch and settlement from actual usage |
| External provider billing | Provider | Observed through usage data; not controlled exactly by the alpha |

The internal budget is a gateway safety model. It is not a claim that the
gateway controls or exactly reconciles the provider's invoice.

## Component ownership

| Component | State owned | Lifetime | Guarantee |
|---|---|---|---|
| FastAPI composition root | Shared HTTP client and long-lived services | Application lifespan | One initialized and closed instance per process |
| Backend adapter | Provider-specific request/response transport | Request plus application client | Common execution interface; no policy decisions |
| Quota manager | Provider and tenant token buckets | Process | Atomic hierarchical decision, process-local |
| Admission controller | FIFO queue, work-item transitions, active count | Process | Bounded queue and concurrency, process-local |
| Dispatcher task | Grant order and lease creation | Application lifespan | Single mutation path for dispatch decisions |
| Admission lease | One active-capacity unit | Granted request | Idempotent release on every exit path |
| Ledger owner | One SQLite connection and command stream | Application lifespan | Serialized durable budget transitions |
| Request handler | Request context and acquired-resource stack | Request | Cleanup and response mapping |

## Normalized request path

```text
client
  -> validate and normalize bounded request
  -> estimate input tokens, maximum output, and monetary cost
  -> atomically check provider-wide and tenant quotas
  -> [Day 3] reserve internal monetary budget
  -> enqueue bounded work item
  -> receive active-capacity lease
  -> [Day 3] mark budget reservation DISPATCHED
  -> execute selected backend adapter
  -> capture response and actual usage
  -> [Day 3] settle, or record conservative ambiguity/overrun
  -> release lease and transient resources
  -> return JSON or finish SSE stream
```

The Day 2 implementation currently composes quota, queue, lease, and backend;
quota consumption represents an attempted request and is not refunded after a
later queue rejection or cancellation. The precise billable dispatch boundary will be fixed with the Day 3 ledger. It
must occur before the upstream action that may create provider cost and after
the request has been granted capacity. Cancellation before that boundary
releases the monetary reservation; cancellation after it cannot assume no cost.

## Adapter boundary

The backend interface will eventually expose normal and streaming execution.
It is responsible for provider URL construction, authentication, HTTP exchange,
provider error classification, response parsing, usage extraction, and closing
upstream responses.

It is not responsible for tenant identity, queueing, quota policy, monetary
reservation, or scheduling. Switching configured backends must not change those
policy components.

## Consistency and restart boundary

Process-local state is intentionally lost on restart:

- Queue contents and work-item futures.
- Active-capacity leases and counters.
- Provider and tenant token buckets.
- Dispatcher task state.

SQLite state survives restart:

- Budgets and monetary totals.
- Reservation identities and fingerprints.
- Reservation, dispatch, settlement, release, expiry, and overrun records.

Recovery must conservatively classify persisted non-terminal reservations. The
alpha does not claim globally correct scheduling or quotas across multiple
workers, durable response replay, or exactly-once provider billing.

## Rejected alternatives for the alpha

- Multiple workers: each would own conflicting queues, counters, and buckets.
- A routing engine: choosing models dynamically is unrelated to proving the
  common governance lifecycle.
- Redis or PostgreSQL: distributed coordination is outside the four-day proof.
- A semaphore alone: it limits active calls but provides neither a bounded
  waiting queue nor explicit FIFO/deadline/cancellation state.
