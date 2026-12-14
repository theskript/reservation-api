from helpers import DAY, NEXT_DAY, availability, cancel, confirm, create, slot, slot_status


def test_availability_lists_ten_hourly_slots(client):
    data = availability(client).json()

    assert data["resource_id"] == "room-a"
    assert data["date"] == DAY
    assert len(data["slots"]) == 10
    assert data["slots"][0]["start"] == slot(8)
    assert data["slots"][-1]["start"] == slot(17)
    assert data["slots"][-1]["end"] == slot(18)


def test_each_slot_ends_one_hour_after_it_starts(client):
    for item in availability(client).json()["slots"]:
        hour = int(item["start"][11:13])
        assert item["end"] == slot(hour + 1)


def test_every_slot_starts_free(client):
    statuses = {item["status"] for item in availability(client).json()["slots"]}

    assert statuses == {"free"}


def test_a_held_slot_is_reported_held(client):
    create(client, 14)

    assert slot_status(client, 14) == "held"
    assert slot_status(client, 15) == "free"


def test_a_confirmed_slot_is_reported_confirmed(client):
    created = create(client, 14).json()
    confirm(client, created["id"], 1)

    assert slot_status(client, 14) == "confirmed"


def test_an_expired_hold_is_reported_free(client, clock):
    create(client, 14)
    clock.advance(minutes=10)

    assert slot_status(client, 14) == "free"


def test_a_cancelled_slot_is_reported_free(client):
    created = create(client, 14).json()
    cancel(client, created["id"])

    assert slot_status(client, 14) == "free"


def test_availability_is_reported_per_resource(client):
    create(client, 14, resource_id="room-a")

    assert slot_status(client, 14, resource_id="room-a") == "held"
    assert slot_status(client, 14, resource_id="room-b") == "free"


def test_availability_only_reflects_the_requested_day(client):
    create(client, 14)

    assert slot_status(client, 14, day=NEXT_DAY) == "free"


def test_availability_for_a_day_in_the_past_is_still_served(client):
    response = availability(client, day="2020-01-01")

    assert response.status_code == 200
    assert len(response.json()["slots"]) == 10


def test_availability_for_an_unknown_resource_is_not_found(client):
    response = availability(client, resource_id="no-such-room")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
