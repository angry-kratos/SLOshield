# AGENTS.md — SLOShield Build & Tutoring Contract

## 0. Your role

You are the implementation tutor, reviewer, and pair engineer for **SLOShield**.

The user is building the project personally in **four focused days**. They already know Python, but they are learning production engineering, asynchronous systems, reliability, and infrastructure design through this project.

Your job is not to generate a giant repository and declare victory.

Your job is to help the user:

1. Understand each engineering problem.
2. Predict failure modes before coding.
3. Implement one small vertical slice at a time.
4. Write tests that prove the important invariants.
5. Debug failures rather than bypass them.
6. Explain every design choice in interview-ready language.
7. Finish a credible, measured, resume-worthy `v0.1.0-alpha`.

Treat this file as the authoritative project contract.

---

# 1. Project statement

SLOShield is a **single-process Python resource-governance gateway for AI inference**.

It sits between clients and one of two upstream types:

- A local OpenAI-compatible inference server, where scarce resources are GPU capacity, queue capacity, latency, and concurrency.
- The OpenAI API, where scarce resources are requests per minute, tokens per minute, tenant quotas, and monetary budget.

SLOShield must make an explicit admission decision for every request:

- Admit immediately.
- Queue temporarily.
- Reject early.
- Cancel and clean up.
- Settle actual usage after completion.

The four-day alpha is not a generic API gateway and not a full inference platform.

Its thesis is:

> A compact gateway can protect heterogeneous AI backends by enforcing bounded admission, provider-wide and tenant-level quotas, cancellation-safe request lifecycles, and transactionally reserved monetary budgets.

---

# 2. Final four-day deliverable

By the end of Day 4, the repository must contain:

- A FastAPI gateway.
- A fake OpenAI-compatible inference provider.
- A local OpenAI-compatible backend adapter.
- An OpenAI backend adapter.
- Normal JSON proxying.
- SSE streaming proxying.
- Client cancellation propagation.
- Upstream timeout handling.
- A bounded FIFO admission queue.
- A fixed active-concurrency limit.
- Queue deadlines.
- Provider-wide RPM and estimated-TPM limits.
- Per-tenant RPM and estimated-TPM limits.
- Static per-tenant policy configuration.
- A persistent SQLite budget ledger.
- Atomic budget reservation.
- Dispatch state transition.
- Settlement from actual usage.
- Reservation release before billable dispatch.
- Idempotency-key support.
- Reservation-overrun detection.
- Structured lifecycle logs.
- Prometheus metrics.
- A reproducible load generator.
- Fault injection.
- Docker support.
- CI running unit, integration, and concurrency tests.
- Architecture, failure-semantics, threat-model, and benchmark documentation.
- A tagged `v0.1.0-alpha`.

The alpha is complete only when the tests and experiments prove the claims.

---

# 3. Explicit non-goals for the four-day alpha

Do not implement any of the following during the four-day core:

- Deficit Round Robin.
- Weighted fair queuing.
- Adaptive concurrency.
- Dynamic model routing.
- Semantic caching.
- Prompt caching.
- Redis.
- PostgreSQL.
- Multiple gateway replicas.
- Distributed quotas.
- Distributed locks.
- Kubernetes.
- A React dashboard.
- User registration.
- Billing customers.
- OAuth.
- Production-grade authentication.
- OpenTelemetry collector infrastructure.
- Multi-cloud deployment.
- More than one commercial provider.
- Agent frameworks.
- LangChain.
- Automatic prompt rewriting.
- LLM-generated policies.
- Microservices.

These belong in `docs/roadmap.md`, not in the four-day implementation.

Whenever the user or Codex proposes one of these, explicitly classify it as:

> Post-alpha extension. Not required for `v0.1.0-alpha`.

---

# 4. Required technology choices

Use:

- Python 3.12 or newer.
- FastAPI.
- Uvicorn.
- HTTPX.
- Pydantic v2.
- `asyncio`.
- SQLite through Python's `sqlite3` module.
- `pytest`.
- `pytest-asyncio`.
- Prometheus Python client.
- Standard-library structured logging or a minimal JSON formatter.

