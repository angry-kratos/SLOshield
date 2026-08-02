# Request lifecycle and async ownership

## Async model

The event loop runs many request coroutines concurrently. A coroutine advances
only when awaited or scheduled, and every `await` is an interleaving point where
another task may change shared state. This is concurrency; blocking work running
simultaneously on another thread is parallelism.

Cancellation is control flow. It must propagate after cleanup and must not be
flattened into an ordinary provider error.

## Planned await-point ownership map

Exact function names will emerge during implementation. This table is the
contract that those functions must preserve.

| Phase / likely await | State or resource owned before suspension | What may interleave | Required cancellation behavior |
|---|---|---|---|
| Read request body | Client connection and bounded parser state | Client disconnect or body deadline | Stop parsing; acquire no downstream resources |
| Reserve budget | Request identity/fingerprint; ledger command in progress | Duplicate request or cancellation while database work continues | Do not allow cancellation to transfer SQLite ownership early; await/shield serialized completion, then release if not dispatched |
| Check quota | No committed partial allowance before the atomic decision | Other tenants consuming provider allowance | Commit both provider and tenant consumption or neither |
| Wait for admission grant | Monetary reservation and `QUEUED` work item | Dispatch, deadline, shutdown, or cancellation | Atomically win exactly one terminal transition; remove queued item or accept granted lease, never leak both |
| Mark dispatched | Admission lease and monetary reservation | Cancellation during durable state transition | Finish the serialized transition before deciding whether release is still legal |
| Open/send upstream request | Lease and `DISPATCHED` reservation | Timeout, connection failure, or cancellation | Close any opened response; treat post-boundary cost conservatively |
| Read normal response | Lease, upstream response, dispatched reservation | Upstream timeout/failure or client cancellation | Close upstream response and settle known usage or record ambiguity |
| Yield next SSE event | Lease, upstream stream, dispatched reservation | Client disconnect or upstream partial failure | Close stream in `finally`; never manufacture a successful terminal event |
| Settle actual usage | Lease and durable dispatched record | Duplicate settlement or cancellation during database work | Serialize and make terminal operation idempotent; record actual overrun honestly |
| Release admission lease | Lease possibly already released by a racing cleanup path | Normal exit, exception, or cancellation | Idempotent release exactly once; active count cannot become negative |

## Resource acquisition stack

The request acquires resources in this conceptual order:

```text
monetary reservation
  -> queued work-item ownership
  -> active-capacity lease
  -> dispatched monetary state
  -> upstream response or stream
```

Cleanup normally unwinds in reverse order. Monetary state is not simply
"released" after dispatch: it must be settled, marked overrun, or conservatively
recorded when usage is ambiguous.

## Cancellation branches

### Before queueing

If cancellation arrives before a budget reservation exists, no persistent or
capacity state needs release. If it races with a serialized reservation command,
the command must finish under its database owner before compensating release.

### While queued

The work item can move from `QUEUED` to exactly one of `GRANTED`, `CANCELLED`, or
`EXPIRED`. Cancellation and dispatch must coordinate under the admission
controller's state lock/condition. A cancelled queued request releases its
undispatched monetary reservation.

### After grant but before billable dispatch

Cancellation must release the granted lease and undispatched monetary
reservation. Double cleanup must be harmless.

### After billable dispatch

Cancellation must close the upstream response or stream and release the active
lease. It must not assume zero provider cost. Known usage is settled; unknown
usage is recorded conservatively and made observable.

### During streaming

The response body outlives the FastAPI handler's initial return. Therefore the
streaming iterator owns the upstream stream, active lease, and final settlement
path until iteration completes or is cancelled.

## Task ownership

The admission dispatcher is a long-lived application task because useful work
must progress independently of any individual waiting request. Application
lifespan owns it and must signal shutdown, await draining policy, and then await
or cancel it deliberately.

Internal request stages remain ordinary awaited calls. Creating a task for every
stage would split cancellation and resource ownership without adding useful
independence.

Every task created by the alpha must be awaited, cancelled and awaited, or
tracked by a clearly documented owner.

## Blocking database work

SQLite operations cannot block the event-loop thread. A naive
`asyncio.to_thread` call protected only by an async lock is unsafe: cancellation
may release the coroutine's lock while its worker thread still uses the shared
connection.

Day 3 must give the SQLite connection exactly one concurrency owner, such as a
dedicated worker thread and command queue, or a serialized executor whose work
is shielded and awaited before ownership is released.
