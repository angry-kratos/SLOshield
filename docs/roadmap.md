# Post-alpha roadmap

The tagged alpha is the baseline. Roadmap work starts only after its evidence
remains green and receives separate tests/experiments.

## Week 2: fairness and estimation

- Deficit Round Robin with aging and cost-aware quanta.
- FIFO-versus-DRR fairness experiment and starvation analysis.
- Better tokenizer-aware conservative estimates and tenant configuration.

Post-alpha extension. Not required for `v0.1.0-alpha`.

## Week 3: provider protection

- Fixed-versus-adaptive concurrency experiment against one pinned local model.
- Circuit breaker, jittered retry policy, and explicit retry budget.
- Provider-header-aware capacity signals.

Post-alpha extension. Not required for `v0.1.0-alpha`.

## Week 4: tracing and reconciliation

- OpenTelemetry spans for ingress, policy, reservation, queue, provider,
  streaming, and settlement, followed by local collector infrastructure.
- Delayed provider usage/invoice import and conservative reconciliation.
- Durable idempotent response replay with retention policy.

Post-alpha extension. Not required for `v0.1.0-alpha`.

## Platform extensions

- Multiple replicas with distributed queue/quota/lease coordination.
- PostgreSQL or another deliberate distributed ledger design.
- Kubernetes deployment only after the consistency model supports replicas.
- An operator dashboard only after metric semantics and user needs are stable.
- Production tenant authentication/authorization, TLS, and secret manager.

Post-alpha extension. Not required for `v0.1.0-alpha`.

Kubernetes, a dashboard, and OpenTelemetry collector infrastructure are not
present in the alpha repository. Adding manifests or UI placeholders earlier
would be architecture theatre, not correctness.