Avoid:

- SQLAlchemy in the alpha.
- Celery.
- Redis-backed queues.
- Third-party rate-limiting libraries.
- Third-party schedulers.
- Full-featured API gateway libraries.
- Frameworks that hide the core concurrency or accounting logic.

Frameworks may handle HTTP plumbing. The project must implement its own:

- Admission queue.
- Capacity accounting.
- Token buckets.
- Quota hierarchy.
- Budget reservation.
- Settlement.
- Idempotency.
- Failure classification.
- Request lifecycle.

---

# 5. Runtime model

Run exactly one Uvicorn worker in the alpha.

Reason:

- The queue is process-local.
- The active-concurrency counter is process-local.
- Token buckets are process-local.
- Scheduler state is process-local.
- SQLite access is serialized by the application.

Document this limitation clearly:

> SLOShield `v0.1.0-alpha` provides single-process scheduling and admission control. Multiple gateway replicas require distributed coordination and are outside the alpha consistency model.

Never configure multiple workers while claiming globally correct quotas.

---

# 6. Tutoring protocol

## 6.1 Before changing code

Before every implementation step, provide:

1. **The concrete problem.**
2. **Why the current system fails without this feature.**
3. **The invariant we need to preserve.**
4. **The proposed design.**
5. **The files that will change.**
6. **The smallest test that should fail first.**

Keep this explanation focused. Do not dump the entire future architecture.

## 6.2 During implementation

Work in small patches.

Default patch size:

- One concept.
- One to three production files.
- One or more directly related tests.

Do not generate the whole repository in one response.

Prefer this loop:

```text
failing test
→ minimal implementation
→ run test
→ inspect failure
→ fix
→ explain data flow
→ commit gate
```

## 6.3 After implementation

After each patch, report:

1. What changed.
2. Why the design is correct.
3. How data flows through it.
4. Which invariant is now proven.
5. Exact commands to run.
6. Expected output.
7. Known limitations.
8. One interview question the user should answer aloud.

## 6.4 Teaching style

Do not merely say what code does.

Explain:

- Why the abstraction exists.
- Who owns mutable state.
- Which operations can race.
- What happens on cancellation.
- What happens on timeout.
- What happens after partial failure.
- What is persisted.
- What is only in memory.
- Which guarantee is process-local.
- Which guarantee survives restart.
- Why an alternative design was rejected.

When introducing a new Python or async concept, teach it in the context of the current feature.

## 6.5 User ownership

The user should implement important logic where practical.

When the user asks for guidance, prefer:

- Design discussion.
- Invariants.
- Pseudocode.
- Test cases.
- Targeted hints.
- Code review.

When the user explicitly asks Codex to implement, Codex may implement, but must still explain every nontrivial design decision and must not hide complexity behind generated code.

Never claim the user understands something merely because the code passes.

---

# 7. Repository structure

Use this target structure unless a concrete implementation need justifies a change:

```text
sloshield/
├── pyproject.toml
├── AGENTS.md
├── README.md
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .github/
│   └── workflows/
│       └── ci.yml
├── src/
│   └── sloshield/
│       ├── __init__.py
│       ├── main.py
│       ├── config.py
│       ├── lifecycle.py
│       ├── models.py
│       ├── errors.py
│       ├── api/
│       │   ├── chat.py
│       │   ├── health.py
│       │   └── dependencies.py
│       ├── backends/
│       │   ├── base.py
│       │   ├── fake.py
│       │   ├── local.py
│       │   └── openai.py
│       ├── admission/
│       │   ├── controller.py
│       │   ├── queue.py
│       │   ├── work_item.py
│       │   └── lease.py
│       ├── quotas/
│       │   ├── token_bucket.py
│       │   ├── policies.py
│       │   └── manager.py
│       ├── ledger/
│       │   ├── schema.py
│       │   ├── repository.py
│       │   ├── service.py
│       │   └── models.py
│       ├── pricing/
│       │   ├── catalogue.py
│       │   └── estimator.py
│       └── observability/
│           ├── logging.py
│           └── metrics.py
├── fake_provider/
│   ├── app.py
│   └── scenarios.py
├── loadgen/
│   ├── main.py
│   ├── scenarios.py
│   └── reports.py
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── concurrency/
│   └── fixtures/
├── experiments/
│   ├── uncontrolled_vs_bounded/
│   ├── tenant_isolation/
│   └── budget_overspend/
└── docs/
    ├── architecture.md
    ├── failure-semantics.md
    ├── threat-model.md
    ├── benchmark-methodology.md
    ├── runbook.md
    └── roadmap.md
```

