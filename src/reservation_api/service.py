from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Connection, Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from . import errors
from .models import (
    ACTIVE_STATUSES,
    FIRST_SLOT_HOUR,
    LAST_SLOT_HOUR,
    SLOT_LENGTH,
    format_ts,
    idempotency_keys,
    reservations,
    resources,
)
from .schemas import ReservationCreate


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def _now(clock: Clock) -> datetime:
    return clock.now().astimezone(UTC).replace(microsecond=0)


def _present(row: Mapping[str, Any], now: str) -> dict[str, Any]:
    status = row["status"]
    if status == "held" and row["held_until"] <= now:
        status = "expired"
    return {
        "id": row["id"],
        "resource_id": row["resource_id"],
        "slot_start": row["slot_start"],
        "slot_end": row["slot_end"],
        "customer_ref": row["customer_ref"],
        "status": status,
        "held_until": row["held_until"],
        "version": row["version"],
        "created_at": row["created_at"],
    }


def _fetch(conn: Connection, reservation_id: str, lock: bool = False) -> Mapping[str, Any]:
    stmt = select(reservations).where(reservations.c.id == reservation_id)
    if lock:
        stmt = stmt.with_for_update()
    row = conn.execute(stmt).mappings().first()
    if row is None:
        raise errors.NotFound("reservation not found")
    return row


def _expire_stale(conn: Connection, now: str, resource_id: str, slot_start: str) -> None:
    conn.execute(
        update(reservations)
        .where(
            reservations.c.resource_id == resource_id,
            reservations.c.slot_start == slot_start,
            reservations.c.status == "held",
            reservations.c.held_until <= now,
        )
        .values(status="expired")
    )


