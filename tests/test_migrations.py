import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from helpers import MIGRATIONS_DIR, scalar
from reservation_api import migrate
from reservation_api.config import Settings
from reservation_api.main import create_app


def _tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _write(directory, name, sql):
    (directory / name).write_text(sql, encoding="utf-8")


@pytest.fixture
def tampered_dir(tmp_path):
    copy = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, copy)
    return copy


def test_the_real_migrations_come_in_ordered_pairs():
    found = migrate.discover(MIGRATIONS_DIR)

    assert [item.version for item in found] == list(range(1, len(found) + 1))
    assert all(item.up.exists() and item.down.exists() for item in found)


def test_applying_migrations_creates_the_schema(raw_engine):
    ran = migrate.up(raw_engine, MIGRATIONS_DIR)

    assert [item.version for item in ran] == [1, 2]
    assert {"resources", "reservations", "idempotency_keys", "schema_migrations"} <= _tables(raw_engine)
    names = {index["name"] for index in inspect(raw_engine).get_indexes("reservations")}
    assert {"uq_reservations_active_slot", "ix_reservations_customer_ref"} <= names


def test_applying_again_is_a_no_op(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)

    assert migrate.up(raw_engine, MIGRATIONS_DIR) == []
    assert scalar(raw_engine, "SELECT COUNT(*) FROM schema_migrations") == 2


def test_the_recorded_checksum_is_the_hash_of_the_up_file(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)
    expected = {item.version: item.checksum for item in migrate.discover(MIGRATIONS_DIR)}

    with raw_engine.connect() as conn:
        rows = conn.execute(text("SELECT version, checksum FROM schema_migrations")).all()

    assert {version: checksum for version, checksum in rows} == expected
    assert all(len(checksum) == 64 for checksum in expected.values())


def test_a_tampered_migration_is_refused(raw_engine, tampered_dir):
    migrate.up(raw_engine, tampered_dir)
    with (tampered_dir / "0001_init.up.sql").open("a", encoding="utf-8") as handle:
        handle.write("\n-- edited after it was applied\n")

    with pytest.raises(migrate.MigrationError, match="changed after it was applied"):
        migrate.up(raw_engine, tampered_dir)


def test_a_tampered_migration_makes_the_command_exit_non_zero(raw_engine, tampered_dir, capsys):
    migrate.up(raw_engine, tampered_dir)
    with (tampered_dir / "0002_customer_ref_index.up.sql").open("a", encoding="utf-8") as handle:
        handle.write("\n-- edited\n")

    code = migrate.main(["up"], engine=raw_engine, directory=tampered_dir)

    assert code == 1
    assert "changed after it was applied" in capsys.readouterr().err


def test_a_tampered_migration_is_flagged_in_the_status(raw_engine, tampered_dir):
    migrate.up(raw_engine, tampered_dir)
    with (tampered_dir / "0001_init.up.sql").open("a", encoding="utf-8") as handle:
        handle.write("\n-- edited\n")

    states = {item.version: item.state for item in migrate.status(raw_engine, tampered_dir)}

    assert states == {1: "modified", 2: "applied"}


def test_a_missing_migration_file_is_refused(raw_engine, tampered_dir):
    migrate.up(raw_engine, tampered_dir)
    (tampered_dir / "0002_customer_ref_index.up.sql").unlink()
    (tampered_dir / "0002_customer_ref_index.down.sql").unlink()

    with pytest.raises(migrate.MigrationError, match="file is missing"):
        migrate.up(raw_engine, tampered_dir)


def test_down_reverts_only_the_latest_migration(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)

    reverted = migrate.down(raw_engine, MIGRATIONS_DIR)

    assert reverted is not None and reverted.version == 2
    assert "reservations" in _tables(raw_engine)
    names = {index["name"] for index in inspect(raw_engine).get_indexes("reservations")}
    assert "ix_reservations_customer_ref" not in names
    assert scalar(raw_engine, "SELECT MAX(version) FROM schema_migrations") == 1


def test_reverting_everything_leaves_only_the_bookkeeping_table(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)
    migrate.down(raw_engine, MIGRATIONS_DIR)
    migrate.down(raw_engine, MIGRATIONS_DIR)

    assert _tables(raw_engine) == {"schema_migrations"}