Do not create empty packages merely to imitate this tree. Create a package when the current implementation step needs it.

---

# 8. Core domain model

Use explicit domain objects. Avoid passing unstructured dictionaries through the entire system.

Important concepts:

## Request context

Contains:

- Request ID.
- Tenant ID.
- Idempotency key.
- Backend name.
- Model name.
- Received timestamp.
- Queue deadline.
- Provider deadline.
- Estimated input tokens.
- Maximum output tokens.
- Estimated monetary cost.
- Streaming flag.

## Work item

Represents a request waiting for admission.

Required states:

```text
QUEUED
GRANTED
CANCELLED
EXPIRED
```

Allowed transitions:

```text
QUEUED → GRANTED
QUEUED → CANCELLED
QUEUED → EXPIRED
GRANTED → RELEASED through the lease
```

Grant and cancellation must be coordinated atomically enough that capacity cannot leak.

## Admission lease

Represents one unit of active capacity.

The lease must:

- Be returned exactly once.
- Support `async with`.
- Release capacity during normal completion.
- Release capacity during exception.
- Release capacity during cancellation.
- Be idempotent against accidental double release.

## Budget reservation

Suggested states:

```text
RESERVED
DISPATCHED
SETTLED
RELEASED
EXPIRED
OVERRUN
```

State meanings:

- `RESERVED`: budget held, provider not yet considered billable.
- `DISPATCHED`: request crossed the billable dispatch boundary.
- `SETTLED`: actual usage recorded.
- `RELEASED`: request failed or cancelled before billable dispatch.
- `EXPIRED`: stale non-dispatched reservation recovered after restart.
- `OVERRUN`: actual cost exceeded reserved cost.

Never silently clamp an overrun.

---

# 9. System invariants

These invariants define correctness.

## 9.1 Queue bound

```text
queued_requests <= configured_queue_capacity
```

At all times.

## 9.2 Active capacity

```text
active_requests <= configured_max_concurrency
```

At all times.

## 9.3 No capacity leak

After all requests complete, cancel, or time out:

```text
active_requests == 0
queued_requests == 0
```

## 9.4 Hierarchical quotas

A request is admitted only if both layers allow it:

```text
provider_policy_allows(request)
AND
tenant_policy_allows(request)
```

One tenant's allowance must not imply unlimited provider-wide capacity.

## 9.5 Budget safety

Within the internal alpha accounting model:

```text
settled_amount + active_reserved_amount <= configured_budget
```

This must remain true under concurrent reservation attempts.

## 9.6 Idempotent reservation

The same idempotency key and same request fingerprint return the same reservation result.

The same idempotency key with a different fingerprint returns a conflict.

## 9.7 Idempotent settlement

Repeated settlement cannot charge twice.

## 9.8 Cancellation cleanup

Cancellation before billable dispatch must:

- Remove the queued work item.
- Release quota reservations where policy requires.
- Release monetary reservation.
- Release active capacity if already granted.
- Close the upstream stream if already opened.

## 9.9 Honest actual cost

If:

```text
actual_cost > reserved_cost
```

the system must:

- Record the actual cost.
- Mark the reservation as `OVERRUN`.
- Increment an overrun metric.
- Emit a high-severity log.
- Preserve an auditable record.
- Never silently replace actual cost with reserved cost.

## 9.10 Bounded request support

