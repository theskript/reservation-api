from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from helpers import BACKENDS, MIGRATIONS_DIR, NOW, POSTGRES_URL, FakeClock
from reservation_api import migrate
from reservation_api.config import Settings
from reservation_api.db import make_engine
from reservation_api.main import create_app
from reservation_api.seed import seed


@dataclass
class Database:
    backend: str
    url: str
    schema: str | None = None

    def engine(self) -> Engine:
        return make_engine(self.url, self.schema)


@pytest.fixture(params=BACKENDS)
def db(request, tmp_path) -> Iterator[Database]:
    if request.param == "sqlite":
        yield Database("sqlite", f"sqlite:///{tmp_path / 'reservations.db'}")
        return
    schema = f"t_{uuid.uuid4().hex[:12]}"
    admin = make_engine(POSTGRES_URL)
    with admin.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    try:
        yield Database("postgres", POSTGRES_URL, schema)
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


@pytest.fixture
def raw_engine(db: Database) -> Iterator[Engine]:
    engine = db.engine()
    yield engine
    engine.dispose()


@pytest.fixture
def engine(db: Database) -> Iterator[Engine]:
    engine = db.engine()
    migrate.up(engine, MIGRATIONS_DIR)
    seed(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
def make_app(db: Database, engine: Engine, clock: FakeClock):
    def build(**overrides):
        settings = Settings(database_url=db.url, migrations_dir=MIGRATIONS_DIR, **overrides)
        return create_app(settings, clock=clock, engine=engine)

    return build


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
