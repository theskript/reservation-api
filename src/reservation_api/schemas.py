import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReservationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: str = Field(min_length=1, max_length=36)
    slot_start: dt.datetime
    customer_ref: str = Field(min_length=1, max_length=64)


class Reservation(BaseModel):
    id: str
    resource_id: str
    slot_start: str
    slot_end: str
    customer_ref: str
    status: Literal["held", "confirmed", "cancelled", "expired"]
    held_until: str | None
    version: int
    created_at: str


class Resource(BaseModel):
    id: str
    name: str
    kind: str


class Slot(BaseModel):
    start: str
    end: str
    status: Literal["free", "held", "confirmed"]


class Availability(BaseModel):
    resource_id: str
    date: dt.date
    slots: list[Slot]


class Health(BaseModel):
    status: Literal["ok"]


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    code: str