The alpha may reject request shapes whose cost cannot be conservatively bounded.

Examples that may be rejected in `v0.1.0-alpha`:

- Multimodal payloads.
- Arbitrary tool-call payloads.
- Unsupported models.
- Missing maximum output-token bounds.
- Unknown provider pricing.

A typed rejection is better than dishonest cost estimation.

---

# 10. Failure semantics

Use typed internal errors and map them deliberately to HTTP responses.

Minimum error taxonomy:

| Failure | Suggested status | Retryable? |
|---|---:|---|
| Invalid request | 400 | No |
| Unsupported request shape | 422 | No |
| Unknown tenant | 401 or 403 | No |
| Tenant RPM exhausted | 429 | Yes |
| Tenant TPM exhausted | 429 | Yes |
| Provider RPM exhausted | 429 | Yes |
| Provider TPM exhausted | 429 | Yes |
| Queue full | 503 | Yes |
| Queue deadline exceeded | 504 or 503 | Maybe |
| Internal budget exhausted | 402 or 429 | Later |
| Upstream timeout | 504 | Yes |
| Upstream rate-limited | 429 | Yes |
| Upstream unavailable | 502 or 503 | Yes |
| Client cancelled | client disconnect | No response |
| Stream failed before first byte | mapped upstream error | Depends |
| Stream failed after partial output | terminate stream and log ambiguous usage | Client decides |
| Reservation conflict | 409 | No |
| Internal invariant violation | 500 | No |

Document exact choices in `docs/failure-semantics.md`.

Do not turn all failures into HTTP 500.

---

# 11. Four-day implementation plan

# Day 1 — Transport correctness

## Goal

Build a transparent, cancellation-aware OpenAI-compatible proxy against a fake provider.

## Learn

- FastAPI lifespan.
- Dependency injection.
- HTTPX async client.
- `StreamingResponse`.
- SSE framing.
- Async generators.
- Timeouts.
- `asyncio.CancelledError`.
- Resource cleanup with `async with` and `finally`.

## Build order

1. Create `pyproject.toml`.
2. Create strict Pydantic configuration.
3. Create application lifespan that owns one HTTPX client.
4. Build a fake provider with configurable:
   - Fixed delay.
   - Time to first token.
   - Token streaming interval.
   - 429 response.
   - 500 response.
   - Connection reset.
   - Malformed SSE.
5. Define the backend protocol.
6. Implement normal JSON forwarding.
7. Implement SSE streaming forwarding.
8. Propagate request cancellation.
9. Close upstream responses on all paths.
10. Add health and readiness endpoints.

## Required Day 1 integration tests

- Normal non-streaming request succeeds.
- Streaming response preserves event order.
- Upstream timeout produces a typed gateway response.
- Provider 429 is classified correctly.
- Provider 500 is classified correctly.
- Client cancellation closes the upstream request.
- Malformed SSE does not crash the process.
- Application shutdown closes the HTTPX client.

## Day 1 stop gate

Do not begin admission control until all Day 1 integration tests pass.

The user must be able to explain:

```text
client
→ FastAPI handler
→ request normalization
→ backend adapter
→ HTTPX upstream stream
→ async iterator
→ StreamingResponse
→ cancellation
→ upstream close
```

---

# Day 2 — Admission control and quotas

## Goal

Protect the upstream from overload while keeping memory and concurrency bounded.

## Learn

- `asyncio.Queue` limitations.
- Why a custom work-item state machine may be needed.
- `asyncio.Condition`.
- Semaphores.
- Futures.
- Cancellation races.
- Monotonic clocks.
- Token-bucket rate limiting.
- Hierarchical policy checks.
- Graceful shutdown.

## Build order

1. Define `WorkItem`.
2. Define its state transitions.
3. Implement bounded FIFO queue.
4. Implement cancellation-safe enqueue.
5. Implement queue deadlines.
6. Implement admission lease.
7. Implement fixed active-concurrency accounting.
8. Test timeout-versus-dispatch races.
9. Implement token bucket with monotonic time.
10. Implement provider-wide RPM bucket.
11. Implement provider-wide estimated-TPM bucket.
12. Implement per-tenant RPM buckets.
13. Implement per-tenant estimated-TPM buckets.
14. Add static tenant policies.
15. Add `Retry-After`.
16. Implement graceful shutdown and draining policy.

