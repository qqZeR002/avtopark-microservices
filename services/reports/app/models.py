"""Таблицы сервиса отчётов.

Сервис не ходит в чужие базы: он слушает события и складывает у себя
только то, что нужно для отчётов.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class TripFact(Base):
    __tablename__ = "trip_facts"

    trip_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    vehicle_id: Mapped[int] = mapped_column(index=True)
    vehicle_plate: Mapped[str] = mapped_column(String(20))
    driver_id: Mapped[int] = mapped_column(index=True)
    driver_name: Mapped[str] = mapped_column(String(150))
    co_driver_id: Mapped[int | None] = mapped_column(index=True)  # второй водитель
    co_driver_name: Mapped[str | None] = mapped_column(String(150))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    distance_km: Mapped[float | None] = mapped_column(Float)


class ServiceFact(Base):
    __tablename__ = "service_facts"

    order_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    vehicle_id: Mapped[int] = mapped_column(index=True)
    vehicle_plate: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # когда открыта заявка
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Простой в ожидании механика считаем только там, где машина не могла выезжать
    blocking: Mapped[bool] = mapped_column(Boolean, default=True)


class JournalEntry(Base):
    """Журнал: одна запись на каждое событие системы (ФТ-18)."""
    __tablename__ = "journal"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    happened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # когда внесли в систему
    by: Mapped[str | None] = mapped_column(String(50))  # кто сделал; пусто - система
    text: Mapped[str] = mapped_column(Text)
    booking_id: Mapped[int | None] = mapped_column(index=True)
    trip_id: Mapped[int | None] = mapped_column(index=True)
    order_id: Mapped[int | None] = mapped_column()
    vehicle_id: Mapped[int | None] = mapped_column(index=True)
    driver_id: Mapped[int | None] = mapped_column()
