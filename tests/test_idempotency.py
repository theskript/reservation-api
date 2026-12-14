import pytest

from helpers import NOW, body, cancel, confirm, create, new_key, raw_create, scalar


def test_replaying_a_request_returns_the_original_reservation(client):
    key = new_key()
    first = create(client, 14, key=key)

    replay = create(client, 14, key=key)

    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert replay.headers["Idempotent-Replay"] == "true"


def test_the_first_request_carries_no_replay_header(client):
    assert "Idempotent-Replay" not in create(client, 14).headers


def test_a_replay_does_not_create_a_second_reservation(client, engine):
    key = new_key()
    create(client, 14, key=key)
    create(client, 14, key=key)

    assert scalar(engine, "SELECT COUNT(*) FROM reservations") == 1
    assert scalar(engine, "SELECT COUNT(*) FROM idempotency_keys") == 1


def test_the_same_key_with_a_different_slot_is_a_conflict(client):
    key = new_key()
    create(client, 14, key=key)

    response = create(client, 15, key=key)

    assert response.status_code == 422
    assert response.json()["code"] == "idempotency_conflict"


def test_the_same_key_with_a_different_customer_is_a_conflict(client):
    key = new_key()
    create(client, 14, key=key, customer_ref="cust-0001")

    response = create(client, 14, key=key, customer_ref="cust-0002")

    assert response.status_code == 422
    assert response.json()["code"] == "idempotency_conflict"


def test_equivalent_spellings_of_a_slot_replay_the_same_request(client):
    key = new_key()
    first = raw_create(client, body(14), key)

    replay = raw_create(client, {**body(14), "slot_start": "2030-06-03T16:00:00+02:00"}, key)

    assert replay.status_code == 200
    assert replay.json() == first.json()


def test_a_replay_still_works_after_the_slot_time_has_passed(client, clock):
    key = new_key()
    first = create(client, 14, key=key)
    clock.set(NOW.replace(hour=16))

    replay = create(client, 14, key=key)

    assert replay.status_code == 200
    assert replay.json() == first.json()


def test_a_replay_returns_the_stored_snapshot_after_confirmation(client):
    key = new_key()
    first = create(client, 14, key=key).json()
    confirm(client, first["id"], 1)

    replay = create(client, 14, key=key)

    assert replay.json()["status"] == "held"
    assert replay.json()["version"] == 1


def test_a_failed_request_is_not_recorded(client):
    first = create(client, 14).json()
    key = new_key()
    assert create(client, 14, key=key, customer_ref="cust-0002").status_code == 409
    cancel(client, first["id"])

    retry = create(client, 14, key=key, customer_ref="cust-0002")

    assert retry.status_code == 201


def test_different_keys_for_one_slot_do_not_replay(client):
    create(client, 14, key=new_key())

    second = create(client, 14, key=new_key())

    assert second.status_code == 409
    assert "Idempotent-Replay" not in second.headers


def test_the_idempotency_key_is_required(client):
    response = client.post("/reservations", json=body(14))

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


@pytest.mark.parametrize("key", ["", "short", "1234567"])
def test_an_idempotency_key_under_eight_characters_is_rejected(client, key):
    response = client.post("/reservations", json=body(14), headers={"Idempotency-Key": key})

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


def test_an_idempotency_key_over_sixty_four_characters_is_rejected(client):
    response = raw_create(client, body(14), "k" * 65)

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


@pytest.mark.parametrize("length", [8, 64])
def test_idempotency_keys_at_the_length_limits_are_accepted(client, length):
    response = raw_create(client, body(14), "k" * length)

    assert response.status_code == 201