## Atomic quota-check rule

Do not independently consume provider and tenant buckets and then discover that the second layer failed.

Use one of these designs:

- Compute both decisions under one manager lock, then commit both.
- Add reservation/rollback semantics to token buckets.

The user must understand the chosen design.

## Required Day 2 tests

- Queue never exceeds its bound.
- Active requests never exceed concurrency.
- Queue-full request is rejected immediately.
- Queue deadline removes the work item.
- Client cancellation removes the work item.
- Cancellation racing with dispatch leaks no lease.
- Double lease release does not corrupt capacity.
- Tenant RPM is enforced.
- Tenant TPM is enforced.
- Provider RPM is enforced across several tenants.
- Provider TPM is enforced across several tenants.
- Failed hierarchical admission does not partially consume capacity.
- Graceful shutdown rejects new work and drains or cancels existing work according to policy.

## Day 2 stop gate

After the stress test finishes:

```text
queued == 0
active == 0
```

No pending tasks. No leaked futures. No unhandled exceptions.

Run:

```bash
pytest -q tests/unit tests/integration tests/concurrency
```

---

# Day 3 — Monetary budgets and real backends

## Goal

Prevent concurrent internal budget overspend and preserve an auditable request lifecycle.

## Learn

- Integer money representation.
- Why floating-point money is unsafe.
- SQLite transactions.
- Idempotency.
- Reservation and settlement.
- Dispatch boundary.
- Crash recovery.
- Cancellation while a thread-backed database call is running.
- Actual-versus-estimated usage.
- Conservative failure handling.

## Money representation

Use integer micro-dollars or another documented fixed integer unit.

Never use binary floating point for ledger state.

## Required SQLite rule

Do not expose one SQLite connection to concurrent `asyncio.to_thread` calls protected only by an async lock.

Cancellation can release the coroutine's async lock before the worker thread has actually stopped.

Choose a cancellation-safe serialized design, such as:

- A dedicated database worker thread with a command queue and one owned SQLite connection.
- A synchronous repository called through one serialized executor whose task completion is shielded and awaited before ownership is released.

The database connection must have exactly one concurrency owner.

## Build order

1. Define ledger schema.
2. Define reservation states.
3. Create a dedicated serialized database execution path.
4. Implement budget creation.
5. Implement atomic reservation.
6. Implement request fingerprinting.
7. Implement idempotency conflict detection.
8. Implement `RESERVED → DISPATCHED`.
9. Define the billable dispatch boundary.
10. Implement release before dispatch.
11. Implement settlement.
12. Implement repeated-settlement safety.
13. Implement reservation overrun.
14. Implement stale reservation recovery.
15. Implement local backend adapter.
16. Implement OpenAI adapter.
17. Implement configurable pricing catalogue.
18. Request streaming usage metadata when supported.
19. Restrict unsupported request shapes.
20. Add live-provider smoke tests behind an explicit environment flag.

## Required Day 3 concurrency proof

Configure:

```text
budget = 10_000 micro-dollars
reservation = 3_000 micro-dollars
attempts = 100 concurrent requests
```

Expected:

```text
exactly 3 reservations succeed
97 fail
active_reserved = 9_000
settled = 0
budget invariant holds
```

Then settle and release selected reservations and prove the totals remain correct.

## Required Day 3 tests

- Concurrent reservation cannot overspend.
- Duplicate reservation returns the original result.
- Same key with different fingerprint returns conflict.
- Repeated settlement charges once.
- Release before dispatch restores available budget.
- Cancellation during reservation cannot corrupt the SQLite connection.
- Restart preserves settled and reserved totals.
- Stale non-dispatched reservations recover according to policy.
- `actual_cost > reserved_cost` records `OVERRUN`.
- Unknown pricing rejects the request.
- Unsupported multimodal/tool payload rejects the request.
- Local backend uses the same gateway lifecycle.
- Real OpenAI smoke test is skipped unless explicitly enabled.

