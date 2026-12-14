from datetime import UTC, datetime, timedelta

from sqlalchemy import Column, Integer, MetaData, String, Table, Text

FIRST_SLOT_HOUR = 8
LAST_SLOT_HOUR = 17
SLOT_LENGTH = timedelta(hours=1)
ACTIVE_STATUSES = ("held", "confirmed")

# Fixed-width UTC text sorts and compares identically on SQLite and PostgreSQL.
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def format_ts(value: datetime) -> str:
    return value.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


metadata = MetaData()

resources = Table(
    "resources",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("kind", String(40), nullable=False),
)

reservations = Table(
    "reservations",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("resource_id", String(36), nullable=False),
    Column("slot_start", String(20), nullable=False),
    Column("slot_end", String(20), nullable=False),
    Column("customer_ref", String(64), nullable=False),
    Column("status", String(12), nullable=False),
    Column("held_until", String(20)),
    Column("version", Integer, nullable=False),
    Column("created_at", String(20), nullable=False),
)

idempotency_keys = Table(
    "idempotency_keys",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("request_hash", String(64), nullable=False),
    Column("response_json", Text, nullable=False),
    Column("status_code", Integer, nullable=False),
    Column("created_at", String(20), nullable=False),
)
