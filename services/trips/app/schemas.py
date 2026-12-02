"""Форматы запросов и ответов сервиса поездок."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .timeutil import LocalDateTime

Category = Literal["B", "C", "D"]
Mode = Literal["single", "team", "multiday"]


def _empty_to_none(value):
    if isinstance(value, str) and not value.strip():
        return None
    return value.strip() if isinstance(value, str) else value


class Prechecks(BaseModel):
    medic: str | None = Field(default=None, max_length=100)
    inspector: str | None = Field(default=None, max_length=100)


class TripStart(Prechecks):
    """Выпуск без заявки клиента (срочная поездка)."""
    vehicle_id: int
    driver_id: int
    co_driver_id: int | None = None  # второй водитель
    mode: Mode = "single"
    purpose: str = Field(min_length=1, max_length=300)
    at: datetime | None = None
    planned_end: datetime


class TripFinish(BaseModel):
    odometer_km: float | None = Field(default=None, ge=0)
    distance_km: float | None = Field(default=None, gt=0, le=10000)
    at: datetime | None = None
    # Замечания водителя. Пусто - машина исправна и снова свободна.
    defect: str | None = Field(default=None, max_length=300)

    _clean = field_validator("defect", mode="before")(_empty_to_none)


class TripOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vehicle_id: int
    vehicle_plate: str
    driver_id: int
    driver_name: str
    co_driver_id: int | None
    co_driver_name: str | None
    mode: str
    booking_id: int | None
    purpose: str
    status: str
    started_at: LocalDateTime
    planned_end: LocalDateTime | None
    finished_at: LocalDateTime | None
    distance_km: float | None
    odometer_start: float | None
    odometer_end: float | None
    medic: str | None
    inspector: str | None
    defect: str | None
    created_by: str
    finished_by: str | None
    late_minutes: int = 0  # насколько позже плана вернулась (или уже опаздывает)


class BookingCreate(BaseModel):
    client_name: str = Field(min_length=2, max_length=150)
    client_phone: str = Field(min_length=5, max_length=30)
    purpose: str = Field(min_length=1, max_length=300)
    category: Category
    planned_start: datetime
    planned_end: datetime
    mode: Mode = "single"
    vehicle_id: int | None = None  # можно назначить сразу или позже
    driver_id: int | None = None
    co_driver_id: int | None = None


class BookingUpdate(BaseModel):
    """Изменение заявки: перенос времени, смена машины или водителя, данные клиента.

    Чтобы снять назначение, передайте vehicle_id и driver_id равными null вместе с unassign=true.
    """
    client_name: str | None = Field(default=None, min_length=2, max_length=150)
    client_phone: str | None = Field(default=None, min_length=5, max_length=30)
    purpose: str | None = Field(default=None, min_length=1, max_length=300)
    category: Category | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    mode: Mode | None = None
    remove_co_driver: bool = False
    vehicle_id: int | None = None
    driver_id: int | None = None
    co_driver_id: int | None = None
    unassign: bool = False


class BookingCancel(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class BookingStart(Prechecks):
    at: datetime | None = None


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_name: str
    client_phone: str
    purpose: str
    category: str
    planned_start: LocalDateTime
    planned_end: LocalDateTime
    vehicle_id: int | None
    vehicle_plate: str | None
    driver_id: int | None
    driver_name: str | None
    mode: str
    co_driver_id: int | None
    co_driver_name: str | None
    status: str
    trip_id: int | None
    cancel_reason: str | None
    created_by: str
    updated_by: str | None
    warnings: list[str] = []
