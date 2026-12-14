CREATE TABLE resources (
    id VARCHAR(36) PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    kind VARCHAR(40) NOT NULL
);

CREATE TABLE reservations (
    id VARCHAR(36) PRIMARY KEY,
    resource_id VARCHAR(36) NOT NULL REFERENCES resources (id),
    slot_start VARCHAR(20) NOT NULL,
    slot_end VARCHAR(20) NOT NULL,
    customer_ref VARCHAR(64) NOT NULL,
    status VARCHAR(12) NOT NULL CHECK (status IN ('held', 'confirmed', 'cancelled', 'expired')),
    held_until VARCHAR(20),
    version INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(20) NOT NULL
);

-- At most one live reservation per slot; cancelled and expired rows are history.
CREATE UNIQUE INDEX uq_reservations_active_slot
    ON reservations (resource_id, slot_start)
    WHERE status IN ('held', 'confirmed');

CREATE TABLE idempotency_keys (
    key VARCHAR(64) PRIMARY KEY,
    request_hash VARCHAR(64) NOT NULL,
    response_json TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    created_at VARCHAR(20) NOT NULL
);
