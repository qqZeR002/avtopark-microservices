"""Сервис отчётов: использование машин, рабочее время водителей (ФТ-11, ФТ-12) и журнал (ФТ-18)."""
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import calc, fleet_client, journal
from .db import SessionLocal, create_tables, get_db
from .messaging import start_consumer
from .models import JournalEntry, ServiceFact, TripFact
from .timeutil import BUSINESS_TZ, is_workday, now_utc, to_local

logging.basicConfig(level=logging.INFO)


def parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def handle_event(event: dict):
    """Записываем факт и строку журнала. Повторное событие просто перезапишет те же данные."""
    event_type, data = event["type"], event["data"]
    with SessionLocal() as db:
        if event_type.startswith("trip."):
            fact = db.get(TripFact, data["trip_id"]) or TripFact(trip_id=data["trip_id"])
            fact.vehicle_id = data["vehicle_id"]
            fact.vehicle_plate = data["vehicle_plate"]
            fact.driver_id = data["driver_id"]
            fact.driver_name = data["driver_name"]
            fact.co_driver_id = data.get("co_driver_id")
            fact.co_driver_name = data.get("co_driver_name")
            fact.started_at = parse_time(data["started_at"])
            if data["finished_at"]:
                fact.finished_at = parse_time(data["finished_at"])
                fact.distance_km = data["distance_km"]
            db.add(fact)
        elif event_type.startswith("maintenance."):
            fact = db.get(ServiceFact, data["order_id"]) or ServiceFact(order_id=data["order_id"])
            fact.vehicle_id = data["vehicle_id"]
            fact.vehicle_plate = data["vehicle_plate"]
            fact.created_at = parse_time(data["created_at"])
            fact.blocking = data.get("blocking", True)
            # события могут прийти не по порядку: уже известное время не стираем
            fact.started_at = parse_time(data["started_at"]) or fact.started_at
            fact.finished_at = parse_time(data["finished_at"]) or fact.finished_at
            db.add(fact)

        if db.get(JournalEntry, event["event_id"]) is None:
            db.add(JournalEntry(
                event_id=event["event_id"], event_type=event_type,
                happened_at=journal.event_moment(event),
                recorded_at=datetime.fromisoformat(event["at"]) if event.get("at") else now_utc(),
                by=data.get("by"), text=journal.describe(event_type, data),
                booking_id=data.get("booking_id"), trip_id=data.get("trip_id"),
                order_id=data.get("order_id"), vehicle_id=data.get("vehicle_id"),
                driver_id=data.get("driver_id"),
            ))
        db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables(upgrades=(
        "ALTER TABLE service_facts ADD COLUMN IF NOT EXISTS blocking BOOLEAN NOT NULL DEFAULT true",
        "ALTER TABLE journal ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMPTZ",
        "ALTER TABLE trip_facts ADD COLUMN IF NOT EXISTS co_driver_id INTEGER",
        "ALTER TABLE trip_facts ADD COLUMN IF NOT EXISTS co_driver_name VARCHAR(150)",
    ))
    start_consumer("reports.all-events", handle_event)
    yield


app = FastAPI(title="Автопарк: отчёты", lifespan=lifespan)


def period_bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Период задаётся датами включительно, по времени автопарка."""
    if date_to < date_from:
        raise HTTPException(400, "Конец периода раньше начала")
    start = datetime.combine(date_from, time.min, tzinfo=BUSINESS_TZ)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ)
    return start, end


def trips_in_period(db: Session, start: datetime, end: datetime) -> list[TripFact]:
    """Поездки, которые хотя бы частью попали в период (незакрытые - тоже)."""
    query = select(TripFact).where(
        TripFact.started_at < end,
        or_(TripFact.finished_at.is_(None), TripFact.finished_at >= start),
    )
    return db.scalars(query).all()


def services_in_period(db: Session, start: datetime, end: datetime) -> list[ServiceFact]:
    """Заявки, у которых ожидание или работа механика попали в период."""
    query = select(ServiceFact).where(
        ServiceFact.created_at < end,
        or_(ServiceFact.finished_at.is_(None), ServiceFact.finished_at >= start),
    )
    return db.scalars(query).all()


@app.get("/health")
def health():
    return {"status": "ok", "service": "reports"}


@app.get("/vehicles")
def vehicles_report(date_from: date = Query(alias="from"), date_to: date = Query(alias="to"),
                    db: Session = Depends(get_db)):
    start, end = period_bounds(date_from, date_to)
    trips = trips_in_period(db, start, end)
    services = services_in_period(db, start, end)
    windows = calc.work_windows(start, end, BUSINESS_TZ, is_workday)
    return {
        "from": date_from, "to": date_to,
        "work_hours": round(sum((b - a).total_seconds() / 3600 for a, b in windows), 1),
        "rows": calc.add_idle(
            calc.vehicle_report(trips, services, start, end, now_utc(), windows),
            fleet_client.items("vehicles"), "vehicle_id",
            lambda v: {"vehicle_id": v["id"], "vehicle_plate": v["plate"], "trips_count": 0, "distance_km": 0.0,
                       "hours_on_trips": 0.0, "hours_waiting_service": 0.0, "hours_in_service": 0.0,
                       "utilization_percent": 0.0, "work_utilization_percent": 0.0 if windows else None}),
    }


@app.get("/drivers")
def drivers_report(date_from: date = Query(alias="from"), date_to: date = Query(alias="to"),
                   db: Session = Depends(get_db)):
    start, end = period_bounds(date_from, date_to)
    trips = trips_in_period(db, start, end)
    return {
        "from": date_from, "to": date_to,
        "rows": calc.add_idle(
            calc.driver_report(trips, start, end, now_utc(), BUSINESS_TZ),
            fleet_client.items("drivers"), "driver_id",
            lambda d: {"driver_id": d["id"], "driver_name": d["full_name"], "trips_count": 0,
                       "hours_worked": 0.0, "distance_km": 0.0, "hours_by_day": {}}),
    }


@app.get("/journal")
def journal_entries(date_from: date | None = Query(default=None, alias="from"),
                    date_to: date | None = Query(default=None, alias="to"),
                    kind: str | None = None, booking_id: int | None = None,
                    vehicle_id: int | None = None, limit: int = Query(default=300, le=2000),
                    db: Session = Depends(get_db)):
    """ФТ-18: журнал событий, новые сверху. kind - booking, trip или maintenance."""
    query = select(JournalEntry).order_by(JournalEntry.happened_at.desc()).limit(limit)
    if date_from:
        query = query.where(JournalEntry.happened_at >= datetime.combine(date_from, time.min, tzinfo=BUSINESS_TZ))
    if date_to:
        next_day = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ)
        query = query.where(JournalEntry.happened_at < next_day)
    if kind:
        query = query.where(JournalEntry.event_type.startswith(kind + "."))
    if booking_id:
        query = query.where(JournalEntry.booking_id == booking_id)
    if vehicle_id:
        query = query.where(JournalEntry.vehicle_id == vehicle_id)
    return [{
        "at": to_local(entry.happened_at).isoformat(timespec="seconds"),
        "recorded_at": to_local(entry.recorded_at).isoformat(timespec="seconds") if entry.recorded_at else None,
        "type": entry.event_type, "by": entry.by or "система", "text": entry.text,
        "booking_id": entry.booking_id, "trip_id": entry.trip_id, "order_id": entry.order_id,
    } for entry in db.scalars(query).all()]
