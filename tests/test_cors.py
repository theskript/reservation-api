from fastapi.testclient import TestClient

ORIGIN = "https://app.example"


def _preflight(client: TestClient, origin: str):
    return client.options(
        "/reservations",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Idempotency-Key,Content-Type",
        },
    )


def test_cors_is_off_unless_origins_are_configured(client):
    response = client.get("/resources", headers={"Origin": ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_a_configured_origin_may_call_the_api(make_app):
    with TestClient(make_app(cors_origins=(ORIGIN,))) as client:
        response = client.get("/resources", headers={"Origin": ORIGIN})

    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_a_preflight_allows_the_custom_request_headers(make_app):
    with TestClient(make_app(cors_origins=(ORIGIN,))) as client:
        response = _preflight(client, ORIGIN)

    assert response.status_code == 200
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "idempotency-key" in allowed and "if-match" in allowed


def test_an_unlisted_origin_is_refused_at_the_preflight(make_app):
    with TestClient(make_app(cors_origins=(ORIGIN,))) as client:
        response = _preflight(client, "https://other.example")

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_the_replay_header_is_readable_by_the_browser(make_app):
    with TestClient(make_app(cors_origins=(ORIGIN,))) as client:
        response = client.get("/resources", headers={"Origin": ORIGIN})

    assert "idempotent-replay" in response.headers["access-control-expose-headers"].lower()
