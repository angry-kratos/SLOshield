# Alpha runbook

## Supported deployment

One gateway process, one Uvicorn worker, one SQLite database path, and one
operator-configured upstream. Multiple workers/replicas violate the quota and
admission consistency model even if they share SQLite.

## Start and verify

```powershell
docker compose up --build --detach
curl.exe http://127.0.0.1:8080/healthz
curl.exe http://127.0.0.1:8080/readyz
curl.exe http://127.0.0.1:8080/metrics
docker compose ps
```

`healthz` proves the HTTP process is alive. `readyz` proves lifespan-owned
services initialized and admission is ready. Neither proves the upstream can
complete a request; use the fake request in `scripts/demo.py` for that.

## Configuration safety

- Keep `--workers 1`.
- Mount `SLOSHIELD_DATABASE_PATH` on durable writable storage.
- Set explicit provider URL, timeout, RPM/TPM, model pricing, tenant budgets,
  body limit, queue size, concurrency, and queue deadline.
- Inject hosted provider keys at runtime; never commit `.env`.
- Treat `x-tenant-id` as a demo mechanism only.
- Back up the SQLite database only with a SQLite-aware snapshot/backup method;
  copying a live database and WAL independently can be inconsistent.

## Operational questions and signals

| Symptom | Inspect | Likely interpretation / response |
|---|---|---|
| 503 `queue_full` rising | queue depth, active, queue wait, upstream duration | Sustained overload; reduce arrivals, increase upstream capacity only after measurement, or adjust bounded policy consciously |
| 504 queue deadline | queue wait histogram and upstream latency | Accepted waiting time exceeds policy; do not merely enlarge an unbounded latency debt |
| Tenant/provider 429 | rejection reason and configured buckets | Policy exhausted; use `Retry-After`, verify limits and tenant identity |
| Provider 429/5xx | provider counters and upstream duration | Upstream-side constraint/failure; gateway performs no automatic retry |
| Reserved budget nonzero after quiet period | ledger rows, active/queue gauges, startup recovery log | Active work, shutdown ambiguity, or bug; do not manually edit rows |
| Reservation overrun | overrun counter plus error lifecycle event | Estimate/pricing mismatch; audit stored actual and update policy/catalogue |
| Partial stream errors | `stream_error`, stream duration, cancellation count | Headers were already committed; client received ambiguous partial output |
| Readiness 503 | container logs and SQLite/provider configuration | Lifespan startup failed or service is draining |

Prometheus labels intentionally exclude request and tenant IDs. Correlate one
request through JSON logs using `request_id` and `tenant_id`; do not put these
values into metric labels.

## Shutdown and restart

```powershell
docker compose down
```

Shutdown rejects new admission, cancels queued work, and waits a bounded grace
period for active leases. The named volume survives `down`. At restart,
persisted `RESERVED` rows become `EXPIRED`; `DISPATCHED` rows settle
conservatively because provider billing is ambiguous.

`docker compose down --volumes` permanently deletes the demo ledger volume and
must only be used intentionally.

## Incident evidence

Capture configuration with secrets redacted, commit/tag, container image ID,
gateway/fake-provider logs, `/metrics`, status counts, and relevant reservation
rows/totals. Never attach raw prompts or API keys to routine incident reports.
