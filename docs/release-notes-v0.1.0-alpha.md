# SLOShield v0.1.0-alpha

This is the first evidence-backed single-process alpha of SLOShield.

## Included

- Cancellation-aware buffered and SSE proxying to fake, local
  OpenAI-compatible, and hosted OpenAI-compatible providers.
- Bounded FIFO admission, fixed concurrency, queue deadlines, graceful drain,
  and atomic provider/tenant RPM and estimated-TPM quotas.
- Dedicated-owner SQLite ledger with integer money, atomic/idempotent
  reservation, durable dispatch, settlement/release/recovery, and overrun
  auditing.
- Structured lifecycle logs, Prometheus metrics, fault injection, bounded load
  generation, three saved experiments, Docker Compose, and CI.

## Evidence

- 156 deterministic tests pass; three opt-in live-provider tests skip by
  default.
- Release-candidate image runs non-root with one worker.
- Compose request, metrics, and ledger persistence across restart pass.
- Saved experiments demonstrate bounded simulated overload, configured quota
  isolation, and zero internal reservation overshoot at the HTTP boundary.

## Known limitations

This release has demo tenant identity, FIFO rather than fair scheduling,
process-local queue/quota state, one gateway worker, no durable response replay,
and no provider invoice reconciliation. It does not claim distributed
correctness, production authentication, exactly-once provider effects, or
general OpenAI request-shape support.
