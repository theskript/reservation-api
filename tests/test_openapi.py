import json

from helpers import OPENAPI_FILE
from reservation_api.export_openapi import render


def _normalise(text: str) -> str:
    return json.dumps(json.loads(text), indent=2, sort_keys=True)


def test_the_committed_openapi_file_matches_the_generated_document():
    committed = _normalise(OPENAPI_FILE.read_text(encoding="utf-8"))

    assert committed == _normalise(render()), (
        "openapi.json is stale; regenerate it with: python -m reservation_api.export_openapi"
    )


def test_the_served_schema_equals_the_exported_one(client):
    served = client.get("/openapi.json").json()

    assert served == json.loads(render())


def test_every_error_response_is_declared_as_problem_json(client):
    schema = client.get("/openapi.json").json()

    for path, item in schema["paths"].items():
        for method, operation in item.items():
            for status, response in operation["responses"].items():
                if int(status) >= 400:
                    assert list(response["content"]) == ["application/problem+json"], (path, method, status)


def test_every_operation_has_a_unique_operation_id(client):
    schema = client.get("/openapi.json").json()

    ids = [operation["operationId"] for item in schema["paths"].values() for operation in item.values()]

    assert len(ids) == len(set(ids))


def test_the_default_validation_error_schemas_are_not_published(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    assert "HTTPValidationError" not in schemas
    assert "Problem" in schemas