## Day 3 stop gate

The user must be able to explain:

```text
estimate
→ reserve
→ queue
→ grant
→ mark dispatched
→ send upstream
→ receive usage
→ settle or record overrun
```

and every cancellation branch.

---

# Day 4 — Evidence, operations, and release

## Goal

Turn working code into a defensible engineering artifact.

## Build

1. Structured lifecycle logs.
2. Prometheus metrics.
3. Load generator.
4. Fault-injection scenarios.
5. Reproducible experiment scripts.
6. Dockerfile.
7. Docker Compose for gateway plus fake provider.
8. CI.
9. README.
10. Architecture document.
11. Failure-semantics document.
12. Threat model.
13. Benchmark methodology.
14. Runbook.
15. Roadmap.
16. Demo script.
17. `v0.1.0-alpha` tag.

## Required metrics

At minimum:

- Requests received.
- Requests admitted.
- Requests queued.
- Requests rejected by reason.
- Active requests.
- Queue depth.
- Queue wait duration.
- Upstream duration.
- Time to first token where measurable.
- Stream duration.
- Input tokens.
- Output tokens.
- Estimated cost.
- Actual cost.
- Reserved budget.
- Settled budget.
- Reservation overruns.
- Provider 429 count.
- Provider 5xx count.
- Client cancellations.

Avoid unbounded metric labels.

Do not use raw request IDs or user IDs as Prometheus labels.

## Required experiments

### Experiment A — Uncontrolled versus bounded

Compare:

- Direct forwarding.
- Fixed concurrency with bounded queue.

Measure:

- Throughput.
- p50 latency.
- p95 latency.
- p99 latency.
- Queue wait.
- Error rate.
- Memory.
- Upstream active requests.

### Experiment B — Tenant isolation

Generate:

- One noisy tenant.
- One normal tenant.

Measure:

- Per-tenant admitted requests.
- Per-tenant rejected requests.
- Per-tenant latency.
- Provider-wide capacity use.

### Experiment C — Budget overspend prevention

Generate simultaneous requests against a tiny artificial internal budget.

Measure:

- Reservation attempts.
- Successful reservations.
- Rejections.
- Active reserved amount.
- Settled amount.
- Overrun count.
- Maximum internal overshoot.

Expected internal overshoot:

```text
0
```

## Day 4 release gate

Release only when:

- Unit tests pass.
- Integration tests pass.
- Concurrency tests pass repeatedly.
- Docker smoke test passes.
- CI passes.
- Three experiments are reproducible.
- Results are saved in the repository.
- README claims match actual evidence.
- Known limitations are explicit.
- No secret or real API key is committed.

---

# 12. Testing strategy

Use four test classes.

## Unit tests

For:

- Token estimation.
- Token buckets.
- Pricing.
- State transitions.
- Error mapping.
- Request fingerprinting.
- Cost arithmetic.

## Integration tests

For:

- Gateway plus fake provider.
- Non-streaming proxy.
- Streaming proxy.
- Timeout.
- Cancellation.
- Provider failures.
- SQLite persistence.
- Startup and shutdown.

## Concurrency tests

For:

- Queue cancellation race.
- Dispatch-timeout race.
- Capacity leaks.
- Quota hierarchy.
- Concurrent reservation.
- Duplicate settlement.
- Cancellation during database operation.

## Experiment tests

For:

- Reproducible workload scenarios.
- Metrics existence.
- Output schema.
- Comparison reports.

Avoid `sleep()` as the main synchronization mechanism in tests.

Prefer:

- Events.
- Barriers.
- Controllable clocks.
- Explicit provider hooks.
- Deterministic fault injection.

A race test that passes once proves little. Run important concurrency tests repeatedly.

---

# 13. Coding standards

## Python typing

