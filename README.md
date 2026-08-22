# SLOShield

SLOShield is a single-process Python resource-governance gateway for AI
inference. It protects local and hosted OpenAI-compatible backends with bounded
admission, provider-wide and tenant quotas, cancellation-safe streaming, and a
transactional SQLite reservation/settlement ledger.

The alpha thesis is narrow: every supported request receives an explicit
admit, bounded-queue, early-reject, cancellation-cleanup, and usage-settlement
decision before scarce inference resources are allowed to drift out of control.

## Five-minute fake-provider demo

Requirements: Docker with Compose. No API key or paid provider is used.

```powershell
git clone https://github.com/angry-kratos/SLOshield.git
cd SLOshield
docker compose up --build --detach
curl.exe http://127.0.0.1:8080/readyz
python scripts/demo.py
```

Expected readiness is `{"status":"ready"}`. The demo sends buffered and
streaming requests through the gateway, closes a stream early, checks metrics,
and prints the three saved experiment claims. Stop services without deleting
the durable ledger volume:

```powershell
docker compose down
```

Use `docker compose down --volumes` only when intentionally deleting demo
ledger data.

## Architecture and ownership

```text
client
  -> bounded request normalization
  -> atomic provider + tenant quota decision       (process memory)
  -> atomic monetary reservation                   (SQLite)
  -> bounded FIFO queue -> admission lease         (process memory)
  -> durable DISPATCHED marker                     (SQLite)
  -> configured local/OpenAI-compatible adapter
  -> buffered JSON or cancellation-aware SSE
  -> actual, conservative, or OVERRUN settlement   (SQLite)
```

SLOShield `v0.1.0-alpha` provides single-process scheduling and admission
control. It runs exactly one Uvicorn worker because the queue, dispatcher,
active counter, and token buckets have one process-local owner. SQLite budget
state survives restart. Multiple workers or replicas require distributed
coordination and are outside the alpha consistency model.

Read [architecture](docs/architecture.md), [request ownership](docs/request-lifecycle.md),
[ledger semantics](docs/budget-ledger.md), and the [invariant map](docs/invariants.md).

## Implemented and tested

- OpenAI-compatible `/v1/chat/completions` ingress and fake provider.
- Fake, local OpenAI-compatible, and hosted OpenAI backend profiles.
- Buffered JSON and SSE relay, usage capture, timeout/error classification,
  client cancellation, and upstream closure.
- Bounded FIFO queue, queue deadlines, fixed concurrency, graceful draining,
  and cancellation-versus-grant race handling.
- Atomic provider-wide and per-tenant RPM/estimated-TPM decisions with bounded
  `Retry-After`.
- Integer micro-dollar SQLite budget reservation, idempotency conflict
  detection, billable dispatch marker, release, settlement, restart recovery,
  and honest `OVERRUN` records.
- Safe JSON lifecycle logs and low-cardinality Prometheus metrics at `/metrics`.
- Bounded load generator, deterministic fault injection, three saved
  experiments, non-root Docker image, Compose demo, and CI.

The deterministic suite currently contains 157 passing tests; four real
provider smoke cases are skipped unless explicitly enabled. CI repeats the
entire default suite and builds the image without provider credentials.

## Measured evidence

Results are versioned raw JSON, not screenshots. Timing and memory values are
host-specific; safety bounds and terminal state are asserted by tests.

