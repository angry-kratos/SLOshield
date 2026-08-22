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
| Observability | Registry, bounded metrics, JSON logger | Application lifespan | Signals at ownership boundaries; no prompt labels/content |
| Load generator | Bounded job queue and fixed workers | Experiment run | Large logical workloads do not create one task per request |
| Request handler | Request context and acquired-resource stack | Request | Cleanup and response mapping |

## Normalized request path

```text
client
  -> validate and normalize bounded request
  -> estimate input tokens, maximum output, and monetary cost
  -> atomically check provider-wide and tenant quotas
  -> reserve internal monetary budget with BEGIN IMMEDIATE
  -> enqueue bounded work item
  -> receive active-capacity lease
  -> durably mark budget reservation DISPATCHED
  -> execute selected backend adapter
  -> capture response and actual usage
  -> settle actual usage, or record conservative ambiguity/overrun
  -> release lease and transient resources
  -> return JSON or finish SSE stream
```

Quota consumption represents an attempted request and is not refunded after a
later queue rejection or cancellation. The billable dispatch boundary is the
durable `RESERVED -> DISPATCHED` commit immediately before `backend.send()`.
Cancellation before that boundary releases the monetary reservation;
cancellation after it cannot assume no provider cost.

## Adapter boundary

The backend interface exposes normal and streaming execution.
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

## Operational evidence boundary

Logs reconstruct one request using correlation metadata while omitting payloads
and credentials. Metrics aggregate bounded dimensions; request and tenant IDs
never become labels. Admission owns queue/active gauges. Durable budget gauges
hydrate from SQLite after startup recovery.

The experiments provide evidence for bounded admission, configured quota
isolation, and gateway-internal reservation safety. They do not prove real-model
performance, FIFO fairness, external billing correctness, or distributed
coordination.
