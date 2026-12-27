# SLOShield

SLOShield is a gateway that sits in front of an LLM server (local or hosted,
OpenAI-compatible) and decides for every request: run it now, queue it, or
reject it. It keeps three things from running away under load: how many
requests hit the model at once, how fast each tenant sends them, and how much
money they can spend.

It is a single-process alpha written to get those guarantees right and to
prove them with tests, not a production gateway.

| Test | Without the gateway's control | With it |
|---|---|---|
| 100 requests at once against a budget that covers 3 | | 3 run, 97 get a 402, budget overshoot 0 |
| 100 requests in a burst against a simulated provider that fails above 8 active calls | 86 provider failures | 0 provider failures, 20 served, 80 rejected early |
| A noisy tenant (5 requests per minute) next to a normal one (20) | | noisy 5 of 20, normal 20 of 20 |

The first and third rows go through the full HTTP path with a fake provider.
The second tests the admission controller alone. See
[where the numbers come from](#where-the-numbers-come-from).

## Quickstart

Python 3.12 or newer. No API key, no GPU, no Docker.

```
git clone https://github.com/angry-kratos/SLOshield.git
cd SLOshield
python -m venv .venv
.venv\Scripts\activate            # Linux and macOS: source .venv/bin/activate
pip install -e ".[dev]" -c constraints.txt

python -m pytest -q               # the test suite
python -m experiments.reproduce   # the table above, next to the saved results
```

To send requests through it, start the fake provider and the gateway in two
terminals, then run the demo in a third:

```
python -m uvicorn fake_provider.app:app --port 9001
python -m uvicorn sloshield.main:app --port 8080
python scripts/demo.py
```

Or with Docker: `docker compose up --build --detach`, check
`http://127.0.0.1:8080/readyz`, then run the demo. `docker compose down` keeps
the ledger volume; add `--volumes` to delete it.

## How it works

```mermaid
flowchart TD
    C[client] --> N[validate and bound the request]
    N --> Q{provider and tenant<br/>RPM and TPM quotas}
    Q -- over --> R1[429 + Retry-After]
    Q --> B{reserve the maximum cost<br/>SQLite transaction}
    B -- over budget --> R2[402]
    B --> F{bounded FIFO queue}
    F -- full or too slow --> R3[503 / 504, reservation released]
    F --> D[mark DISPATCHED in SQLite]
    D --> U[model server]
    U --> S[settle the real cost<br/>free the slot]
```

- **Budget.** The worst-case cost is reserved before the request is sent and
  replaced by the real cost afterwards. One thread owns the SQLite connection
  and each reservation is one `BEGIN IMMEDIATE` transaction, so two requests
  cannot spend the same money. If the real cost is higher than reserved, it is
  stored in full and marked `OVERRUN`.
- **Queue.** A fixed number of requests run, a fixed number wait, the rest are
  rejected at once. Queued requests have a deadline.
- **Cancellation.** If a client disconnects while queued, the request leaves
  the queue, its reservation is released and nothing is sent. If it disconnects
  mid-stream, the upstream stream is closed, the slot is freed and the
  reservation is charged in full, because the provider may have billed it.
- **Idempotency.** The same `idempotency-key` is sent upstream at most once and
  charged once. The first response is not stored, so a repeat gets a 409.
- **Restart.** Budgets and reservations survive. Unsent reservations are
  released, sent ones are charged in full.

More: [architecture](docs/architecture.md),
[request lifecycle](docs/request-lifecycle.md),
[ledger](docs/budget-ledger.md),
[failure table](docs/failure-semantics.md),
[each invariant and its test](docs/invariants.md).

## Where the numbers come from

| Result | Saved file | What it does not show |
|---|---|---|
| Budget | [`experiments/budget_overspend/http_results.json`](experiments/budget_overspend/http_results.json) | That the provider's invoice matches. The ledger only knows the prices you configure. |
| Overload | [`experiments/uncontrolled_vs_bounded/results.json`](experiments/uncontrolled_vs_bounded/results.json) | Anything about a real model or about HTTP. The provider is a 20 ms sleep, and only the admission controller runs in front of it. |
| Tenants | [`experiments/tenant_isolation/results.json`](experiments/tenant_isolation/results.json) | Fair scheduling. The queue is FIFO, so queued noisy work can still delay others. |
| Real model | [`experiments/real_local_model/results.json`](experiments/real_local_model/results.json) | Model speed. 12 requests to `gemma3:1b` in Ollama with 2 slots and 3 queue places: 5 served, 7 rejected, nothing leaked. |

The 86 failures without control depend on timing: repeated runs on a Windows 11
laptop gave between 85 and 92, and 20 to 24 requests served with control. The
0 failures with control, the 3 of 100 and
the overshoot of 0 came out the same every time, and the test suite asserts
them.

The real-model run needs [Ollama](https://ollama.com) with `gemma3:1b` pulled:
`python -m experiments.real_local_model.run`. Method:
[docs/benchmark-methodology.md](docs/benchmark-methodology.md).

## Limits

- **One process.** The queue, the active count and the quotas live in memory,
  so it must run with one Uvicorn worker. Two workers would each allow the full
  limit. More replicas need shared state, for example in Redis or PostgreSQL.
- **No authentication.** `x-tenant-id` is demo-level identity: a client can
  claim any configured tenant.
- **Text chat only.** No tools, images or other endpoints. A request must match
  the supported fields or it is rejected.
- **Token counts are estimates** (UTF-8 bytes, so usually too high). Quotas
  use them and are not refunded if the request is later rejected.
- **Idempotency keys are shared by all tenants**, and a key whose request was
  turned away by the queue (503 or 504) cannot be used again. Retry with a new
  key.
- **A request larger than a tenant's whole TPM limit** gets a 429 with
  `Retry-After`, although waiting will not help.
- **Local servers that send no usage in their streams** are charged the full
  reservation.
- **Budgets have no reset or top-up**, and changing a limit in the
  configuration stops the gateway from starting with the old ledger.

[Threat model](docs/threat-model.md) · [Runbook](docs/runbook.md) ·
[Roadmap](docs/roadmap.md) · MIT licence
