"""Форматы запросов и ответов сервиса обслуживания."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .timeutil import LocalDateTime


class OrderCreate(BaseModel):
    """Заявка, которую механик открывает сам."""
    vehicle_id: int
    kind: Literal["repair", "to"]
    reason: str = Field(min_length=3, max_length=300)
    at: datetime | None = None  # когда обнаружено; пусто - сейчас


class ServiceStart(BaseModel):
    at: datetime | None = None  # время начала; если не указано - сейчас


class ServiceFinish(BaseModel):
    at: datetime | None = None
    comment: str | None = Field(default=None, max_length=300)


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    trip_id: int | None
    vehicle_id: int
    vehicle_plate: str
    kind: str
    reason: str | None
    blocking: bool
    status: str
    created_at: LocalDateTime
    started_at: LocalDateTime | None
    finished_at: LocalDateTime | None
    created_by: str | None
    mechanic: str | None
    finished_by: str | None
    comment: str | None
