import pytest

from helpers import HELD_UNTIL, cancel, confirm, create, new_key


def _validation(client, clock):
    return client.post("/reservations", json={}, headers={"Idempotency-Key": new_key()})


def _not_found(client, clock):
    return client.get("/reservations/no-such-reservation")


def _slot_taken(client, clock):
    create(client, 17)
    return create(client, 17, customer_ref="cust-0002")


def _hold_expired(client, clock):
    created = create(client, 16).json()
    clock.set(HELD_UNTIL)
    return confirm(client, created["id"], 1)


def _invalid_state(client, clock):
    created = create(client, 15).json()
    cancelled = cancel(client, created["id"]).json()
    return confirm(client, created["id"], cancelled["version"])


def _idempotency_conflict(client, clock):
    key = new_key()
    create(client, 14, key=key)
    return create(client, 13, key=key)


def _precondition_required(client, clock):
    created = create(client, 12).json()
    return client.post(f"/reservations/{created['id']}/confirm")


def _version_mismatch(client, clock):
    created = create(client, 11).json()
    return confirm(client, created["id"], 7)


CASES = {
    "validation": (422, _validation),
    "not_found": (404, _not_found),
    "slot_taken": (409, _slot_taken),
    "hold_expired": (409, _hold_expired),
    "invalid_state": (409, _invalid_state),
    "idempotency_conflict": (422, _idempotency_conflict),
    "precondition_required": (428, _precondition_required),
    "version_mismatch": (412, _version_mismatch),
}


@pytest.mark.parametrize("code", list(CASES))
def test_every_error_code_has_the_problem_json_shape(client, clock, code):
    status, trigger = CASES[code]

    response = trigger(client, clock)

    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert set(problem) == {"type", "title", "status", "detail", "code"}
    assert problem["code"] == code
    assert problem["status"] == status
    assert problem["title"] and problem["detail"]


@pytest.mark.parametrize("code", list(CASES))
def test_every_error_type_names_its_code(client, clock, code):
    _, trigger = CASES[code]

    assert trigger(client, clock).json()["type"].endswith(f":{code}")


def test_an_unknown_route_is_a_not_found_problem(client):
    response = client.get("/no-such-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "not_found"


def test_a_wrong_method_is_a_problem_json_error(client):
    response = client.delete("/reservations")

    assert response.status_code == 405
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["status"] == 405


def test_a_validation_problem_names_the_offending_field(client):
    response = client.post(
        "/reservations",
        json={"resource_id": "room-a", "slot_start": "2030-06-03T14:00:00Z", "customer_ref": ""},
        headers={"Idempotency-Key": new_key()},
    )

    assert "customer_ref" in response.json()["detail"]


def test_successful_responses_are_not_problem_json(client):
    response = create(client, 14)

    assert response.headers["content-type"].startswith("application/json")
