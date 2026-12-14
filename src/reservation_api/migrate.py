from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from .config import Settings
from .db import make_engine
from .models import format_ts

_FILE_PATTERN = re.compile(r"^(\d{4})_(.+)\.up\.sql$")

_CREATE_TABLE = (
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version INTEGER PRIMARY KEY, "
    "name VARCHAR(100) NOT NULL, "
    "checksum VARCHAR(64) NOT NULL, "
    "applied_at VARCHAR(20) NOT NULL)"
)


class MigrationError(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Path
    down: Path
    checksum: str


@dataclass(frozen=True)
class MigrationStatus:
    version: int
    name: str
    state: str
    applied_at: str | None


def discover(directory: Path) -> list[Migration]:
    found: list[Migration] = []
    for path in sorted(Path(directory).glob("*.up.sql")):
        match = _FILE_PATTERN.match(path.name)
        if match is None:
            raise MigrationError(f"unexpected migration file name: {path.name}")
        down = path.with_name(path.name.replace(".up.sql", ".down.sql"))
        if not down.exists():
            raise MigrationError(f"{path.name} has no matching {down.name}")
        found.append(
            Migration(
                version=int(match.group(1)),
                name=match.group(2),
                up=path,
                down=down,
                checksum=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        )
    return found


def split_statements(sql: str) -> list[str]:
    # Statements are split on ';', so migration files must not contain one inside a literal.
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [statement.strip() for statement in "\n".join(lines).split(";") if statement.strip()]


def _applied(conn: Connection) -> dict[int, Mapping[str, Any]]:
    rows = conn.execute(text("SELECT version, name, checksum, applied_at FROM schema_migrations")).mappings()
    return {row["version"]: row for row in rows}


def _applied_if_present(engine: Engine) -> dict[int, Mapping[str, Any]]:
    if not inspect(engine).has_table("schema_migrations"):
        return {}
    with engine.connect() as conn:
        return _applied(conn)


def _verify(done: Mapping[int, Mapping[str, Any]], migrations: list[Migration]) -> None:
    by_version = {migration.version: migration for migration in migrations}
    for version, row in sorted(done.items()):
        migration = by_version.get(version)
        if migration is None:
            raise MigrationError(f"migration {version:04d} was applied but its file is missing")
        if migration.checksum != row["checksum"]:
            raise MigrationError(
                f"migration {version:04d} ({migration.name}) changed after it was applied; "
                "restore the file or add a new migration"
            )


def pending(engine: Engine, directory: Path) -> list[Migration]:
    done = _applied_if_present(engine)
    return [migration for migration in discover(directory) if migration.version not in done]


def up(engine: Engine, directory: Path) -> list[Migration]:
    migrations = discover(directory)
    with engine.begin() as conn:
        conn.execute(text(_CREATE_TABLE))
        done = _applied(conn)
    _verify(done, migrations)
    ran: list[Migration] = []
    for migration in migrations:
        if migration.version in done:
            continue
        try:
            with engine.begin() as conn:
                for statement in split_statements(migration.up.read_text(encoding="utf-8")):
                    conn.exec_driver_sql(statement)
                conn.execute(
                    text(
                        "INSERT INTO schema_migrations (version, name, checksum, applied_at) "
                        "VALUES (:version, :name, :checksum, :applied_at)"
                    ),
                    {
                        "version": migration.version,
                        "name": migration.name,
                        "checksum": migration.checksum,
                        "applied_at": format_ts(datetime.now(UTC)),
                    },
                )
        except SQLAlchemyError as exc:
            reason = getattr(exc, "orig", None) or exc
            raise MigrationError(f"migration {migration.version:04d} ({migration.name}) failed: {reason}") from exc
        ran.append(migration)
    return ran


def down(engine: Engine, directory: Path) -> Migration | None:
    by_version = {migration.version: migration for migration in discover(directory)}
    try:
        with engine.begin() as conn:
            conn.execute(text(_CREATE_TABLE))
            latest = conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar_one()
            if latest is None:
                return None
            migration = by_version.get(latest)
            if migration is None:
                raise MigrationError(f"migration {latest:04d} was applied but its file is missing")
            for statement in split_statements(migration.down.read_text(encoding="utf-8")):
                conn.exec_driver_sql(statement)
            conn.execute(text("DELETE FROM schema_migrations WHERE version = :version"), {"version": latest})
            return migration
    except SQLAlchemyError as exc:
        reason = getattr(exc, "orig", None) or exc
        raise MigrationError(f"reverting failed: {reason}") from exc


def status(engine: Engine, directory: Path) -> list[MigrationStatus]:
    migrations = discover(directory)
    done = _applied_if_present(engine)
    report: list[MigrationStatus] = []
    for migration in migrations:
        row = done.get(migration.version)
        if row is None:
            report.append(MigrationStatus(migration.version, migration.name, "pending", None))
        elif row["checksum"] != migration.checksum:
            report.append(MigrationStatus(migration.version, migration.name, "modified", row["applied_at"]))
        else:
            report.append(MigrationStatus(migration.version, migration.name, "applied", row["applied_at"]))
    known = {migration.version for migration in migrations}
    for version, row in sorted(done.items()):
        if version not in known:
            report.append(MigrationStatus(version, row["name"], "missing", row["applied_at"]))
    return report


def main(argv: list[str] | None = None, *, engine: Engine | None = None, directory: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m reservation_api.migrate")
    parser.add_argument("command", choices=["up", "down", "status"])
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    owns_engine = engine is None
    engine = engine or make_engine(settings.database_url)
    directory = directory or settings.migrations_dir
    try:
        if args.command == "up":
            ran = up(engine, directory)
            if not ran:
                print("nothing to apply")
            for migration in ran:
                print(f"applied {migration.version:04d} {migration.name}")
        elif args.command == "down":
            reverted = down(engine, directory)
            if reverted is None:
                print("nothing to revert")
            else:
                print(f"reverted {reverted.version:04d} {reverted.name}")
        else:
            for item in status(engine, directory):
                print(f"{item.version:04d} {item.name:<24} {item.state:<9} {item.applied_at or ''}".rstrip())
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if owns_engine:
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
