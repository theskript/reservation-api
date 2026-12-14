import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from helpers import NOW, FakeClock, scalar, slot
from reservation_api import service
from reservation_api.errors import ApiError
from reservation_api.schemas import ReservationCreate


def _payload(customer_ref: str = "cust-0001") -> ReservationCreate:
    return ReservationCreate(resource_id="room-a", slot_start=slot(14), customer_ref=customer_ref)


def _race(calls: list[tuple]) -> list[tuple]:
    clock = FakeClock(NOW)
    barrier = threading.Barrier(len(calls))

    def worker(index: int) -> tuple:
        engine, key, customer_ref = calls[index]
        barrier.wait(timeout=30)
        try:
            body, replayed = service.create_reservation(engine, clock, 10, key, _payload(customer_ref))
            return ("ok", body["id"], replayed)
        except ApiError as exc:
            return ("error", exc.code, False)

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(worker, range(len(calls))))


def _active_rows(engine) -> int:
    return scalar(engine, "SELECT COUNT(*) FROM reservations WHERE status IN ('held', 'confirmed')")


def test_two_writers_for_one_slot_produce_one_winner(engine):
    results = _race([(engine, "key-aaaaaaaa", "cust-0001"), (engine, "key-bbbbbbbb", "cust-0002")])

    assert sorted(result[0] for result in results) == ["error", "ok"]
    assert _active_rows(engine) == 1


def test_the_losing_writer_receives_slot_taken(engine):
    results = _race([(engine, "key-aaaaaaaa", "cust-0001"), (engine, "key-bbbbbbbb", "cust-0002")])

    losers = [result for result in results if result[0] == "error"]
    assert [loser[1] for loser in losers] == ["slot_taken"]


def test_two_writers_on_separate_engines_produce_one_winner(db, engine):
    other = db.engine()
    try:
        results = _race([(engine, "key-aaaaaaaa", "cust-0001"), (other, "key-bbbbbbbb", "cust-0002")])
    finally:
        other.dispose()

    assert sorted(result[0] for result in results) == ["error", "ok"]
    assert _active_rows(engine) == 1


def test_many_writers_for_one_slot_produce_one_winner(engine):
    calls = [(engine, f"key-{index:08d}", f"cust-{index:04d}") for index in range(8)]

    results = _race(calls)

    assert [result[0] for result in results].count("ok") == 1
    assert [result[0] for result in results].count("error") == 7
    assert _active_rows(engine) == 1


def test_concurrent_requests_with_one_key_create_one_reservation(engine):
    results = _race([(engine, "key-shared-1", "cust-0001"), (engine, "key-shared-1", "cust-0001")])

    assert [result[0] for result in results] == ["ok", "ok"]
    assert results[0][1] == results[1][1]
    assert sorted(result[2] for result in results) == [False, True]
    assert scalar(engine, "SELECT COUNT(*) FROM reservations") == 1


def _insert(conn, reservation_id: str, status: str) -> None:
    conn.execute(
        text(
            "INSERT INTO reservations "
            "(id, resource_id, slot_start, slot_end, customer_ref, status, held_until, version, created_at) "
            "VALUES (:id, 'room-a', :start, :end, 'cust-0001', :status, NULL, 1, :created)"
        ),
        {
            "id": reservation_id,
            "start": slot(14),
            "end": slot(15),
            "status": status,
            "created": slot(9),
        },
    )


@pytest.mark.parametrize("first,second", [("held", "held"), ("held", "confirmed"), ("confirmed", "held")])
def test_the_database_rejects_a_second_live_row_for_one_slot(engine, first, second):
    with engine.begin() as conn:
        _insert(conn, "row-1", first)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, "row-2", second)


@pytest.mark.parametrize("old", ["cancelled", "expired"])
def test_the_database_allows_a_live_row_next_to_history(engine, old):
    with engine.begin() as conn:
        _insert(conn, "row-1", old)
        _insert(conn, "row-2", "held")

    assert scalar(engine, "SELECT COUNT(*) FROM reservations") == 2
