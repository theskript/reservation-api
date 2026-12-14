def test_health_check_reports_ok(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_check_is_served_as_json(client):
    assert client.get("/healthz").headers["content-type"].startswith("application/json")
