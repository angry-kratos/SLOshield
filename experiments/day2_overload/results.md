# Day 2 bounded-overload evidence

Command:

```powershell
.\.venv\Scripts\python.exe experiments/day2_overload/run.py
```

This is a deterministic saturation simulation for admission behavior, not a
language-model performance benchmark. The simulated provider fails calls that
observe more than eight active requests. Results recorded on 2026-08-22:

| Mode | Requests | Success | Provider failure | Early rejection | Max provider active | End active / queued | p95 request latency | p95 queue wait |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Uncontrolled | 100 | 8 | 92 | 0 | 100 | 0 / 0 | 29.99 ms | 0 ms |
| Bounded (4 active, 16 queued) | 100 | 20 | 0 | 80 | 4 | 0 / 0 | 126.28 ms | 126.45 ms |

The experiment supports a narrow claim: bounded admission converts simulated
provider saturation into explicit gateway rejection and caps provider
concurrency. It does not claim greater throughput, lower request latency,
fairness, or real-model performance. Timing values vary by host and should be
regenerated; the safety bounds and terminal zero state are asserted by code.

Static quota isolation in the same run sent 20 attempts per tenant:

| Tenant | RPM allowance | Admitted | Rejected |
|---|---:|---:|---:|
| noisy | 5 | 5 | 15 |
| normal | 20 | 20 | 0 |

This proves quota isolation only. FIFO scheduling can still let a noisy tenant
occupy queue positions; fairness scheduling is a post-alpha extension.
