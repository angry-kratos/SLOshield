# Threat model

## Scope and trust boundary

```text
untrusted client
    -> SLOShield process and SQLite ledger
    -> operator-configured upstream provider
```

The operator controls configuration, host, filesystem, container runtime, and
upstream URL. Clients control request headers and the supported textual body.
The provider is trusted to receive payloads but not to be always available,
well-formed, cheap, or accurate about timing.

## Assets

- Provider API credentials.
- Prompt and response content.
- Tenant policy and identity assertions.
- Durable budget/reservation audit rows.
- Gateway/provider availability and bounded memory/capacity.
- Integrity of request fingerprints, usage, and cost records.

## Actors and abuse cases

| Actor / failure | Abuse case | Implemented mitigation | Residual risk |
|---|---|---|---|
| Client | Forge `x-tenant-id` | Unknown tenants are rejected; static policies bound known names | Header is demo-level identity, not authentication |
| Client | Choose an internal/arbitrary upstream (SSRF) | Provider URL comes only from startup configuration; request schema has no URL | A malicious/mistaken operator URL remains trusted configuration |
| Client | Forward its credential to provider | Adapter constructs provider authorization from configuration; ingress authorization is ignored | TLS/network controls are deployment responsibilities |
| Client | Exhaust memory with bodies/queueing | Body-size limit, strict bounded schema, bounded FIFO queue, deadlines | Host/network can still be flooded before application admission |
| Client | Cause unbounded generation/cost | Required capped output tokens, known pricing/model, unsupported shapes rejected | Estimates/prices can differ from actual provider behavior; overrun is audited |
| Operator/log consumer | Leak prompts or keys | Narrow lifecycle logger accepts metadata/decisions only; tests scan captured logs | Uvicorn/proxy logging configuration must also remain content-free |
| Provider | Timeout, reset, 429/5xx, malformed/partial SSE | Typed classification, deadlines, closure, conservative settlement, fault tests | Partial output and provider billing remain ambiguous |
| Concurrent clients | Overspend internal estimate budget | One SQLite owner plus `BEGIN IMMEDIATE` atomic reservation | Honest actual overruns can exceed the estimate budget |
| Process crash | Strand active reservation | Startup expires `RESERVED` and conservatively settles `DISPATCHED` | Crash before actual usage arrives can over-account |
| Misconfiguration | Run multiple workers | Docker/Compose command and docs require one worker | Operator can still violate the contract manually |

## Secrets and data handling

Real secrets belong in runtime environment/secret injection, never `.env`
commits, examples, logs, metrics, or responses. SLOShield necessarily sees
request and response content because it proxies it; deployments must decide
whether that trust boundary is acceptable. SQLite contains request identity
metadata and monetary history, not durable response replay.

## Controls not implemented

- Production authentication or tenant authorization.
- TLS termination, mTLS, WAF, or network policy.
- A secret manager or automatic credential rotation.
- Distributed quotas/locks or multi-replica correctness.
- External invoice reconciliation.
- General multimodal/tool request support.
- Host-level resource isolation and denial-of-service protection.

These omissions block deployment for untrusted real customers without
additional controls. They are limitations, not implied features of the alpha.
