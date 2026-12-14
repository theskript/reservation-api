from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, text

NOW = datetime(2030, 6, 3, 9, 30, tzinfo=UTC)
DAY = "2030-06-03"
NEXT_DAY = "2030-06-04"
HOLD = timedelta(minutes=10)
HELD_UNTIL = NOW + HOLD

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
OPENAPI_FILE = ROOT / "openapi.json"

POSTGRES_URL = os.environ.get("TEST_DATABASE_URL", "")
HAS_POSTGRES = POSTGRES_URL.startswith(("postgresql", "postgres"))
BACKENDS = ["sqlite", "postgres"] if HAS_POSTGRES else ["sqlite"]


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def now(self) -> datetime:
        return self.current

    def set(self, value: datetime) -> None:
        self.current = value

    def advance(self, **delta: int) -> None:
        self.current += timedelta(**delta)


def slot(hour: int, day: str = DAY) -> str:
    return f"{day}T{hour:02d}:00:00Z"


def body(hour: int = 14, *, resource_id: str = "room-a", customer_ref: str = "cust-0001", day: str = DAY) -> dict:
    return {"resource_id": resource_id, "slot_start": slot(hour, day), "customer_ref": customer_ref}


def new_key() -> str:
    return uuid.uuid4().hex[:16]


def raw_create(client, payload: dict, key: str | None = None):
    return client.post("/reservations", json=payload, headers={"Idempotency-Key": key or new_key()})


def create(client, hour: int = 14, *, key: str | None = None, **overrides):
    return raw_create(client, body(hour, **overrides), key)


def confirm(client, reservation_id: str, version: int | str):
    return client.post(f"/reservations/{reservation_id}/confirm", headers={"If-Match": str(version)})


def cancel(client, reservation_id: str):
    return client.post(f"/reservations/{reservation_id}/cancel")


def availability(client, resource_id: str = "room-a", day: str = DAY):
    return client.get(f"/resources/{resource_id}/availability", params={"date": day})


def slot_status(client, hour: int, resource_id: str = "room-a", day: str = DAY) -> str:
    slots = availability(client, resource_id, day).json()["slots"]
    return next(item["status"] for item in slots if item["start"] == slot(hour, day))


def scalar(engine: Engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()
