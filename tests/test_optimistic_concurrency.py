import pytest

from helpers import cancel, confirm, create


def test_confirming_without_if_match_is_refused(client):
    created = create(client, 14).json()

    response = client.post(f"/reservations/{created['id']}/confirm")

    assert response.status_code == 428
    assert response.json()["code"] == "precondition_required"


def test_confirming_with_a_stale_version_is_refused(client):
    created = create(client, 14).json()
    cancel(client, created["id"])

    response = confirm(client, created["id"], 1)

    assert response.status_code == 412
    assert response.json()["code"] == "version_mismatch"


def test_a_refused_confirmation_changes_nothing(client):
    created = create(client, 14).json()
    cancelled = cancel(client, created["id"]).json()

    confirm(client, created["id"], 1)

    assert client.get(f"/reservations/{created['id']}").json() == cancelled


def test_a_version_ahead_of_the_reservation_is_refused(client):
    created = create(client, 14).json()

    response = confirm(client, created["id"], 99)

    assert response.status_code == 412


def test_confirming_with_the_current_version_succeeds(client):
    created = create(client, 14).json()

    assert confirm(client, created["id"], created["version"]).status_code == 200


@pytest.mark.parametrize("header", ['"1"', 'W/"1"', " 1 "])
def test_if_match_accepts_quoted_and_weak_forms(client, header):
    created = create(client, 14).json()

    response = client.post(f"/reservations/{created['id']}/confirm", headers={"If-Match": header})

    assert response.status_code == 200


@pytest.mark.parametrize("header", ["abc", "1.5", "-1", '""'])
def test_if_match_that_is_not_a_version_is_a_validation_error(client, header):
    created = create(client, 14).json()

    response = client.post(f"/reservations/{created['id']}/confirm", headers={"If-Match": header})

    assert response.status_code == 422
    assert response.json()["code"] == "validation"


def test_the_version_increases_on_every_change(client):
    created = create(client, 14).json()
    confirmed = confirm(client, created["id"], 1).json()
    cancelled = cancel(client, created["id"]).json()

    assert [created["version"], confirmed["version"], cancelled["version"]] == [1, 2, 3]


def test_two_confirmations_with_the_same_version_only_succeed_once(client):
    created = create(client, 14).json()

    first = confirm(client, created["id"], 1)
    second = confirm(client, created["id"], 1)

    assert first.status_code == 200
    assert second.status_code == 412


def test_an_unknown_reservation_is_not_found_before_the_precondition_is_checked(client):
    response = client.post("/reservations/no-such-reservation/confirm")

    assert response.status_code == 404
