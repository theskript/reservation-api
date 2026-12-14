import datetime as dt
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from sqlalchemy import Engine

from . import migrate, service
from .config import Settings
from .db import make_engine
from .errors import PROBLEM_MEDIA_TYPE, install_handlers
from .schemas import Availability, Health, Problem, Reservation, ReservationCreate, Resource
from .service import Clock, SystemClock


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


EngineDep = Annotated[Engine, Depends(get_engine)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

_PROBLEM_TEXT = {
    404: "Resource or reservation not found",
    409: "Slot taken, hold expired or reservation in the wrong state",
    412: "The If-Match version is stale",
    422: "Validation failed, or the Idempotency-Key was reused with a different body",
    428: "The If-Match header is missing",
}


def _problems(*statuses: int) -> dict:
    return {status: {"model": Problem, "description": _PROBLEM_TEXT[status]} for status in statuses}


router = APIRouter()


@router.get("/healthz", response_model=Health, summary="Liveness check", operation_id="healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/resources",
    response_model=list[Resource],
    summary="List resources",
    operation_id="list_resources",
)
def list_resources(engine: EngineDep):
    return service.list_resources(engine)


@router.get(
    "/resources/{resource_id}/availability",
    response_model=Availability,
    responses=_problems(404, 422),
    summary="Slot availability for one day",
    operation_id="get_availability",
)
def get_availability(
    resource_id: str,
    day: Annotated[dt.date, Query(alias="date", description="UTC calendar day, YYYY-MM-DD.")],
    engine: EngineDep,
    clock: ClockDep,
):
    return service.availability(engine, clock, resource_id, day)


@router.post(
    "/reservations",
    response_model=Reservation,
    status_code=201,
    responses={
        200: {
            "model": Reservation,
            "description": "Replay of an earlier request with the same Idempotency-Key",
            "headers": {
                "Idempotent-Replay": {
                    "description": "Present and true when the stored response is returned.",
                    "schema": {"type": "string", "enum": ["true"]},
                }
            },
        },
        **_problems(404, 409, 422),
    },
    summary="Hold a slot",
    operation_id="create_reservation",
)
def create_reservation(
    payload: ReservationCreate,
    response: Response,
    engine: EngineDep,
    clock: ClockDep,
    settings: SettingsDep,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=8,
            max_length=64,
            description="Client-chosen key, 8-64 characters. The same key and body returns the original reservation.",
        ),
    ],
):
    body, replayed = service.create_reservation(engine, clock, settings.hold_minutes, idempotency_key, payload)
    if replayed:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    return body


@router.get(
    "/reservations/{reservation_id}",
    response_model=Reservation,
    responses=_problems(404),
    summary="Read a reservation",
    operation_id="get_reservation",
)
def get_reservation(reservation_id: str, engine: EngineDep, clock: ClockDep):
    return service.get_reservation(engine, clock, reservation_id)


@router.post(
    "/reservations/{reservation_id}/confirm",
    response_model=Reservation,
    responses=_problems(404, 409, 412, 422, 428),
    summary="Confirm a held reservation",
    operation_id="confirm_reservation",
)
def confirm_reservation(
    reservation_id: str,
    engine: EngineDep,
    clock: ClockDep,
    if_match: Annotated[
        str | None,
        Header(
            alias="If-Match",
            description="The reservation version the client last saw, for example 2. Required.",
        ),
    ] = None,
):
    return service.confirm_reservation(engine, clock, reservation_id, if_match)


@router.post(
    "/reservations/{reservation_id}/cancel",
    response_model=Reservation,
    responses=_problems(404),
    summary="Cancel a reservation",
    operation_id="cancel_reservation",
)
def cancel_reservation(reservation_id: str, engine: EngineDep, clock: ClockDep):
    return service.cancel_reservation(engine, clock, reservation_id)


def prepare_database(engine: Engine, settings: Settings) -> None:
    waiting = migrate.pending(engine, settings.migrations_dir)
    if not waiting:
        return
    if settings.auto_migrate:
        migrate.up(engine, settings.migrations_dir)
        return
    names = ", ".join(f"{item.version:04d}_{item.name}" for item in waiting)
    raise RuntimeError(
        f"{len(waiting)} pending migration(s): {names}. "
        "Run `python -m reservation_api.migrate up` or start with AUTO_MIGRATE=1."
    )


def _problem_media_types(schema: dict) -> None:
    for path_item in schema["paths"].values():
        for operation in path_item.values():
            for status, response in operation["responses"].items():
                if int(status) >= 400 and "application/json" in response.get("content", {}):
                    content = response["content"].pop("application/json")
                    if content["schema"].get("$ref", "").endswith("/HTTPValidationError"):
                        content["schema"] = {"$ref": "#/components/schemas/Problem"}
                    response["content"][PROBLEM_MEDIA_TYPE] = content
    for name in ("HTTPValidationError", "ValidationError"):
        schema["components"]["schemas"].pop(name, None)


def _openapi(app: FastAPI) -> dict:
    if app.openapi_schema is None:
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        _problem_media_types(schema)
        app.openapi_schema = schema
    return app.openapi_schema


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    owns_engine = engine is None
    engine = engine or make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        prepare_database(engine, settings)
        try:
            yield
        finally:
            if owns_engine:
                engine.dispose()

    app = FastAPI(
        title="Reservation API",
        version="1.0.0",
        description=(
            "Time-slot reservations with idempotent creation, database-enforced exclusivity, "
            "expiring holds and optimistic concurrency."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.clock = clock or SystemClock()
    install_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Idempotency-Key", "If-Match"],
            expose_headers=["Idempotent-Replay"],
        )
    app.include_router(router)
    app.openapi = lambda: _openapi(app)
    return app


app = create_app()
