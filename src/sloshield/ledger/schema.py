SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS budgets (
    tenant_id TEXT PRIMARY KEY,
    limit_microusd INTEGER NOT NULL CHECK(limit_microusd >= 0),
    spent_microusd INTEGER NOT NULL DEFAULT 0 CHECK(spent_microusd >= 0),
    reserved_microusd INTEGER NOT NULL DEFAULT 0 CHECK(reserved_microusd >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
    idempotency_key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    reserved_microusd INTEGER NOT NULL CHECK(reserved_microusd >= 0),
    actual_microusd INTEGER CHECK(actual_microusd IS NULL OR actual_microusd >= 0),
    status TEXT NOT NULL CHECK(status IN (
        'reserved', 'dispatched', 'settled', 'released', 'expired', 'overrun'
    )),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id) REFERENCES budgets(tenant_id)
);

CREATE INDEX IF NOT EXISTS idx_reservations_tenant_status
ON reservations(tenant_id, status);
"""