def _check_slot(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise errors.ValidationFailed("slot_start must include a UTC offset")
    start = value.astimezone(UTC)
    if start.minute or start.second or start.microsecond:
        raise errors.ValidationFailed("slot_start must be on the hour")
    if not FIRST_SLOT_HOUR <= start.hour <= LAST_SLOT_HOUR:
        raise errors.ValidationFailed("slot_start must be between 08:00 and 17:00 UTC")
    return start


def _request_hash(resource_id: str, slot_start: str, customer_ref: str) -> str:
    canonical = json.dumps(
        {"resource_id": resource_id, "slot_start": slot_start, "customer_ref": customer_ref},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _stored_key(conn: Connection, key: str) -> Mapping[str, Any] | None:
    return conn.execute(select(idempotency_keys).where(idempotency_keys.c.key == key)).mappings().first()


def _replay(stored: Mapping[str, Any], request_hash: str) -> dict[str, Any]:
    if stored["request_hash"] != request_hash:
        raise errors.IdempotencyConflict("the Idempotency-Key was already used with a different request body")
    return json.loads(stored["response_json"])


def list_resources(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(select(resources).order_by(resources.c.name)).mappings().all()
    return [dict(row) for row in rows]


def availability(engine: Engine, clock: Clock, resource_id: str, day: date) -> dict[str, Any]:
    now = format_ts(_now(clock))
    opening = datetime(day.year, day.month, day.day, FIRST_SLOT_HOUR, tzinfo=UTC)
    starts = [opening + timedelta(hours=i) for i in range(LAST_SLOT_HOUR - FIRST_SLOT_HOUR + 1)]
    labels = [format_ts(start) for start in starts]
    with engine.connect() as conn:
        if conn.execute(select(resources.c.id).where(resources.c.id == resource_id)).first() is None:
            raise errors.NotFound("resource not found")
        rows = conn.execute(
            select(reservations.c.slot_start, reservations.c.status, reservations.c.held_until).where(
                reservations.c.resource_id == resource_id,
                reservations.c.slot_start.in_(labels),
                reservations.c.status.in_(ACTIVE_STATUSES),
            )
        ).all()
    taken: dict[str, str] = {}
    for slot_start, status, held_until in rows:
        if status == "held" and held_until <= now:
            continue
        taken[slot_start] = status
    slots = [
        {"start": label, "end": format_ts(start + SLOT_LENGTH), "status": taken.get(label, "free")}
        for start, label in zip(starts, labels)
    ]
    return {"resource_id": resource_id, "date": day, "slots": slots}


def _create(
    conn: Connection,
    clock: Clock,
    hold_minutes: int,
    key: str,
    request_hash: str,
    payload: ReservationCreate,
    start: datetime,
) -> tuple[dict[str, Any], bool]:
    stored = _stored_key(conn, key)
    if stored is not None:
        return _replay(stored, request_hash), True
    if conn.execute(select(resources.c.id).where(resources.c.id == payload.resource_id)).first() is None:
        raise errors.NotFound("resource not found")
    now = _now(clock)
    if start <= now:
        raise errors.ValidationFailed("slot_start must be in the future")
    now_label = format_ts(now)
    slot_start = format_ts(start)
    _expire_stale(conn, now_label, payload.resource_id, slot_start)
    row = {
        "id": str(uuid.uuid4()),
        "resource_id": payload.resource_id,
        "slot_start": slot_start,
        "slot_end": format_ts(start + SLOT_LENGTH),
        "customer_ref": payload.customer_ref,
        "status": "held",
        "held_until": format_ts(now + timedelta(minutes=hold_minutes)),
        "version": 1,
        "created_at": now_label,
    }
    conn.execute(insert(reservations).values(**row))
    body = _present(row, now_label)
    conn.execute(
        insert(idempotency_keys).values(
            key=key,
            request_hash=request_hash,
            response_json=json.dumps(body),
            status_code=201,
            created_at=now_label,
        )
    )
    return body, False


def create_reservation(
    engine: Engine, clock: Clock, hold_minutes: int, key: str, payload: ReservationCreate
) -> tuple[dict[str, Any], bool]:
    start = _check_slot(payload.slot_start)
    request_hash = _request_hash(payload.resource_id, format_ts(start), payload.customer_ref)
    try:
        with engine.begin() as conn:
            return _create(conn, clock, hold_minutes, key, request_hash, payload, start)
    except IntegrityError:
        pass
    # Lost a race: either the slot went to someone else or the same key committed first.
    with engine.connect() as conn:
        stored = _stored_key(conn, key)
    if stored is None:
        raise errors.SlotTaken("the slot is already held or confirmed")
    return _replay(stored, request_hash), True


def get_reservation(engine: Engine, clock: Clock, reservation_id: str) -> dict[str, Any]:
    now = format_ts(_now(clock))
    with engine.connect() as conn:
        return _present(_fetch(conn, reservation_id), now)


def _parse_version(raw: str) -> int:
    value = raw.strip()
    if value.startswith("W/"):
        value = value[2:]
    value = value.strip('"')
    if not (value.isascii() and value.isdigit()):
        raise errors.ValidationFailed("If-Match must be the reservation version, for example 3")
    return int(value)


def confirm_reservation(
    engine: Engine, clock: Clock, reservation_id: str, if_match: str | None
) -> dict[str, Any]:
    now = format_ts(_now(clock))
    with engine.begin() as conn:
        row = _fetch(conn, reservation_id, lock=True)
        if if_match is None:
            raise errors.PreconditionRequired("an If-Match header with the reservation version is required")
        if _parse_version(if_match) != row["version"]:
            raise errors.VersionMismatch(f"the reservation is at version {row['version']}")
        current = _present(row, now)
        if current["status"] == "expired":
            raise errors.HoldExpired("the hold has expired")
        if current["status"] != "held":
            raise errors.InvalidState(f"a {current['status']} reservation cannot be confirmed")
        conn.execute(
            update(reservations)
            .where(reservations.c.id == reservation_id)
            .values(status="confirmed", held_until=None, version=reservations.c.version + 1)
        )
        return _present(_fetch(conn, reservation_id), now)


def cancel_reservation(engine: Engine, clock: Clock, reservation_id: str) -> dict[str, Any]:
    now = format_ts(_now(clock))
    with engine.begin() as conn:
        row = _fetch(conn, reservation_id, lock=True)
        current = _present(row, now)
        if current["status"] == "expired" and row["status"] == "held":
            conn.execute(
                update(reservations).where(reservations.c.id == reservation_id).values(status="expired")
            )
            return current
        if current["status"] in ACTIVE_STATUSES:
            conn.execute(
                update(reservations)
                .where(reservations.c.id == reservation_id)
                .values(status="cancelled", held_until=None, version=reservations.c.version + 1)
            )
            return _present(_fetch(conn, reservation_id), now)
        return current