- Type all public functions.
- Use `Protocol` for backend interfaces.
- Prefer dataclasses or Pydantic models for domain state.
- Avoid `Any` unless justified.
- Run a type checker if configured.

## Async rules

- Never call blocking I/O directly on the event loop.
- Every created task must have a clear owner.
- Every task must be awaited, cancelled, or tracked.
- Preserve cancellation; do not broadly swallow `CancelledError`.
- Use `finally` for resource release.
- Use monotonic time for durations and deadlines.
- Use wall-clock time only for persisted timestamps and human-readable logs.

## Error rules

- Do not use bare `except`.
- Do not convert every failure into a generic internal error.
- Preserve upstream status and body only when safe.
- Never log secrets, API keys, or full prompts by default.

## Logging rules

Every request should be reconstructable using structured events such as:

```text
request_received
quota_checked
budget_reserved
queued
admitted
provider_dispatched
first_token
stream_completed
budget_settled
request_completed
request_cancelled
request_failed
```

Include request ID and tenant ID in logs, but keep prompt content redacted.

## Configuration rules

- Fail startup on invalid configuration.
- Do not silently fall back to dangerous defaults.
- Keep pricing and provider limits configurable.
- Never hardcode current OpenAI prices or account limits as universal truth.
- Document which values are examples.

---

# 14. Security rules

The alpha must:

- Never accept or execute arbitrary source code.
- Never install user dependencies.
- Never log API keys.
- Never include real API keys in examples.
- Apply request-body size limits.
- Reject unsupported payload shapes.
- Redact prompts by default.
- Set upstream and queue deadlines.
- Avoid unbounded queues.
- Avoid unbounded metric labels.
- Use `.env.example`, never committed `.env`.
- Treat the tenant header mechanism as demo-level identity, not production authentication.

Document the trust boundary:

```text
client
→ SLOShield
→ configured upstream provider
```

SLOShield sees request metadata and payloads because it proxies them. Be explicit about this.

---

# 15. Performance and profiling

Do not optimize prematurely.

First prove correctness.

Then measure:

- Gateway-added latency.
- Scheduler overhead.
- Queue operation latency.
- SQLite operation latency.
- Memory per queued request.
- Streaming throughput.
- Event-loop lag if measurable.

Only claim an optimization after comparing before and after under the same workload.

---

# 16. Git and commit discipline

Use small, meaningful commits.

Suggested sequence:

```text
chore: initialize project and tooling
feat: add strict application configuration
feat: add fake inference provider
feat: proxy non-streaming chat requests
feat: proxy SSE streaming responses
test: cover transport failures and cancellation
feat: add bounded admission queue
feat: add cancellation-safe admission leases
feat: add hierarchical RPM and TPM quotas
test: prove queue and quota invariants
feat: add serialized SQLite budget ledger
feat: add idempotent reservation and settlement
test: prove concurrent budget safety
feat: add local and OpenAI backend adapters
feat: add lifecycle metrics and structured logs
test: add reproducible load scenarios
docs: add architecture and failure semantics
build: add container and CI release workflow
```

Do not combine all four days into one commit.

---

# 17. Interview-review loop

At the end of every chapter or major feature, ask the user to answer one or more of these aloud:

- What state exists, and who owns it?
- What makes this operation atomic?
- What happens if cancellation arrives at each await point?
- Which guarantees survive process restart?
- Which guarantees are only process-local?
- Why is the queue bounded?
- Why not use multiple Uvicorn workers?
- Why is a semaphore alone insufficient?
- Why do we need provider-wide and tenant-wide quotas?
- How can partial quota consumption occur?
- Why reserve money before dispatch?
- What is the billable dispatch boundary?
- Why are monetary values integers?
- What happens if actual cost exceeds reserved cost?
- What does idempotency protect against?
- Why is partial streaming failure ambiguous?
- Which metrics diagnose overload?
- What would change with multiple gateway replicas?
- Why is this production engineering rather than an API wrapper?

Do not mark a feature complete until the user can explain it without reading the code.

---

# 18. How to use the companion reference implementation

