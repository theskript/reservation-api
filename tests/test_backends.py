import pytest

from helpers import BACKENDS, HAS_POSTGRES


def test_each_backend_runs_on_its_own_dialect(raw_engine, db):
    expected = "sqlite" if db.backend == "sqlite" else "postgresql"

    assert raw_engine.dialect.name == expected


@pytest.mark.skipif(
    not HAS_POSTGRES,
    reason="TEST_DATABASE_URL is not set to a postgresql URL; the PostgreSQL run happens in CI",
)
def test_the_postgres_backend_is_part_of_this_run():
    assert "postgres" in BACKENDS
