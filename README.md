# SLOShield

SLOShield is a single-process Python resource-governance gateway that protects
local and hosted OpenAI-compatible inference backends with bounded admission,
hierarchical quotas, cancellation-safe request lifecycles, and transactionally
reserved internal budgets.

## Status

SLOShield is being built chapter by chapter toward `v0.1.0-alpha`. Day 1
transport, Day 2 admission/quotas, and Day 3 transactional budget accounting
are implemented and covered by unit, real HTTP integration, persistence, and
concurrency tests. Observability, the general load generator, containers, CI,
and final release evidence remain Day 4 work.

Current proven request path:

```text
client -> bounded normalization -> atomic provider/tenant quota decision
       -> atomic SQLite reservation -> bounded FIFO queue -> active lease
       -> durable DISPATCHED marker -> local/hosted backend -> JSON/SSE usage
       -> actual/conservative settlement -> cancellation-safe cleanup
```

## Alpha thesis

Every request receives an explicit decision: admit immediately, queue for a
bounded time, reject early, cancel and clean up, or settle actual usage after
completion. The gateway applies a common governance lifecycle while keeping
provider-specific HTTP behavior behind backend adapters.

## Required `v0.1.0-alpha` capabilities

- OpenAI-compatible chat-completions ingress.
- A configurable fake provider and adapters for local OpenAI-compatible and
  hosted OpenAI backends.
- Normal JSON and SSE streaming proxying.
- Client-cancellation propagation, upstream deadlines, and deliberate failure
  classification.
- A bounded FIFO queue, queue deadlines, and a fixed active-concurrency limit.
- Provider-wide and per-tenant RPM and estimated-TPM limits.
- Static tenant policy configuration.
- A persistent SQLite ledger using integer monetary units.
- Atomic, idempotent reservation, dispatch, settlement, release, restart
  recovery, and honest overrun recording.
- Structured lifecycle logs, bounded-label Prometheus metrics, a reproducible
  load generator, and fault injection.
- Unit, integration, concurrency, and experiment tests in CI.
- Reproducible overload, tenant-isolation, and budget-overspend experiments.
- Docker support, architecture and operations documentation, and an evidence-
  backed `v0.1.0-alpha` tag.

## Consistency model

SLOShield `v0.1.0-alpha` provides single-process scheduling and admission
control. It runs exactly one Uvicorn worker because the queue, dispatcher,
active-capacity counter, and token buckets have one in-memory owner. SQLite
durably owns internal budget state.

Multiple gateway workers or replicas require distributed coordination and are
outside the alpha consistency model.

## Explicit non-goals

The following are post-alpha extensions and are not required for
`v0.1.0-alpha`:

- Weighted or deficit-round-robin scheduling and starvation freedom.
- Adaptive concurrency, circuit breakers, or automatic retry orchestration.
- Dynamic model routing, semantic caching, or prompt rewriting.
- Redis, PostgreSQL, distributed locks, distributed quotas, or multiple
  gateway replicas.
- Kubernetes, multi-cloud deployment, or microservices.
- Production authentication, user registration, or customer billing.
- A dashboard, agent framework, LangChain, or vector database.
- OpenTelemetry collector infrastructure or multiple commercial providers.

## Evidence required before release

The alpha may be tagged only after:

- Unit, integration, and concurrency suites pass repeatedly.
- Normal, streaming, cancellation, timeout, and provider-failure transport
  paths pass real HTTP-level integration tests.
- Stress tests finish with zero queued requests and zero active requests.
- One hundred concurrent 3,000-micro-dollar attempts against a 10,000-micro-
  dollar budget produce exactly three new reservations and no internal
  overspend.
- Docker and CI smoke tests pass.
- All three experiments are reproducible and their saved results support the
  README's claims.
- Known limitations are explicit and no real secret is committed.

## Current test and experiment commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/unit tests/integration tests/concurrency
.\.venv\Scripts\python.exe experiments/day2_overload/run.py
.\.venv\Scripts\python.exe experiments/budget_overspend/run.py
```

Saved evidence lives in `experiments/day2_overload/results.md` and
`experiments/budget_overspend/results.md`. The overload result is a scheduler
simulation, not a real-model benchmark.

## Day 3 accounting claim

One hundred simultaneous 3,000-micro-dollar reservations against a
10,000-micro-dollar budget create exactly three reservations, reject 97, and
finish the reservation race at `spent=0`, `reserved=9,000`, with zero internal
reservation overshoot. Actual usage above an estimate is stored as `OVERRUN`;
it is never clamped.

Idempotency provides at-most-once gateway dispatch. Matching retries do not
reserve or dispatch twice, but the alpha does not persist provider responses
for replay and therefore does not claim exactly-once provider effects.

## Trust boundary

```text
client -> SLOShield -> configured upstream provider
```

SLOShield necessarily sees proxied payloads and request metadata. Prompts are
redacted from logs by default, secrets remain outside source control, and the
alpha's tenant header is demo-level identity rather than production
authentication.
