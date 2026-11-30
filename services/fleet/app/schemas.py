"""Форматы запросов и ответов сервиса справочников."""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BUSINESS_TZ = ZoneInfo(os.getenv("BUSINESS_TZ", "Europe/Minsk"))


def local_today() -> date:
    return datetime.now(BUSINESS_TZ).date()


Category = Literal["B", "C", "D"]


class VehicleCreate(BaseModel):
    plate: str = Field(min_length=3, max_length=20)
    model: str = Field(min_length=1, max_length=100)
    category: Category
    last_to_date: date | None = None  # пусто - ТО пройдено сегодня
    odometer_km: float = Field(default=0, ge=0, le=3_000_000)
    last_to_odometer_km: float | None = Field(default=None, ge=0)  # пусто - ТО на текущем пробеге

    @model_validator(mode="after")
    def to_odometer_not_ahead(self):
        if self.last_to_odometer_km is not None and self.last_to_odometer_km > self.odometer_km:
            raise ValueError("одометр на последнем ТО не может быть больше текущего")
        return self

    @field_validator("last_to_date")
    @classmethod
    def not_in_future(cls, value: date | None) -> date | None:
        if value and value > local_today():
            raise ValueError("дата последнего ТО не может быть в будущем")
        return value

    @field_validator("plate")
    @classmethod
    def normalize_plate(cls, value: str) -> str:
        # "1234 ab-7" и "1234 AB-7" - один и тот же номер
        return " ".join(value.upper().split())


class VehicleUpdate(BaseModel):
    model: str | None = Field(default=None, min_length=1, max_length=100)
    active: bool | None = None


class VehicleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    plate: str
    model: str
    category: str
    active: bool
    last_to_date: date | None
    odometer_km: float | None
    last_to_odometer_km: float | None


class DriverCreate(BaseModel):
    full_name: str = Field(min_length=3, max_length=150)
    license_number: str = Field(min_length=3, max_length=30)
    categories: list[Category] = Field(min_length=1)
    license_valid_until: date

    @field_validator("license_valid_until")
    @classmethod
    def license_not_expired(cls, value: date) -> date:
        if value < local_today():
            raise ValueError("срок действия удостоверения уже истёк")
        return value

    @field_validator("categories")
    @classmethod
    def remove_duplicates(cls, value: list[str]) -> list[str]:
        return sorted(set(value))


class DriverUpdate(BaseModel):
    categories: list[Category] | None = Field(default=None, min_length=1)
    license_valid_until: date | None = None
    active: bool | None = None


class DriverOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    license_number: str
    categories: list[str]
    license_valid_until: date | None
    active: bool
