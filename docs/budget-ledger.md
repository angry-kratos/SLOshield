# Budget ledger and dispatch contract

## Owned state

One dedicated thread creates, uses, and closes the sole SQLite connection. All
coroutines submit commands through a queue. No request coroutine or generic
thread-pool task touches the connection directly. Cancellation waits until the
owned database command finishes; repeated cancellation cannot transfer
connection ownership or terminate the worker.

SQLite stores integer micro-dollars. Binary floating point is never used for
budget state.

## Schema

`budgets` stores one configured limit and aggregate `spent_microusd` and
`reserved_microusd` values per tenant. `reservations` stores the idempotency
key, tenant, semantic request fingerprint, reserved and actual amounts,
explicit state, and timestamps. The foreign key and tenant/state index make
ownership and recovery queries explicit.

Budgets and reservations are separate because one budget owns many concurrent
operations. The aggregate reserved value makes availability a constant-time
transactional check rather than a repeated sum over rows.

## State machine

```text
RESERVED ──dispatch──> DISPATCHED ──actual <= reserved──> SETTLED
    │                       │
    ├──pre-dispatch fail──> RELEASED
    ├──restart────────────> EXPIRED
    │                       │
    │                       ├──actual > reserved────────> OVERRUN
    │                       └──restart/unknown usage────> SETTLED at ceiling
```

`SETTLED`, `RELEASED`, `EXPIRED`, and `OVERRUN` are terminal. Repeating the
same terminal settlement is idempotent; supplying a different actual amount is
a state error. Only `RESERVED` may be released.

## Atomic reservation

The reservation command executes:

1. `BEGIN IMMEDIATE`.
2. Read and validate any existing idempotency key.
3. Read the tenant budget.
4. Require `spent + reserved + requested <= limit`.
5. Insert the reservation and increment the aggregate reserved amount.
6. Commit, or roll back both changes.

The transaction commit is the externally visible linearization point. SQLite
write ownership begins before the availability read, so two writers cannot
both reserve the same remaining balance.

## Billable dispatch boundary

After queue grant, SLOShield durably commits `RESERVED -> DISPATCHED`
immediately before calling `backend.send()`. This ordering prevents a real
provider call from occurring while the durable row still looks safely
refundable.

A crash after the dispatch marker but before the network send can over-account
the internal budget during recovery. That conservative false positive is safer
than silently refunding work the provider may have accepted.

## Completion and failure policy

| Evidence | Ledger action |
|---|---|
| Queue full, queue deadline, cancellation before dispatch | `RELEASED` |
| Normal or streaming usage available | Settle calculated actual cost |
| Actual exceeds reservation | Store full actual; mark `OVERRUN` |
| Timeout, disconnect, 429, 5xx, or missing usage after dispatch | Settle reserved ceiling conservatively |
| Restart finds `RESERVED` | Decrement aggregate and mark `EXPIRED` |
| Restart finds `DISPATCHED` | Settle reserved ceiling once |

Provider 429 or 5xx responses are not automatically refunded because receipt
of an error is not proof that no billable provider work occurred.

## Idempotency guarantee

The same idempotency key, tenant, and fingerprint returns the original
reservation result without changing totals. Reusing a key for a different
semantic request returns `409`. A matching duplicate is also returned as
`409 duplicate_request` before queueing or dispatch.

This is at-most-once gateway dispatch, not exactly-once external effect. The
alpha does not durably store and replay the original provider response. A
client that loses a successful response cannot retrieve it using the same key.

## Guarantee boundary

The ledger proves zero overshoot when reserving configured estimates with one
SQLite owner. An honest actual overrun may make recorded spent exceed the
configured limit; SLOShield stores that fact rather than clamping it. Provider
price mismatch and unobserved billing remain external risks.