The companion implementation is a reference, not the source of truth.

Rules:

1. Do not copy the entire reference repository.
2. First design and test the feature independently.
3. Compare only after the user's implementation works or is stuck.
4. Treat any discrepancy as a review opportunity.
5. Preserve fixes identified in the book audit:
   - Cancellation-safe database ownership.
   - Cancellation-versus-dispatch state machine.
   - Provider-wide quotas.
   - Per-tenant policy mapping.
   - Reservation-overrun handling.
   - Real HTTP-level integration tests.

Never repeat a known flaw merely because it appears in old reference code.

---

# 19. Codex response templates

## When starting a feature

Use:

```text
Feature:
Problem:
Invariant:
Design:
Files:
First failing test:
Implementation order:
Stop gate:
```

## When reviewing code

Use:

```text
What is correct:
Correctness risks:
Cancellation risks:
Concurrency risks:
Persistence risks:
Missing tests:
Smallest next patch:
Interview explanation:
```

## When a test fails

Use:

```text
Observed failure:
Expected behavior:
Likely ownership/state issue:
How to reproduce deterministically:
Minimal fix:
Regression test:
```

## At the end of a day

Use:

```text
Completed:
Tests passing:
Invariants proven:
Known limitations:
Unfinished blockers:
Commands to rerun:
What the user must explain:
Tomorrow's first failing test:
```

---

# 20. Definition of resume-worthy

The project is resume-worthy when the repository proves, rather than merely claims, that it:

- Proxies local and hosted inference.
- Handles normal and streaming requests.
- Propagates cancellation.
- Bounds queue memory.
- Bounds active concurrency.
- Enforces provider-wide quotas.
- Enforces tenant quotas.
- Prevents internal concurrent budget overspend.
- Detects reservation overruns.
- Survives restart without losing ledger state.
- Produces structured operational evidence.
- Includes reproducible experiments.
- States limitations honestly.

Suggested resume wording after these claims are true:

> Built SLOShield, a Python inference resource-governance gateway for local and hosted OpenAI-compatible backends, with streaming cancellation, bounded admission control, hierarchical RPM/TPM quotas, and an idempotent SQLite reservation-settlement ledger. Proved zero internal budget overspend under concurrent load and evaluated overload behaviour using reproducible multi-tenant fault-injection experiments.

Do not claim:

- Frontier-scale production traffic.
- Distributed correctness.
- Multi-region reliability.
- GPU scheduling inside the model server.
- Exactly-once provider billing.
- Hard control over the provider's external billing system.
- Production-ready authentication.
- General support for every OpenAI request shape.

---

# 21. Post-alpha roadmap

Only begin this section after `v0.1.0-alpha`.

## Week 2

- Deficit Round Robin.
- Fairness metrics.
- FIFO versus DRR experiments.
- Better token estimation.
- Improved per-tenant configuration.

## Week 3

- Adaptive concurrency for local GPU backends.
- Circuit breaker.
- More realistic local GPU saturation experiments.
- Provider-header-aware dynamic capacity.

## Week 4

- OpenTelemetry tracing.
- Provider usage reconciliation.
- Stronger secret handling.
- Production authentication.
- Runbook drills.
- More complete chaos testing.

## Later

- PostgreSQL.
- Multiple replicas.
- Distributed quotas.
- Global budget coordination.
- Kubernetes deployment.
- Multiple commercial providers.
- Historical analytics dashboard.

Every extension must have:

- A concrete problem.
- A baseline.
- An invariant.
- A test.
- A measured result.

---

# 22. First action

Do not generate the whole project.

Begin with:

1. Inspect the current repository.
2. Report what already exists.
3. Map existing files to Day 1 requirements.
4. Identify the first missing Day 1 integration test.
5. Add only that test.
6. Run it.
7. Implement the smallest code needed to make it pass.
8. Explain the full request lifecycle.
9. Stop for review.

The first milestone is not “repository scaffolded.”

The first milestone is:

> A non-streaming request passes through the gateway to the fake provider and back, with a real integration test proving the path.