def test_down_then_up_restores_the_schema(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)
    migrate.down(raw_engine, MIGRATIONS_DIR)

    ran = migrate.up(raw_engine, MIGRATIONS_DIR)

    assert [item.version for item in ran] == [2]
    assert scalar(raw_engine, "SELECT COUNT(*) FROM schema_migrations") == 2


def test_down_with_nothing_applied_does_nothing(raw_engine):
    assert migrate.down(raw_engine, MIGRATIONS_DIR) is None


def test_status_before_any_migration_lists_everything_as_pending(raw_engine):
    report = migrate.status(raw_engine, MIGRATIONS_DIR)

    assert [(item.version, item.state) for item in report] == [(1, "pending"), (2, "pending")]
    assert "schema_migrations" not in _tables(raw_engine)


def test_status_lists_applied_and_pending(raw_engine):
    migrate.up(raw_engine, MIGRATIONS_DIR)
    migrate.down(raw_engine, MIGRATIONS_DIR)

    report = migrate.status(raw_engine, MIGRATIONS_DIR)

    assert [(item.version, item.state) for item in report] == [(1, "applied"), (2, "pending")]
    assert report[0].applied_at is not None


def test_the_status_command_prints_each_migration(raw_engine, capsys):
    migrate.up(raw_engine, MIGRATIONS_DIR)

    assert migrate.main(["status"], engine=raw_engine, directory=MIGRATIONS_DIR) == 0

    out = capsys.readouterr().out
    assert "0001 init" in out and "0002 customer_ref_index" in out and "applied" in out


def test_a_failing_migration_rolls_back_and_is_not_recorded(raw_engine, tmp_path):
    directory = tmp_path / "migrations"
    directory.mkdir()
    _write(directory, "0001_first.up.sql", "CREATE TABLE widget (id INTEGER PRIMARY KEY);\n")
    _write(directory, "0001_first.down.sql", "DROP TABLE widget;\n")
    _write(
        directory,
        "0002_second.up.sql",
        "CREATE TABLE gadget (id INTEGER PRIMARY KEY);\nSELECT * FROM table_that_does_not_exist;\n",
    )
    _write(directory, "0002_second.down.sql", "DROP TABLE gadget;\n")

    with pytest.raises(migrate.MigrationError, match="0002"):
        migrate.up(raw_engine, directory)

    assert "widget" in _tables(raw_engine)
    assert "gadget" not in _tables(raw_engine)
    assert scalar(raw_engine, "SELECT MAX(version) FROM schema_migrations") == 1


def test_a_migration_without_a_down_file_is_reported(tmp_path):
    _write(tmp_path, "0001_only_up.up.sql", "SELECT 1;\n")

    with pytest.raises(migrate.MigrationError, match="no matching"):
        migrate.discover(tmp_path)


def test_statements_are_split_without_comments_or_blank_entries():
    sql = "-- note\nCREATE TABLE a (id INTEGER);\n\n-- more\nCREATE TABLE b (id INTEGER);\n"

    assert migrate.split_statements(sql) == ["CREATE TABLE a (id INTEGER)", "CREATE TABLE b (id INTEGER)"]


def test_the_app_refuses_to_start_with_pending_migrations(raw_engine, db):
    settings = Settings(database_url=db.url, migrations_dir=MIGRATIONS_DIR)
    app = create_app(settings, engine=raw_engine)

    with pytest.raises(RuntimeError, match="pending migration"):
        with TestClient(app):
            pass


def test_the_startup_message_says_how_to_fix_it(raw_engine, db):
    settings = Settings(database_url=db.url, migrations_dir=MIGRATIONS_DIR)
    app = create_app(settings, engine=raw_engine)

    with pytest.raises(RuntimeError, match="AUTO_MIGRATE=1"):
        with TestClient(app):
            pass


def test_auto_migrate_applies_pending_migrations_at_start(raw_engine, db):
    settings = Settings(database_url=db.url, migrations_dir=MIGRATIONS_DIR, auto_migrate=True)
    app = create_app(settings, engine=raw_engine)

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200

    assert migrate.pending(raw_engine, MIGRATIONS_DIR) == []
