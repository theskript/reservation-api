import pytest

from helpers import NEXT_DAY, NOW, availability, body, create, new_key, raw_create, slot


def test_a_slot_in_the_past_is_rejected(client):
    response = create(client, 8)

    assert response.status_code == 422
    assert response.json()["code"] == "validation"
    assert "future" in response.json()["detail"]


def test_a_slot_starting_at_the_current_instant_is_rejected(client, clock):
    clock.set(NOW.replace(hour=14, minute=0))

    assert create(client, 14).status_code == 422


def test_a_slot_starting_one_hour_ahead_is_accepted(client, clock):
    clock.set(NOW.replace(hour=14, minute=0))

    assert create(client, 15).status_code == 201


def test_a_slot_on_a_past_day_is_rejected(client):
    assert create(client, 14, day="2029-06-03").status_code == 422


@pytest.mark.parametrize(
    "value",
    ["2030-06-04T14:30:00Z", "2030-06-04T14:00:30Z", "2030-06-04T14:00:00.500Z", "2030-06-04T14:15:00+00:00"],
)
def test_a_slot_that_is_not_on_the_hour_is_rejected(client, value):
    response = raw_create(client, {**body(14), "slot_start": value})

    assert response.status_code == 422
    assert "on the hour" in response.json()["detail"]


@pytest.mark.parametrize("hour", [0, 7, 18, 23])
def test_a_slot_outside_opening_hours_is_rejected(client, hour):
    response = create(client, hour, day=NEXT_DAY)

    assert response.status_code == 422
    assert "08:00 and 17:00" in response.json()["detail"]


@pytest.mark.parametrize("hour", [8, 17])
def test_the_first_and_last_slots_of_the_day_are_accepted(client, hour):
    assert create(client, hour, day=NEXT_DAY).status_code == 201


def test_a_slot_without_a_utc_offset_is_rejected(client):
    response = raw_create(client, {**body(14), "slot_start": "2030-06-04T14:00:00"})

    assert response.status_code == 422
    assert "offset" in response.json()["detail"]


def test_a_slot_with_another_offset_is_converted_to_utc(client):
    response = raw_create(client, {**body(14), "slot_start": "2030-06-04T16:00:00+02:00"})

    assert response.status_code == 201
    assert response.json()["slot_start"] == slot(14, NEXT_DAY)


def test_a_slot_that_is_not_a_date_time_is_rejected(client):
    response = raw_create(client, {**body(14), "slot_start": "tomorrow"})

    assert response.status_code == 422
    assert "slot_start" in response.json()["detail"]


@pytest.mark.parametrize("field", ["resource_id", "slot_start", "customer_ref"])
def test_each_required_field_is_enforced(client, field):
    payload = body(14)
    del payload[field]

    response = raw_create(client, payload)

    assert response.status_code == 422
    assert field in response.json()["detail"]


def test_an_empty_customer_reference_is_rejected(client):
    assert create(client, 14, customer_ref="").status_code == 422


def test_a_customer_reference_over_sixty_four_characters_is_rejected(client):
    assert create(client, 14, customer_ref="c" * 65).status_code == 422


def test_a_customer_reference_of_sixty_four_characters_is_accepted(client):
    response = create(client, 14, customer_ref="c" * 64)

    assert response.status_code == 201
    assert response.json()["customer_ref"] == "c" * 64


def test_unknown_fields_are_rejected(client):
    response = raw_create(client, {**body(14), "email": "someone@example.invalid"})

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


def test_a_malformed_json_body_is_rejected(client):
    response = client.post(
        "/reservations",
        content=b"{not json",
        headers={"Idempotency-Key": new_key(), "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


@pytest.mark.parametrize("value", ["2030-13-45", "not-a-date", "2030-06", "03/06/2030"])
def test_a_bad_availability_date_is_rejected(client, value):
    response = availability(client, day=value)

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


def test_a_missing_availability_date_is_rejected(client):
    response = client.get("/resources/room-a/availability")

    assert response.status_code == 422
    assert "date" in response.json()["detail"]


def test_a_rejected_request_does_not_consume_the_slot(client):
    create(client, 8)

    assert create(client, 14).status_code == 201
