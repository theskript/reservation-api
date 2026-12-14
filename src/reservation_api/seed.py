import sys

from sqlalchemy import Engine, insert, select
from sqlalchemy.exc import SQLAlchemyError

from .config import Settings
from .db import make_engine
from .models import resources

RESOURCES = [
    ("room-a", "Room A", "meeting_room"),
    ("room-b", "Room B", "meeting_room"),
    ("studio-1", "Studio 1", "studio"),
]


def seed(engine: Engine) -> int:
    added = 0
    with engine.begin() as conn:
        for resource_id, name, kind in RESOURCES:
            if conn.execute(select(resources.c.id).where(resources.c.id == resource_id)).first() is None:
                conn.execute(insert(resources).values(id=resource_id, name=name, kind=kind))
                added += 1
    return added


def main() -> int:
    engine = make_engine(Settings.from_env().database_url)
    try:
        added = seed(engine)
    except SQLAlchemyError:
        print("error: could not seed; run `python -m reservation_api.migrate up` first", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"seeded {added} resource(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
