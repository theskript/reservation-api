from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_MEDIA_TYPE = "application/problem+json"


class ApiError(Exception):
    status = 500
    code = "internal_error"
    title = "Internal error"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ValidationFailed(ApiError):
    status = 422
    code = "validation"
    title = "Validation failed"


class NotFound(ApiError):
    status = 404
    code = "not_found"
    title = "Not found"


class SlotTaken(ApiError):
    status = 409
    code = "slot_taken"
    title = "Slot already taken"


class HoldExpired(ApiError):
    status = 409
    code = "hold_expired"
    title = "Hold expired"


class InvalidState(ApiError):
    status = 409
    code = "invalid_state"
    title = "Invalid state"


class IdempotencyConflict(ApiError):
    status = 422
    code = "idempotency_conflict"
    title = "Idempotency key reused"


class PreconditionRequired(ApiError):
    status = 428
    code = "precondition_required"
    title = "Precondition required"


class VersionMismatch(ApiError):
    status = 412
    code = "version_mismatch"
    title = "Version mismatch"


def problem_response(status: int, code: str, title: str, detail: str) -> JSONResponse:
    body = {
        "type": f"urn:reservation-api:problem:{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
    }
    return JSONResponse(status_code=status, content=body, media_type=PROBLEM_MEDIA_TYPE)


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return problem_response(exc.status, exc.code, exc.title, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [f"{'.'.join(str(part) for part in e['loc'])}: {e['msg']}" for e in exc.errors()]
        return problem_response(422, "validation", "Validation failed", "; ".join(problems))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        title = HTTPStatus(exc.status_code).phrase
        return problem_response(exc.status_code, code, title, str(exc.detail))
