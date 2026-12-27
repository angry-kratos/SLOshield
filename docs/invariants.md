# Invariant-to-test contract

This document defines what must remain true. Day 1 through Day 4 transport,
admission, quota, persistence, budget, observability, and evidence paths have
executable coverage.

## Safety invariants

| ID | Invariant | Owner / atomicity boundary | Threatening interleaving or failure | Required proof |
|---|---|---|---|---|
| INV-01 | `queued_requests <= queue_capacity` at all times | Admission controller condition/lock | Concurrent enqueue at the final slot | `test_queue_full_rejects_without_exceeding_bound` |
| INV-02 | `active_requests <= max_concurrency` at all times | Single dispatcher and lease accounting | Several completions and grants racing | `test_active_count_never_exceeds_configured_concurrency` |
| INV-03 | After all work completes, cancels, or expires: `queued == 0` and `active == 0` | Work-item transitions and idempotent leases | Cancellation racing with dispatch or timeout | `test_cancellation_racing_with_grant_leaks_no_capacity` |
| INV-04 | Work item transitions once from `QUEUED` to `GRANTED`, `CANCELLED`, or `EXPIRED` | Admission controller condition/lock | Deadline and cancellation racing with grant | `test_work_item_leaves_the_queue_exactly_once` |
| INV-05 | A granted lease returns one capacity unit exactly once | Admission lease | Normal cleanup and cancellation both release | `test_double_lease_release_is_idempotent` |
| INV-06 | A request is quota-approved only when provider and tenant RPM/TPM layers all approve | One quota-manager lock, decide then commit | First bucket consumed before a later bucket rejects | `test_failed_hierarchical_admission_consumes_no_bucket` |
| INV-07 | One tenant's allowance cannot bypass provider-wide limits | Provider buckets shared across tenant policies | Several tenants concurrently consume quota | `test_provider_limit_is_shared_across_tenants` |
| INV-08 | At reservation commit, existing spent plus active reservations plus the new estimate cannot exceed the configured limit | `BEGIN IMMEDIATE` SQLite transaction using integer money | Concurrent reservation attempts | `test_one_hundred_concurrent_reservations_cannot_overspend` |
| INV-09 | Same idempotency key and fingerprint returns the original reservation; a different fingerprint conflicts | Unique SQLite identity plus transaction | Concurrent retries or key reuse | `test_same_key_and_fingerprint_reserve_once_under_concurrency` and `test_same_key_with_different_fingerprint_conflicts` |
| INV-10 | Repeated settlement never charges twice | Durable terminal transition | Retry after lost response | `test_settlement_is_idempotent_and_refunds_unused_reservation` |
| INV-11 | Cancellation before billable dispatch releases monetary reservation | Request lifecycle plus ledger transition | Cancellation during queue/grant/dispatch transition | `test_queued_cancellation_releases_monetary_reservation` and `test_disconnect_while_queued_is_never_dispatched` |
| INV-12 | Actual cost above reservation is stored as actual and state becomes `OVERRUN` | Ledger settlement transaction | Estimate below actual usage | `test_actual_cost_above_reservation_is_recorded_as_overrun` |
| INV-13 | Every opened upstream response/stream closes on completion, failure, timeout, or cancellation | Handler/stream iterator `finally` block | Client disconnect or partial upstream failure | `test_live_client_disconnect_closes_upstream_stream` and `test_disconnect_mid_stream_settles_budget_and_returns_capacity` |
| INV-14 | Supported non-streaming input reaches the configured provider once and its response returns through the gateway | HTTP integration boundary | Handler accidentally returns a stub or dispatches twice | Existing `test_non_streaming_request_reaches_fake_provider_and_returns_response` |
| INV-15 | Unsupported or unbounded request shapes are rejected before reservation/dispatch | Request normalization | Multimodal/tools/unknown pricing bypass estimator | `test_unsupported_shape_is_rejected_before_dispatch` |
| INV-16 | SQLite connection has exactly one concurrency owner | Dedicated worker or shielded serialized executor | Coroutine cancellation while thread continues | `test_cancellation_does_not_transfer_connection_ownership_early` |
| INV-17 | Metric labels stay bounded and state gauges return to owned totals | App registry plus admission/ledger callbacks | Cancellation, expiry, or restart skips an update | `test_prometheus_labels_are_bounded_and_never_identify_requests_or_tenants` and `test_restart_hydrates_budget_gauges_from_durable_totals` |
| INV-18 | Lifecycle logs correlate decisions without prompts or credentials | Narrow structured logger API | A raw request/header reaches logging | `test_request_emits_safe_events_and_updates_metrics` and `test_client_authorization_is_not_forwarded_and_upstream_is_configured` |
| INV-19 | Load generation has fixed workers and counts every failed attempt | Bounded queue plus worker pool | One task per request exhausts memory or one transport error aborts the run | `test_load_generator_uses_fixed_worker_bound` and `test_load_generator_counts_transport_failures_and_tenant_results` |
| INV-20 | Release container is non-root, one-worker, and uses durable ledger storage | Docker/Compose command and named volume | Multi-worker command or ephemeral database invalidates guarantees | `test_docker_image_is_non_root_and_explicitly_single_worker` plus Compose restart smoke |

## Liveness properties

Subject to quota, capacity, deadlines, and shutdown:

- A granted request eventually completes, fails, times out, or observes
  cancellation and releases transient resources.
- A queued request eventually becomes granted, cancelled, or expired.
- The dispatcher does not leave eligible FIFO work waiting while capacity is
  available.
- Shutdown rejects new work and terminates every owned task according to the
  documented drain policy.

These are bounded by explicit deadlines; the alpha does not promise that every
request is eventually admitted.

## Guarantee boundaries

### Process-local guarantees

- Queue ordering and bound.
- Active-concurrency accounting.
- Provider-wide and tenant token-bucket state.
- Dispatcher ownership and graceful draining.

These require exactly one Uvicorn worker.

### Restart-durable guarantees

- Budget limits, reservations, dispatch markers, terminal ledger records, and
  request fingerprints.
- Idempotent monetary transitions after restart.
- Auditable actual-cost overruns.

### Explicitly not guaranteed

- Globally correct quotas or scheduling across workers or replicas.
- Exactly-once upstream execution or provider billing.
- Durable replay of a previously returned provider response.
- Reconciliation with the provider's final invoice.
- Fairness beyond bounded FIFO ordering.

## Flagship Day 3 proof

Given a 10,000 micro-dollar budget, a 3,000 micro-dollar reservation size, and
100 simultaneous distinct attempts:

```text
successful new reservations = 3
rejected new reservations = 97
active reserved = 9,000 micro-dollars
settled = 0
internal overshoot = 0
```

Subsequent idempotent settlements and releases preserve aggregate consistency.
An actual usage overrun can make spent exceed the configured limit; INV-12
requires recording that external-estimate failure honestly rather than
pretending INV-08 still bounds actual provider cost.