| Experiment | Saved result | Observed result on recorded host | Defensible claim |
|---|---|---|---|
| Uncontrolled vs bounded | [`experiments/uncontrolled_vs_bounded/results.json`](experiments/uncontrolled_vs_bounded/results.json) | Uncontrolled: max 88 provider calls, 86 injected failures. Bounded: max 4 active/16 queued, 80 early rejections, zero provider failures, zero terminal leaks. | Bounded admission converts this simulated saturation into explicit rejection and caps concurrency/memory debt. It is not a model benchmark. |
| Tenant isolation | [`experiments/tenant_isolation/results.json`](experiments/tenant_isolation/results.json) | Noisy: 5 admitted/15 typed 429. Normal: 20 admitted/0 rejected. | Static quotas isolate configured rates. FIFO is not scheduling fairness or starvation freedom. |
| Budget overspend | [`experiments/budget_overspend/http_results.json`](experiments/budget_overspend/http_results.json) | 100 simultaneous HTTP attempts: 3 admitted, 97 budget-rejected, 6,750 micro-USD settled, zero reserved/active/queued, maximum internal overshoot 0. | Atomic gateway-internal reservations prevent concurrent estimate overshoot. This does not control the provider invoice. |
| Real local model capacity | [`experiments/real_local_model/results.json`](experiments/real_local_model/results.json) | Ollama `gemma3:1b` on an RTX 4050: 12 synchronized arrivals, peak 2 active/3 queued, 5 admitted/7 queue-full, zero terminal leaks; SSE completed. | The same admission and transport lifecycle bounds one real local-model run. Timing is host-specific and is not a general GPU benchmark. |

Reproduce:

```powershell
python -m experiments.uncontrolled_vs_bounded.run
python -m experiments.tenant_isolation.run
python -m experiments.budget_overspend.http_run
```

The optional real-model experiment requires a running Ollama server with
`gemma3:1b` already pulled:

```powershell
$env:SLOSHIELD_RUN_LOCAL_MODEL='1'
$env:SLOSHIELD_LOCAL_MODEL_BASE_URL='http://127.0.0.1:11434'
$env:SLOSHIELD_LOCAL_MODEL_NAME='gemma3:1b'
python -m pytest -q tests/integration/test_live_provider_smoke.py -k local
python -m experiments.real_local_model.run
```

Method and confounders are documented in
[docs/benchmark-methodology.md](docs/benchmark-methodology.md).

## Native development

Python 3.12 or newer is required.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m compileall -q src fake_provider loadgen experiments
```

Copy `.env.example` to an untracked `.env` only for local configuration. Prices
and limits are operator-supplied examples, never universal provider facts.

## Trust boundary and security limitations

```text
untrusted client -> SLOShield -> operator-configured upstream provider
```

SLOShield sees proxied prompts and responses. It limits body size, restricts the
supported request shape, never accepts a client-selected upstream, does not
forward client authorization, omits prompts/secrets from lifecycle logs, and
avoids request/tenant identifiers in metric labels.

The `x-tenant-id` header is demo-level identity, not authentication. The alpha
does not provide TLS termination, production authentication/authorization,
secret-manager integration, distributed denial-of-service protection, or
provider invoice reconciliation. Network placement and provider URL remain
operator trust decisions. See [docs/threat-model.md](docs/threat-model.md) and
[docs/runbook.md](docs/runbook.md).

## Failure and idempotency semantics

The [failure table](docs/failure-semantics.md) maps each trigger to HTTP
behavior, retryability, ledger action, lease action, and observable signal.
After streaming headers are committed, a later failure terminates the stream;
it cannot manufacture a replacement JSON status.

Idempotency gives at-most-once gateway dispatch for one key/fingerprint.
Matching duplicates are not redispatched, but the alpha does not persist the
provider response for replay and cannot promise exactly-once external effects.

## Scope and roadmap

No distributed scheduler, multiple gateway replicas, Kubernetes, dashboard,
production auth, Redis/PostgreSQL, adaptive concurrency, DRR, or OpenTelemetry
collector is implemented in this release. These are separated in
[docs/roadmap.md](docs/roadmap.md).

Operational procedures live in [docs/runbook.md](docs/runbook.md). The release
is an evidence-backed engineering alpha, not a claim of real-customer readiness.

## Resume wording after the release tag

> Built SLOShield, a Python inference resource-governance gateway for local and
> hosted OpenAI-compatible backends, with streaming cancellation, bounded
> admission control, hierarchical RPM/TPM quotas, and an idempotent SQLite
> reservation-settlement ledger. Proved zero internal budget overspend under
> concurrent load and evaluated overload behavior using reproducible
> multi-tenant fault-injection experiments.
