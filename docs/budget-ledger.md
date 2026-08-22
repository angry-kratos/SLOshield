# Budget ledger and dispatch contract

## Ownership and representation

One dedicated thread creates, uses, and closes the sole SQLite connection. All
coroutines submit commands through its queue. Cancellation waits for an owned
database command to finish before cleanup can transfer lifecycle ownership.

Ledger money is integer micro-dollars. Binary floating point is never used.
`budgets` owns configured/spent/reserved aggregates per tenant;
`reservations` owns operation identity, fingerprint, reserved/actual values,
state, and timestamps.

## State machine

```text
RESERVED --dispatch--> DISPATCHED --actual <= reserved--> SETTLED
    |                       |
    +--pre-dispatch fail--> RELEASED
    +--restart-----------> EXPIRED
                            |
                            +--actual > reserved-------> OVERRUN
                            +--restart/unknown usage---> SETTLED at ceiling
```

`SETTLED`, `RELEASED`, `EXPIRED`, and `OVERRUN` are terminal. Repeating the
same settlement is idempotent; supplying a different actual amount conflicts.
Only an undispatched `RESERVED` row may be released.

## Atomic reservation

The connection owner executes one `BEGIN IMMEDIATE` transaction:

1. Validate any existing idempotency key and fingerprint.
2. Read the tenant budget.
3. Require `spent + reserved + requested <= limit`.
4. Insert the reservation and increment aggregate reserved money.
5. Commit both changes, or roll both back.

The commit is the linearization point. Beginning write ownership before the
availability read prevents concurrent writers from spending the same balance.

## Billable dispatch boundary

After queue grant, SLOShield durably commits `RESERVED -> DISPATCHED`
immediately before `backend.send()`. A crash after this marker but before the
network send can conservatively over-account on recovery; reversing the order
could silently refund provider work that actually happened.

## Failure and completion policy

| Evidence | Ledger action |
|---|---|
| Queue full/deadline or pre-dispatch cancellation | `RELEASED` |
| Normal/streaming usage available | Settle calculated actual cost |
| Actual exceeds reservation | Store full actual; mark `OVERRUN` |
| Timeout, reset, 429/5xx, missing/partial usage after dispatch | Settle reserved ceiling conservatively |
| Restart finds `RESERVED` | Decrement aggregate; mark `EXPIRED` |
| Restart finds `DISPATCHED` | Settle reserved ceiling once |

An upstream error is not proof that no provider work was billable. Actual cost
is never silently clamped to the estimate.

## Idempotency guarantee

The same key, tenant, and semantic fingerprint returns the original
reservation without changing totals. A changed fingerprint returns 409. A
matching duplicate is also returned as 409 before queueing/dispatch because the
alpha has no durable response replay.

This is at-most-once gateway dispatch, not exactly-once provider effect.

## Guarantee boundary

The ledger proves zero concurrent overshoot of configured estimates with one
SQLite owner. Honest actual overruns may make spent exceed the configured
limit. Provider price mismatch, delayed usage, and invoice reconciliation are
external risks retained in the audit record and roadmap.
