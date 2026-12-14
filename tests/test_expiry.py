from datetime import timedelta

from helpers import HELD_UNTIL, availability, cancel, confirm, create, scalar, slot_status


def test_a_hold_is_still_held_one_second_before_held_until(client, clock):
    created = create(client, 14).json()
    clock.set(HELD_UNTIL - timedelta(seconds=1))

    assert client.get(f"/reservations/{created['id']}").json()["status"] == "held"


def test_a_hold_is_expired_exactly_at_held_until(client, clock):
    created = create(client, 14).json()
    clock.set(HELD_UNTIL)

    data = client.get(f"/reservations/{created['id']}").json()

    assert data["status"] == "expired"
    assert data["held_until"] == created["held_until"]


def test_a_hold_one_second_before_expiry_still_blocks_the_slot(client, clock):
    create(client, 14)
    clock.set(HELD_UNTIL - timedelta(seconds=1))

    response = create(client, 14, customer_ref="cust-0002")

    assert response.status_code == 409
    assert response.json()["code"] == "slot_taken"


def test_an_expired_hold_does_not_block_a_new_reservation(client, clock):
    first = create(client, 14).json()
    clock.set(HELD_UNTIL)

    second = create(client, 14, customer_ref="cust-0002")

    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
    assert client.get(f"/reservations/{first['id']}").json()["status"] == "expired"


def test_the_expired_row_is_stored_as_expired_when_the_slot_is_rebooked(client, clock, engine):
    first = create(client, 14).json()
    clock.set(HELD_UNTIL)
    create(client, 14, customer_ref="cust-0002")

    stored = scalar(engine, "SELECT status FROM reservations WHERE id = :id", id=first["id"])

    assert stored == "expired"


def test_confirming_exactly_at_held_until_fails(client, clock):
    created = create(client, 14).json()
    clock.set(HELD_UNTIL)

    response = confirm(client, created["id"], 1)

    assert response.status_code == 409
    assert response.json()["code"] == "hold_expired"


def test_confirming_one_second_before_held_until_succeeds(client, clock):
    created = create(client, 14).json()
    clock.set(HELD_UNTIL - timedelta(seconds=1))

    response = confirm(client, created["id"], 1)

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"


def test_confirming_long_after_expiry_fails(client, clock):
    created = create(client, 14).json()
    clock.advance(hours=1)

    assert confirm(client, created["id"], 1).json()["code"] == "hold_expired"


def test_cancelling_an_expired_hold_returns_it_as_expired(client, clock):
    created = create(client, 14).json()
    clock.set(HELD_UNTIL)

    response = cancel(client, created["id"])

    assert response.status_code == 200
    assert response.json()["status"] == "expired"
    assert response.json()["version"] == created["version"]


def test_expiry_does_not_change_the_version(client, clock):
    created = create(client, 14).json()
    clock.advance(minutes=30)

    assert client.get(f"/reservations/{created['id']}").json()["version"] == 1


def test_a_confirmed_reservation_does_not_expire(client, clock):
    created = create(client, 14).json()
    confirm(client, created["id"], 1)
    clock.advance(minutes=30)

    assert client.get(f"/reservations/{created['id']}").json()["status"] == "confirmed"
    assert slot_status(client, 14) == "confirmed"


def test_an_expired_hold_frees_the_slot_in_availability_at_the_boundary(client, clock):
    create(client, 14)
    clock.set(HELD_UNTIL - timedelta(seconds=1))
    assert slot_status(client, 14) == "held"

    clock.set(HELD_UNTIL)

    assert availability(client).status_code == 200
    assert slot_status(client, 14) == "free"
