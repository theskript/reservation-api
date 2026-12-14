import uuid

from fastapi.testclient import TestClient

from helpers import availability, cancel, confirm, create, slot, slot_status


def test_creating_a_reservation_returns_a_held_reservation(client):
    response = create(client, 14)

    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "held"
    assert data["version"] == 1
    assert data["resource_id"] == "room-a"
    assert data["customer_ref"] == "cust-0001"
    assert data["slot_start"] == slot(14)
    assert data["slot_end"] == slot(15)
    assert data["held_until"] == "2030-06-03T09:40:00Z"
    assert data["created_at"] == "2030-06-03T09:30:00Z"
    assert uuid.UUID(data["id"])


def test_a_new_reservation_can_be_read_back(client):
    created = create(client, 14).json()

    response = client.get(f"/reservations/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


def test_confirming_a_held_reservation_marks_it_confirmed(client):
    created = create(client, 14).json()

    response = confirm(client, created["id"], created["version"])

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "confirmed"
    assert data["held_until"] is None
    assert data["version"] == 2


def test_cancelling_a_held_reservation_frees_the_slot(client):
    created = create(client, 14).json()

    response = cancel(client, created["id"])

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["held_until"] is None
    assert slot_status(client, 14) == "free"


def test_cancelling_a_confirmed_reservation_frees_the_slot(client):
    created = create(client, 14).json()
    confirm(client, created["id"], 1)
    assert slot_status(client, 14) == "confirmed"

    response = cancel(client, created["id"])

    assert response.json()["status"] == "cancelled"
    assert slot_status(client, 14) == "free"


def test_cancelling_twice_returns_the_cancelled_reservation_unchanged(client):
    created = create(client, 14).json()
    first = cancel(client, created["id"]).json()

    second = cancel(client, created["id"])

    assert second.status_code == 200
    assert second.json() == first


def test_a_cancelled_reservation_cannot_be_confirmed(client):
    created = create(client, 14).json()
    cancelled = cancel(client, created["id"]).json()

    response = confirm(client, created["id"], cancelled["version"])

    assert response.status_code == 409
    assert response.json()["code"] == "invalid_state"


def test_a_confirmed_reservation_cannot_be_confirmed_again(client):
    created = create(client, 14).json()
    confirmed = confirm(client, created["id"], 1).json()

    response = confirm(client, created["id"], confirmed["version"])

    assert response.status_code == 409
    assert response.json()["code"] == "invalid_state"


def test_a_reservation_for_an_unknown_resource_is_not_found(client):
    response = create(client, 14, resource_id="no-such-room")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_an_unknown_reservation_is_not_found(client):
    response = client.get(f"/reservations/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_cancelling_an_unknown_reservation_is_not_found(client):
    assert cancel(client, str(uuid.uuid4())).status_code == 404


def test_a_slot_cannot_be_held_twice(client):
    create(client, 14)

    response = create(client, 14, customer_ref="cust-0002")

    assert response.status_code == 409
    assert response.json()["code"] == "slot_taken"


def test_a_confirmed_slot_cannot_be_held(client):
    created = create(client, 14).json()
    confirm(client, created["id"], 1)

    response = create(client, 14, customer_ref="cust-0002")

    assert response.status_code == 409
    assert response.json()["code"] == "slot_taken"


def test_a_cancelled_slot_can_be_booked_again(client):
    first = create(client, 14).json()
    cancel(client, first["id"])

    response = create(client, 14, customer_ref="cust-0002")

    assert response.status_code == 201
    assert response.json()["id"] != first["id"]


def test_two_resources_can_hold_the_same_slot(client):
    assert create(client, 14, resource_id="room-a").status_code == 201
    assert create(client, 14, resource_id="room-b").status_code == 201


def test_different_slots_on_one_resource_are_independent(client):
    assert create(client, 14).status_code == 201
    assert create(client, 15).status_code == 201


def test_the_hold_length_comes_from_settings(make_app):
    with TestClient(make_app(hold_minutes=25)) as client:
        data = create(client, 14).json()

    assert data["held_until"] == "2030-06-03T09:55:00Z"


def test_the_resource_list_contains_the_seeded_resources(client):
    response = client.get("/resources")

    assert response.status_code == 200
    items = response.json()
    assert {item["id"] for item in items} == {"room-a", "room-b", "studio-1"}
    assert all(set(item) == {"id", "name", "kind"} for item in items)


def test_a_held_slot_shows_in_the_availability_of_its_day(client):
    create(client, 14)

    assert availability(client).status_code == 200
    assert slot_status(client, 14) == "held"
