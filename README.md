# reservation-api

A small FastAPI service for reserving one-hour time slots on shared resources. It stores data in PostgreSQL, or in SQLite for the default local and test run. Creation is idempotent, double booking is prevented by the database rather than by application code, holds expire, updates use optimistic concurrency, errors are RFC 9457 `application/problem+json`, and the schema is managed by checksummed up/down SQL migrations. All data is invented.

## The problem

Two people ask for the same slot at the same moment, a client retries a request after a timeout, a hold is forgotten, or a stale screen confirms something that has since changed. Each of these has to resolve to one clear outcome without a lock held in application memory and without relying on the caller being well behaved.

## Design

- **Exclusivity lives in the database.** A partial unique index on `(resource_id, slot_start)` where `status` is `held` or `confirmed` allows one live row per slot. The service inserts and treats the constraint violation as `slot_taken`. Cost: control flow depends on an integrity error, and both engines must support partial indexes (SQLite and PostgreSQL do).
- **Holds expire lazily.** There is no background job. Reads treat a `held` row whose `held_until` is at or before the current time as `expired`, and a create first marks stale holds for that slot as `expired` in the same transaction. Cost: a stale row stays `held` in storage until a write touches its slot, and that sweep does not bump `version` because readers already saw it as expired.
- **The clock is injected.** Services take a clock object; the app holds one on `app.state`. Time-dependent behaviour is deterministic in tests. Timestamps are stored as fixed-width UTC text with one-second resolution so that comparison and ordering behave the same on both engines. Cost: no native date functions in queries.
- **Idempotency records are stored in the database, in the same transaction as the reservation.** The key is bound to a hash of the normalised request, so reusing a key with a different body is `idempotency_conflict`. A replay returns the stored snapshot, not the current state. Cost: the table is never pruned, and failed requests are not recorded, so a retry after a failure runs afresh.
- **Optimistic concurrency uses `If-Match` with the integer `version`.** Confirm requires it (428 if missing, 412 if stale). Cancel is deliberately unconditional and idempotent. Cost: clients must carry the version.
- **SQLite writers queue.** For SQLite the engine begins every transaction with `BEGIN IMMEDIATE`, so a second writer waits instead of failing on a lock upgrade, and DDL inside a migration is transactional. Cost: reads and writes on SQLite are serialised; PostgreSQL does not have this limit.
- **Migrations are plain SQL files.** Each has an `up` and a `down` file and a recorded SHA-256 of the `up` file. Cost: no autogeneration, statements are split on `;`, and there is no branching history.
- **Errors are `application/problem+json`** with `type`, `title`, `status`, `detail` and a `code` that clients can match on.
- **`customer_ref` is an opaque reference.** The service stores no personal data.

## Run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
python -m reservation_api.migrate up
python -m reservation_api.seed
uvicorn reservation_api.main:app --reload
```

Run the tests with `pytest`. To use PostgreSQL, set `TEST_DATABASE_URL` to a `postgresql://` URL; each test then works in its own schema. Or run the whole stack with `docker compose up --build`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./reservations.db` | Database to use; `postgresql://` URLs use the psycopg driver. |
| `HOLD_MINUTES` | `10` | Length of a hold. |
| `AUTO_MIGRATE` | off | Set to `1` to apply pending migrations at start. Otherwise the app refuses to start while migrations are pending. |
| `MIGRATIONS_DIR` | `migrations/` next to `src/` | Where the SQL files are read from. |
| `CORS_ORIGINS` | unset (CORS off) | Comma-separated origins allowed to call the API from a browser; the `Idempotent-Replay` header is exposed to them. |
| `TEST_DATABASE_URL` | unset | PostgreSQL URL for the test suite. |

The committed `openapi.json` is regenerated with `python -m reservation_api.export_openapi`; add `--check` to verify without writing.

## API

Slots are fixed one-hour slots from 08:00 to 18:00 UTC (ten per day). `slot_start` must be on the hour, in range and in the future.

| Method and path | Purpose | Notes |
| --- | --- | --- |
| `GET /healthz` | Liveness | `{"status":"ok"}` |
| `GET /resources` | List resources | `[{id, name, kind}]` |
| `GET /resources/{id}/availability?date=YYYY-MM-DD` | Slot status for a day | `free`, `held` or `confirmed`; an expired hold counts as free |
| `POST /reservations` | Hold a slot | Header `Idempotency-Key` (8-64 characters). Body `{resource_id, slot_start, customer_ref}`. 201, or 200 with `Idempotent-Replay: true` on a replay |
| `GET /reservations/{id}` | Read a reservation | A hold past `held_until` is reported as `expired` |
| `POST /reservations/{id}/confirm` | Confirm a hold | Header `If-Match: <version>` |
| `POST /reservations/{id}/cancel` | Cancel | Idempotent; frees the slot |

A reservation is `{id, resource_id, slot_start, slot_end, customer_ref, status, held_until, version, created_at}`. `version` starts at 1 and increases on every change.

Error codes: `validation` (422), `not_found` (404), `slot_taken` (409), `hold_expired` (409), `invalid_state` (409), `idempotency_conflict` (422), `precondition_required` (428), `version_mismatch` (412). Requests to a path with the wrong method return `method_not_allowed` (405), and any other HTTP error returns `http_error`.

## Migrations

```sh
python -m reservation_api.migrate up       # apply pending migrations, one transaction each
python -m reservation_api.migrate down     # revert only the latest applied migration
python -m reservation_api.migrate status   # applied, pending, modified or missing
```

Files live in `migrations/` as `NNNN_name.up.sql` and `NNNN_name.down.sql`. `up` records a SHA-256 of each `up` file and refuses to run, with a non-zero exit, if an applied file has since changed. `down` uses the `down` file of the latest applied migration only.

## What the tests measure

- Reservation lifecycle: create, read, confirm, cancel, and the states that block each step.
- Availability: slot layout, status per slot, per-resource and per-day separation.
- Idempotency: replay, conflict on a different body, equivalent spellings of one request, key length limits, and that failures are not recorded.
- Expiry: behaviour with a fake clock one second before, exactly at, and after `held_until`.
- Concurrency: several writers racing for one slot through real database connections (threads, with and without separate engines) produce one winner; the database itself rejects a second live row.
- Optimistic concurrency: missing, stale, quoted and malformed `If-Match`.
- Errors: every error code has the `application/problem+json` shape.
- CORS: off by default, allowed origins, the preflight headers, and the exposed replay header.
- Input validation: past, off-the-hour and out-of-range slots, offsets, field limits, bad dates and bodies.
- Migrations: apply, rerun, tamper refusal, down then up, status, rollback of a failing migration, and the start-up check.
- OpenAPI: the committed file matches what the app generates, after JSON normalisation.

## What the tests do not show

- Everything runs in a single process. Concurrency is exercised with threads, not with several server processes or hosts.
- The clock is injected, so nothing exercises real time, clock skew or daylight-saving behaviour (slots are UTC only).
- The default run uses SQLite. PostgreSQL checks run in CI or whenever `TEST_DATABASE_URL` is set, and the race between writers behaves differently there (the loser waits on the unique index, then fails).
- There is no load, latency or long-running soak testing, and no authentication, authorisation or rate limiting.
- Idempotency records and expired rows are never cleaned up.

## Licence

MIT. See `LICENSE`.
