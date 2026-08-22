# Benchmark and experiment methodology

## Principle

The Day 4 experiments test governance claims, not model quality or frontier
inference performance. Hypotheses and parameters are recorded before
interpretation. Raw JSON includes commit, Python version, platform, parameters,
outcomes, and latency distributions.

## Common method

- Use Python 3.12 and the committed fake/simulated provider.
- Generate a unique idempotency key per logical request unless duplicate
  behavior is the variable under test.
- Bound the load generator with a fixed worker pool and bounded job queue.
- Count transport failures as status `0` rather than aborting the workload.
- Separate gateway queue wait metrics from client-observed end-to-end latency.
- Report p50, p95, p99, maximum latency, status counts, duration, and
  throughput where relevant. Averages are not used to hide tails.
- Assert terminal `queued == 0`, `active == 0`, and invariant-specific totals.
- Save exact output in the experiment directory.

Percentiles use the nearest-rank value over sorted samples. They describe this
finite workload, not a population confidence interval.

## Experiment A: uncontrolled versus bounded

Hypothesis: a four-active/sixteen-queued policy will keep simulated provider
concurrency below its failure threshold, converting excess work into explicit
early rejection.

The provider has fixed 20 ms service time and fails calls that observe more
than eight active requests. Both modes receive 100 arrivals with the same
arrival schedule. We record success, injected provider failures, admission
rejections, p50/p95/p99, queue wait, maximum provider activity, maximum queue
depth, throughput, and `tracemalloc` peak Python allocation.

This is a deterministic scheduler saturation model. It does not measure an
LLM, GPU memory, actual process RSS, or claim the baseline is an optimal
uncontrolled server.

## Experiment B: tenant isolation

Hypothesis: noisy tenant policy (5 RPM) rejects excess attempts while a normal
tenant policy (20 RPM) continues admitting its 20 attempts under provider
capacity.

Forty alternating HTTP requests use the full gateway/fake-provider lifecycle.
Reports remain per tenant. The result demonstrates configured rate isolation,
not priority, fair service order, or starvation freedom; FIFO positions held by
already-admitted noisy work can still delay another tenant.

## Experiment C: budget overspend

Hypothesis: 100 simultaneous HTTP attempts reserving 3,000 micro-dollars
against 10,000 allow exactly three reservations and never observe
`spent + reserved - limit > 0` inside the estimate-accounting model.

The full HTTP lifecycle, SQLite worker, queue, provider, actual settlement, and
duplicate-key rejection participate. The fake provider returns actual usage
costing 2,250 micro-dollars per admitted request. Totals are polled during the
race and queried afterward.

This proves internal reservation arithmetic and cleanup. It does not reconcile
an external invoice or guarantee estimates/prices match provider billing.

## Optional real local model capacity check

This post-release experiment sends twelve synchronized requests through the
in-process SLOShield HTTP boundary to an operator-managed Ollama server. The
recorded configuration uses `gemma3:1b`, active concurrency two, and queue
capacity three. It samples the admission controller's owner state, captures
Prometheus counters and histograms, and follows the overload burst with one SSE
request.

The runner fails if active or queued state exceeds its configured bound, if
terminal state is non-zero, if the queue-full path is not exercised, or if the
queued counter disagrees with actual successful enqueues. Provider-reported
tokens and the local GPU/model identity are saved with the result.

This is a single warm-host observation. Gateway and provider share the laptop;
arrival ordering, model residency, GPU clocks, background load, and Ollama
version are uncontrolled. It validates integration and capacity invariants,
not comparative model throughput, production sizing, or adaptive concurrency.

## Reproduction and drift

```powershell
python -m experiments.uncontrolled_vs_bounded.run
python -m experiments.tenant_isolation.run
python -m experiments.budget_overspend.http_run
python -m experiments.real_local_model.run
```

Regeneration overwrites the corresponding result JSON. Review parameter and
commit changes in the same pull request; do not compare timings across machines
as if hardware were controlled.

The generator and gateway commonly run on one laptop, competing for CPU,
memory, event-loop time, and loopback networking. Warm-up, repeated samples,
RSS/provider instrumentation, and a fixed real model are required before any
performance claim beyond these governance experiments.
