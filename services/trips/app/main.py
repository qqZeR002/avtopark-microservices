"""Сервис поездок: заявки клиентов, выпуск машин, приём их обратно и допуск к работе.

ФТ-5 - ФТ-7 (поездки), ФТ-14 - ФТ-17 (заявки клиентов).
"""
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import fleet_client, maintenance_client, rules
from .db import SessionLocal, create_tables, get_db
from .messaging import add_event, start_consumer, start_publisher
from .models import Block, Booking, OutboxEvent, Retired, Trip, VehicleState
from .rules import Busy, Situation
from .schemas import (BookingCancel, BookingCreate, BookingOut, BookingStart, BookingUpdate,
                      TripFinish, TripOut, TripStart)
from .timeutil import format_local, now_utc, to_local, to_utc

logging.basicConfig(level=logging.INFO)

HOUSEKEEPING_SECONDS = int(os.getenv("HOUSEKEEPING_SECONDS", "60"))


# ---------- События от сервиса обслуживания ----------

def handle_event(event: dict):
    """Механик открыл заявку, начал или закончил работу - меняем допуск машины (БП-4).

    Обработчик переносит повторную доставку и события не по порядку.
    """
    data = event["data"]
    order_id = data["order_id"]
    with SessionLocal() as db:
        known = db.scalars(select(Block).where(Block.order_id == order_id)).all()
        finished = any(block.kind == "done" for block in known)

        if event["type"] == "maintenance.ordered" and data.get("blocking") and not finished:
            defect = None
            if data.get("trip_id"):
                defect = db.scalar(select(Block).where(Block.trip_id == data["trip_id"],
                                                       Block.kind == "defect"))
            if defect is not None:
                defect.order_id = order_id  # неисправность из поездки теперь в работе у механика
            elif not known:
                db.add(Block(vehicle_id=data["vehicle_id"], kind="repair", order_id=order_id,
                             reason=f"Механик открыл заявку на ремонт №{order_id}: {data.get('reason') or ''}"))

        elif event["type"] == "maintenance.started" and not finished:
            if not any(block.kind == "in_service" for block in known):
                db.add(Block(vehicle_id=data["vehicle_id"], kind="in_service", order_id=order_id,
                             reason=f"Машина на обслуживании у механика (заявка №{order_id})"))

        elif event["type"] == "maintenance.completed" and not finished:
            done_at = datetime.fromisoformat(data["finished_at"])
            linked = [Block.order_id == order_id]
            if data.get("trip_id"):
                linked.append((Block.trip_id == data["trip_id"]) & (Block.kind == "defect"))
            for block in db.scalars(select(Block).where(or_(*linked), Block.cleared_at.is_(None))):
                block.cleared_at = done_at
            db.add(Block(vehicle_id=data["vehicle_id"], kind="done", order_id=order_id,
                         reason="заявка выполнена", cleared_at=done_at))
            state = vehicle_state(db, data["vehicle_id"])
            state.free_from = max(filter(None, [state.free_from, done_at]))
            if data.get("kind") == "to":
                # ТО могли отметить задним числом: всё, что машина проехала после него, уже в счёт
                state.km_since_to = db.scalar(select(func.coalesce(func.sum(Trip.distance_km), 0.0)).where(
                    Trip.vehicle_id == data["vehicle_id"], Trip.finished_at > done_at))
                state.last_to_at = max(filter(None, [state.last_to_at, done_at]))
                state.to_requested_at = None
        db.commit()


def expire_bookings(db: Session, now: datetime):
    overdue = db.scalars(select(Booking).where(
        Booking.status.in_(("new", "assigned")), Booking.planned_end <= now).with_for_update()).all()
    for booking in overdue:
        booking.status = "expired"
        booking.updated_at = now
        add_event(db, OutboxEvent, "booking.expired", booking_event_data(booking, None))


def request_due_to(db: Session, now: datetime):
    """Заявка на ТО и для машины, которая стоит: срок по дате истекает и без поездок."""
    try:
        vehicles = fleet_client.list_vehicles()
    except HTTPException:
        return
    for vehicle in vehicles:
        if not vehicle["active"]:
            continue
        state = init_state(db, vehicle)
        if state.to_requested_at is None and rules.needs_to_soon(
                state.km_since_to, vehicle, state.last_to_at, now):
            state.to_requested_at = now
            due = rules.to_due_date(vehicle, state.last_to_at)
            add_event(db, OutboxEvent, "vehicle.to_due", {
                "vehicle_id": vehicle["id"], "vehicle_plate": vehicle["plate"],
                "km_since_to": round(state.km_since_to, 1),
                "due_date": due.isoformat() if due else None, "by": None,
            })


def housekeeping_loop():
    while True:
        try:
            with SessionLocal() as db:
                now = now_utc()
                expire_bookings(db, now)
                request_due_to(db, now)
                db.commit()
        except Exception:
            logging.getLogger(__name__).exception("Плановая проверка не удалась")
        time.sleep(HOUSEKEEPING_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables(upgrades=(
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS finished_by VARCHAR(50)",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS booking_id INTEGER",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS planned_end TIMESTAMPTZ",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS defect VARCHAR(300)",
        "ALTER TABLE trips ALTER COLUMN purpose TYPE VARCHAR(300)",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS odometer_start DOUBLE PRECISION",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS odometer_end DOUBLE PRECISION",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS medic VARCHAR(100)",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS inspector VARCHAR(100)",
        "ALTER TABLE vehicle_state ADD COLUMN IF NOT EXISTS odometer DOUBLE PRECISION",
        "ALTER TABLE vehicle_state ADD COLUMN IF NOT EXISTS to_requested_at TIMESTAMPTZ",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS co_driver_id INTEGER",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS co_driver_name VARCHAR(150)",
        "ALTER TABLE trips ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'single'",
        "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS co_driver_id INTEGER",
        "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS co_driver_name VARCHAR(150)",
        "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'single'",
    ))
    start_publisher(SessionLocal, OutboxEvent)
    start_consumer("trips.maintenance-completed", handle_event)
    threading.Thread(target=housekeeping_loop, daemon=True).start()
    yield


app = FastAPI(title="Автопарк: поездки и заявки клиентов", lifespan=lifespan)


# ---------- Вспомогательное ----------

def lock(db: Session, vehicle_id: int | None = None, driver_id: int | None = None,
         co_driver_id: int | None = None):
    """НФТ-4: пока одна транзакция проверяет и меняет занятость машины и водителей,
    вторая с той же машиной или тем же водителем ждёт. Порядок всегда: машина, потом водители
    по возрастанию номера, чтобы две транзакции не ждали друг друга."""
    if vehicle_id:
        db.execute(text("SELECT pg_advisory_xact_lock(1, :id)"), {"id": vehicle_id})
    for item in sorted({d for d in (driver_id, co_driver_id) if d}):
        db.execute(text("SELECT pg_advisory_xact_lock(2, :id)"), {"id": item})


def as_driver(column_main, column_co, driver_id: int):
    """Водитель занят и как основной, и как второй водитель."""
    return or_(column_main == driver_id, column_co == driver_id)


def vehicle_state(db: Session, vehicle_id: int) -> VehicleState:
    state = db.get(VehicleState, vehicle_id)
    if state is None:
        state = VehicleState(vehicle_id=vehicle_id, km_since_to=0.0)
        db.add(state)
    return state


def init_state(db: Session, vehicle: dict) -> VehicleState:
    """Пробег и одометр машины при первой встрече берутся из справочника."""
    state = vehicle_state(db, vehicle["id"])
    if state.odometer is None:
        odometer = vehicle.get("odometer_km") or 0.0
        state.odometer = odometer
        if state.last_to_at is None:
            baseline = vehicle.get("last_to_odometer_km")
            baseline = odometer if baseline is None else baseline
            state.km_since_to = (state.km_since_to or 0.0) + max(0.0, odometer - baseline)
    return state


def check_departure(db: Session, vehicle: dict, driver: dict, co_driver: dict | None, mode: str,
                    moment: datetime, planned_end: datetime, checks,
                    exclude_booking: int | None = None) -> str | None:
    """Все проверки выпуска на линию для машины, водителя и второго водителя."""
    now = now_utc()
    situation = build_situation(db, vehicle, driver, now, exclude_booking=exclude_booking, around=moment)
    problem = rules.check_trip_start(situation, moment, planned_end, mode, co_driver is not None)
    if not problem and co_driver:
        co = build_situation(db, vehicle, co_driver, now, exclude_booking=exclude_booking, around=moment)
        problem = rules.check_co_driver(co, driver["id"], moment, planned_end, mode, trip_start=True)
    return problem or rules.check_prechecks(checks.medic, checks.inspector) or maintenance_problem(vehicle)


def maintenance_problem(vehicle: dict) -> str | None:
    """Ремонт, открытый механиком, и работа у механика не должны зависеть от доставки событий:
    перед выпуском спрашиваем сервис обслуживания напрямую. Недоступен - не выпускаем."""
    reasons = maintenance_client.blocking_orders(vehicle["id"])
    if reasons:
        return f"Машина {vehicle['plate']} не допущена к выезду: " + "; ".join(reasons)
    return None


def active_trip(db: Session, column, value) -> Trip | None:
    return db.scalar(select(Trip).where(column == value, Trip.status == "active"))


def expected_end(trip: Trip, now: datetime) -> datetime:
    """До какого времени машина и водитель заняты поездкой. Опоздание продлевает занятость."""
    return max(trip.planned_end or now, now)


def late_minutes(trip: Trip, now: datetime) -> int:
    if trip.planned_end is None:
        return 0
    end = trip.finished_at or now
    return max(0, int((end - trip.planned_end).total_seconds() // 60))


def trip_out(trip: Trip) -> Trip:
    trip.late_minutes = late_minutes(trip, now_utc())
    return trip


def build_situation(db: Session, vehicle: dict, driver: dict, now: datetime,
                    exclude_booking: int | None = None, trips_are_busy: bool = False,
                    around: datetime | None = None) -> Situation:
    """Собирает всё, что нужно правилам, про конкретные машину и водителя.

    around - начало проверяемого отрезка: для лимита часов берутся поездки водителя
    за соседние дни (поездку можно оформить задним числом)."""
    vid, did = vehicle["id"], driver["id"]
    if vid and db.get(Retired, ("vehicle", vid)):
        vehicle = {**vehicle, "active": False}
    if did and db.get(Retired, ("driver", did)):
        driver = {**driver, "active": False}
    state = init_state(db, vehicle) if vid else None
    vehicle_trip = active_trip(db, Trip.vehicle_id, vid)
    on_trip = as_driver(Trip.driver_id, Trip.co_driver_id, did)
    driver_trip = db.scalar(select(Trip).where(on_trip, Trip.status == "active"))
    last_vehicle_finish = db.scalar(select(func.max(Trip.finished_at)).where(Trip.vehicle_id == vid))
    last_driver_finish = db.scalar(select(func.max(Trip.finished_at)).where(on_trip))

    def bookings_of(condition):
        query = select(Booking).where(condition, Booking.status == "assigned")
        if exclude_booking:
            query = query.where(Booking.id != exclude_booking)
        return db.scalars(query).all()

    def busy(items, trip):
        result = [Busy(b.planned_start, b.planned_end, f"заявка №{b.id} ({b.client_name})") for b in items]
        if trips_are_busy and trip is not None:
            result.append(Busy(trip.started_at, expected_end(trip, now), f"поездка №{trip.id}"))
        return result

    driver_bookings = bookings_of(as_driver(Booking.driver_id, Booking.co_driver_id, did))
    around = around or now
    recent_trips = db.scalars(select(Trip).where(
        on_trip, Trip.started_at > around - timedelta(days=rules.MAX_MULTIDAY_DAYS + 2),
        Trip.started_at < around + timedelta(days=3))).all()
    driver_work = [rules.work_item(t.started_at, t.finished_at or expected_end(t, now), t.mode or "single",
                                   t.co_driver_id is not None) for t in recent_trips]
    driver_work += [rules.work_item(b.planned_start, b.planned_end, b.mode or "single", b.co_driver_id is not None)
                    for b in driver_bookings]

    return Situation(
        vehicle=vehicle, driver=driver,
        vehicle_trip=vehicle_trip, driver_trip=driver_trip,
        vehicle_free_from=max(filter(None, [last_vehicle_finish, state.free_from if state else None]),
                              default=None),
        driver_free_from=last_driver_finish,
        blocks=[block.reason for block in db.scalars(select(Block).where(
            Block.vehicle_id == vid, Block.cleared_at.is_(None))).all()],
        km_since_to=state.km_since_to if state else 0.0,
        last_to_at=state.last_to_at if state else None,
        vehicle_busy=busy(bookings_of(Booking.vehicle_id == vid), vehicle_trip),
        driver_busy=busy(driver_bookings, driver_trip),
        driver_work=driver_work,
    )


def trip_event_data(trip: Trip, by: str, **extra) -> dict:
    return {
        "trip_id": trip.id,
        "booking_id": trip.booking_id,
        "vehicle_id": trip.vehicle_id,
        "vehicle_plate": trip.vehicle_plate,
        "driver_id": trip.driver_id,
        "driver_name": trip.driver_name,
        "co_driver_id": trip.co_driver_id,
        "co_driver_name": trip.co_driver_name,
        "mode": trip.mode,
        "purpose": trip.purpose,
        "started_at": trip.started_at.isoformat(),
        "planned_end": trip.planned_end.isoformat() if trip.planned_end else None,
        "finished_at": trip.finished_at.isoformat() if trip.finished_at else None,
        "distance_km": trip.distance_km,
        "odometer_start": trip.odometer_start,
        "odometer_end": trip.odometer_end,
        "medic": trip.medic,
        "inspector": trip.inspector,
        "defect": trip.defect,
        "by": by,
        **extra,
    }


def booking_event_data(booking: Booking, by: str | None, **extra) -> dict:
    return {
        "booking_id": booking.id,
        "client_name": booking.client_name,
        "client_phone": booking.client_phone,
        "purpose": booking.purpose,
        "category": booking.category,
        "planned_start": booking.planned_start.isoformat(),
        "planned_end": booking.planned_end.isoformat(),
        "vehicle_id": booking.vehicle_id,
        "vehicle_plate": booking.vehicle_plate,
        "driver_id": booking.driver_id,
        "driver_name": booking.driver_name,
        "co_driver_id": booking.co_driver_id,
        "co_driver_name": booking.co_driver_name,
        "mode": booking.mode,
        "status": booking.status,
        "cancel_reason": booking.cancel_reason,
        "by": by,
        **extra,
    }


def create_trip(db: Session, vehicle: dict, driver: dict, purpose: str, moment: datetime,
                planned_end: datetime, user: str, checks, booking: Booking | None = None,
                co_driver: dict | None = None, mode: str = "single") -> Trip:
    state = init_state(db, vehicle)
    trip = Trip(
        vehicle_id=vehicle["id"], vehicle_plate=vehicle["plate"],
        driver_id=driver["id"], driver_name=driver["full_name"],
        co_driver_id=co_driver["id"] if co_driver else None,
        co_driver_name=co_driver["full_name"] if co_driver else None, mode=mode,
        booking_id=booking.id if booking else None,
        purpose=purpose, started_at=moment, planned_end=planned_end, created_by=user,
        odometer_start=state.odometer, medic=checks.medic.strip(), inspector=checks.inspector.strip(),
    )
    db.add(trip)
    try:
        db.flush()  # получаем номер поездки
    except IntegrityError:
        # Сработал уникальный индекс: параллельный запрос успел раньше
        db.rollback()
        raise HTTPException(409, "Машина или водитель только что были назначены в другую поездку")
    if booking is not None:
        booking.status = "in_progress"
        booking.trip_id = trip.id
    add_event(db, OutboxEvent, "trip.started", trip_event_data(trip, user))
    return trip


@app.get("/health")
def health():
    return {"status": "ok", "service": "trips"}


# ---------- Поездки ----------

@app.get("/trips", response_model=list[TripOut])
def list_trips(status: str | None = None, vehicle_id: int | None = None,
               driver_id: int | None = None, booking_id: int | None = None,
               db: Session = Depends(get_db)):
    query = select(Trip).order_by(Trip.started_at.desc())
    if status:
        query = query.where(Trip.status == status)
    if vehicle_id:
        query = query.where(Trip.vehicle_id == vehicle_id)
    if driver_id:
        query = query.where(Trip.driver_id == driver_id)
    if booking_id:
        query = query.where(Trip.booking_id == booking_id)
    return [trip_out(trip) for trip in db.scalars(query).all()]


@app.post("/trips", response_model=TripOut, status_code=201)
def start_trip(body: TripStart, x_user: str = Header(default="unknown"),
               db: Session = Depends(get_db)):
    """Срочная поездка без заявки клиента. Она тоже не может налезть на чужие брони."""
    moment = to_utc(body.at)
    planned_end = to_utc(body.planned_end)
    vehicle = fleet_client.get_vehicle(body.vehicle_id)
    driver = fleet_client.get_driver(body.driver_id)
    co_driver = fleet_client.get_driver(body.co_driver_id) if body.co_driver_id else None

    lock(db, vehicle["id"], driver["id"], body.co_driver_id)
    problem = check_departure(db, vehicle, driver, co_driver, body.mode, moment, planned_end, body)
    if problem:
        raise HTTPException(409, problem)

    trip = create_trip(db, vehicle, driver, body.purpose, moment, planned_end, x_user, body,
                       co_driver=co_driver, mode=body.mode)
    db.commit()
    return trip_out(trip)


@app.post("/trips/{trip_id}/finish", response_model=TripOut)
def finish_trip(trip_id: int, body: TripFinish, x_user: str = Header(default="unknown"),
                db: Session = Depends(get_db)):
    trip = db.get(Trip, trip_id, with_for_update=True)
    if trip is None:
        raise HTTPException(404, "Поездка не найдена")

    moment = to_utc(body.at)
    if body.odometer_km is not None:
        if trip.odometer_start is None:
            raise HTTPException(409, "У этой поездки не записан одометр при выезде, укажите пробег")
        distance = body.odometer_km - trip.odometer_start
    elif body.distance_km is not None and trip.odometer_start is None:
        distance = body.distance_km
    else:
        raise HTTPException(409, "Укажите показание одометра при возвращении")
    problem = rules.check_trip_finish(trip, moment, distance)
    if problem:
        raise HTTPException(409, problem)
    lock(db, trip.vehicle_id)

    trip.status = "finished"
    trip.finished_at = moment
    trip.distance_km = round(distance, 1)
    if trip.odometer_start is not None:
        trip.odometer_end = trip.odometer_start + distance
    trip.defect = body.defect
    trip.finished_by = x_user

    state = vehicle_state(db, trip.vehicle_id)
    state.km_since_to = (state.km_since_to or 0.0) + distance
    if trip.odometer_end is not None:
        state.odometer = max(state.odometer or 0.0, trip.odometer_end)
    if body.defect:
        # БП-3: о неисправности сообщили - машину нельзя выпускать до ремонта.
        # Блокировка ставится сразу здесь, не дожидаясь сервиса обслуживания.
        db.add(Block(vehicle_id=trip.vehicle_id, kind="defect", trip_id=trip.id,
                     reason=f"После поездки №{trip.id} водитель сообщил о неисправности: {body.defect}"))

    # Справочник нужен только чтобы узнать срок ТО по дате. Если он недоступен,
    # поездка всё равно закрывается (НФТ-3), а срок проверится при следующем выпуске.
    vehicle = fleet_client.try_get_vehicle(trip.vehicle_id) or {}
    needs_to = rules.needs_to_soon(state.km_since_to, vehicle, state.last_to_at, moment)
    if needs_to:
        state.to_requested_at = state.to_requested_at or now_utc()

    if trip.booking_id:
        booking = db.get(Booking, trip.booking_id, with_for_update=True)
        if booking is not None and booking.status == "in_progress":
            booking.status = "completed"

    # По этому событию сервис обслуживания создаст заявку на ремонт и (или) ТО.
    # Поездка и событие сохраняются одной транзакцией.
    add_event(db, OutboxEvent, "trip.finished", trip_event_data(
        trip, x_user, needs_to=needs_to, km_since_to=round(state.km_since_to, 1),
        late_minutes=late_minutes(trip, moment)))
    db.commit()
    return trip_out(trip)


# ---------- Состояние машин и водителей ----------

@app.get("/status")
def current_status(db: Session = Depends(get_db)):
    """Для экрана «Машины»: кто в поездке, какие машины не допущены, когда ТО."""
    now = now_utc()
    vehicles, drivers = {}, {}
    for trip in db.scalars(select(Trip).where(Trip.status == "active")):
        info = {"trip_id": trip.id, "planned_end": format_local(trip.planned_end) if trip.planned_end else None,
                "late_minutes": late_minutes(trip, now)}
        vehicles[trip.vehicle_id] = {"on_trip": info}
        drivers[trip.driver_id] = {"on_trip": info}

    for vehicle in fleet_client.list_vehicles():
        state = init_state(db, vehicle)
        blocks = db.scalars(select(Block).where(Block.vehicle_id == vehicle["id"],
                                                Block.cleared_at.is_(None))).all()
        situation = Situation(vehicle=vehicle, driver={}, blocks=[b.reason for b in blocks],
                              km_since_to=state.km_since_to if state else 0.0,
                              last_to_at=state.last_to_at if state else None)
        due = rules.to_due_date(vehicle, situation.last_to_at)
        vehicles.setdefault(vehicle["id"], {}).update({
            "odometer": round(state.odometer or 0.0, 1),
            "problems": rules.technical_problems(situation, now),
            "km_since_to": round(situation.km_since_to, 1),
            "km_to_next_to": round(rules.TO_INTERVAL_KM - situation.km_since_to, 1),
            "to_due_date": due.isoformat() if due else None,
            "to_soon": rules.needs_to_soon(situation.km_since_to, vehicle, situation.last_to_at, now),
        })
    return {"vehicles": vehicles, "drivers": drivers}


def in_use(db: Session, kind: str, item_id: int) -> tuple[Trip | None, list[Booking]]:
    if kind == "vehicle":
        trip_cond, booking_cond = Trip.vehicle_id == item_id, Booking.vehicle_id == item_id
    else:
        trip_cond = as_driver(Trip.driver_id, Trip.co_driver_id, item_id)
        booking_cond = as_driver(Booking.driver_id, Booking.co_driver_id, item_id)
    trip = db.scalar(select(Trip).where(trip_cond, Trip.status == "active"))
    bookings = db.scalars(select(Booking).where(
        booking_cond, Booking.status == "assigned", Booking.planned_end > now_utc())).all()
    return trip, bookings


@app.post("/usage/retire")
def retire(kind: str, item_id: int, label: str, db: Session = Depends(get_db)):
    """БП-14: справочник списывает машину или увольняет водителя только через эту проверку."""
    if kind not in ("vehicle", "driver"):
        raise HTTPException(400, "kind: vehicle или driver")
    lock(db, item_id if kind == "vehicle" else None, item_id if kind == "driver" else None)
    trip, bookings = in_use(db, kind, item_id)
    if trip:
        raise HTTPException(409, f"Нельзя {label}: идёт поездка №{trip.id}")
    if bookings:
        numbers = ", ".join(f"№{b.id}" for b in bookings)
        raise HTTPException(409, f"Нельзя {label}: есть назначенные заявки клиентов {numbers}. "
                                 "Сначала переназначьте их")
    db.merge(Retired(kind=kind, item_id=item_id))
    db.commit()
    return {"ok": True}


@app.post("/usage/restore")
def restore(kind: str, item_id: int, db: Session = Depends(get_db)):
    row = db.get(Retired, (kind, item_id))
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}


# ---------- Заявки клиентов ----------

def booking_out(booking: Booking, situation: Situation | None, now: datetime) -> BookingOut:
    result = BookingOut.model_validate(booking)
    if booking.status == "assigned":
        result.warnings = rules.booking_warnings(situation, booking.planned_start, now, booking.planned_end)
    elif booking.status == "new" and booking.planned_start < now + timedelta(hours=2):
        result.warnings = ["Скоро начало, а машина и водитель не назначены"]
    return result


def find_booking(db: Session, booking_id: int) -> Booking:
    booking = db.get(Booking, booking_id, with_for_update=True)
    if booking is None:
        raise HTTPException(404, "Заявка не найдена")
    return booking


def assign(db: Session, booking: Booking, vehicle_id: int, driver_id: int, co_driver_id: int | None = None):
    """Закрепляет за заявкой машину и водителей, проверив занятость (БП-12) и правила."""
    vehicle = fleet_client.get_vehicle(vehicle_id)
    driver = fleet_client.get_driver(driver_id)
    co_driver = fleet_client.get_driver(co_driver_id) if co_driver_id else None
    lock(db, vehicle_id, driver_id, co_driver_id)
    now = now_utc()
    start, end = booking.planned_start, booking.planned_end
    situation = build_situation(db, vehicle, driver, now, exclude_booking=booking.id,
                                trips_are_busy=True, around=start)
    problem = rules.check_assignment(situation, booking.category, start, end, booking.mode, co_driver is not None)
    if not problem and co_driver:
        co = build_situation(db, vehicle, co_driver, now, exclude_booking=booking.id, trips_are_busy=True, around=start)
        problem = rules.check_co_driver(co, driver["id"], start, end, booking.mode)
    if problem:
        raise HTTPException(409, problem)
    booking.vehicle_id, booking.vehicle_plate = vehicle["id"], vehicle["plate"]
    booking.driver_id, booking.driver_name = driver["id"], driver["full_name"]
    booking.co_driver_id = co_driver["id"] if co_driver else None
    booking.co_driver_name = co_driver["full_name"] if co_driver else None
    booking.status = "assigned"


@app.get("/bookings", response_model=list[BookingOut])
def list_bookings(status: str | None = None, vehicle_id: int | None = None, driver_id: int | None = None,
                  date_from: str | None = None, date_to: str | None = None,
                  db: Session = Depends(get_db)):
    expire_bookings(db, now_utc())
    db.commit()
    query = select(Booking).order_by(Booking.planned_start)
    if status:
        query = query.where(Booking.status.in_(status.split(",")))
    if vehicle_id:
        query = query.where(Booking.vehicle_id == vehicle_id)
    if driver_id:
        query = query.where(Booking.driver_id == driver_id)
    if date_from:
        query = query.where(Booking.planned_end > to_utc(datetime.fromisoformat(date_from)))
    if date_to:
        query = query.where(Booking.planned_start < to_utc(datetime.fromisoformat(date_to) + timedelta(days=1)))
    bookings = db.scalars(query).all()

    now = now_utc()
    # Предупреждения считаются по свежим данным справочника; если он недоступен - без них
    try:
        vehicles = {v["id"]: v for v in fleet_client.list_vehicles()} if bookings else {}
        drivers = {d["id"]: d for d in fleet_client.list_drivers()} if bookings else {}
    except HTTPException:
        vehicles, drivers = {}, {}
    result = []
    for booking in bookings:
        situation = None
        if booking.status == "assigned" and booking.vehicle_id in vehicles and booking.driver_id in drivers:
            situation = build_situation(db, vehicles[booking.vehicle_id], drivers[booking.driver_id], now,
                                        exclude_booking=booking.id)
        out = booking_out(booking, situation, now)
        co = drivers.get(booking.co_driver_id) if booking.co_driver_id else None
        if booking.status == "assigned" and co:
            if not co["active"]:
                out.warnings.append(f"Второй водитель {co['full_name']} уволен - назначьте другого")
            elif booking.category not in co["categories"]:
                out.warnings.append(f"У второго водителя больше нет категории {booking.category}")
            elif rules.license_problem(co, booking.planned_end):
                out.warnings.append("Второй водитель: " + rules.license_problem(co, booking.planned_end))
        result.append(out)
    return result


@app.post("/bookings", response_model=BookingOut, status_code=201)
def create_booking(body: BookingCreate, x_user: str = Header(default="unknown"),
                   db: Session = Depends(get_db)):
    """ФТ-14: клиент позвонил и записал перевозку на время."""
    start, end = to_utc(body.planned_start), to_utc(body.planned_end)
    problem = rules.check_booking_time(start, end, now_utc(), mode=body.mode)
    if problem:
        raise HTTPException(409, problem)
    if (body.vehicle_id is None) != (body.driver_id is None):
        raise HTTPException(409, "Назначьте сразу и машину, и водителя или пока никого")

    booking = Booking(client_name=body.client_name.strip(), client_phone=body.client_phone.strip(),
                      purpose=body.purpose.strip(), category=body.category, mode=body.mode,
                      planned_start=start, planned_end=end, status="new", created_by=x_user)
    if body.vehicle_id is not None:
        # до записи: отказ не займёт номер
        assign(db, booking, body.vehicle_id, body.driver_id, body.co_driver_id)
    db.add(booking)
    db.flush()
    add_event(db, OutboxEvent, "booking.created", booking_event_data(booking, x_user))
    db.commit()
    return booking_out(booking, None, now_utc())


@app.patch("/bookings/{booking_id}", response_model=BookingOut)
def update_booking(booking_id: int, body: BookingUpdate, x_user: str = Header(default="unknown"),
                   db: Session = Depends(get_db)):
    """ФТ-15: перенос времени, смена машины или водителя, правка данных клиента."""
    booking = find_booking(db, booking_id)
    if booking.status not in ("new", "assigned"):
        raise HTTPException(409, "Менять можно только заявку, по которой машина ещё не выехала")

    changes = []
    for field in ("client_name", "client_phone", "purpose"):
        value = getattr(body, field)
        if value is not None and value.strip() != getattr(booking, field):
            setattr(booking, field, value.strip())
            changes.append(field)

    time_changed = False
    if body.mode is not None and body.mode != booking.mode:
        booking.mode = body.mode
        time_changed = True  # другой вид поездки - другие пределы
        changes.append("mode")
    if body.planned_start is not None or body.planned_end is not None or "mode" in changes:
        start = to_utc(body.planned_start) if body.planned_start else booking.planned_start
        end = to_utc(body.planned_end) if body.planned_end else booking.planned_end
        if (start, end) != (booking.planned_start, booking.planned_end) or "mode" in changes:
            problem = rules.check_booking_time(start, end, now_utc(), start_changed=start != booking.planned_start,
                                               mode=booking.mode)
            if problem:
                raise HTTPException(409, problem)
            booking.planned_start, booking.planned_end = start, end
            time_changed = True
            changes.append("time")
    if body.category is not None and body.category != booking.category:
        booking.category = body.category
        time_changed = True  # категорию тоже надо перепроверить
        changes.append("category")

    co_driver_id = None if body.remove_co_driver or booking.mode == "single" else (
        body.co_driver_id or booking.co_driver_id)
    if body.unassign:
        booking.vehicle_id = booking.vehicle_plate = booking.driver_id = booking.driver_name = None
        booking.co_driver_id = booking.co_driver_name = None
        booking.status = "new"
        changes.append("unassigned")
    elif body.vehicle_id is not None or body.driver_id is not None or body.co_driver_id is not None \
            or body.remove_co_driver:
        vehicle_id = body.vehicle_id or booking.vehicle_id
        driver_id = body.driver_id or booking.driver_id
        if not vehicle_id or not driver_id:
            raise HTTPException(409, "Назначьте и машину, и водителя")
        assign(db, booking, vehicle_id, driver_id, co_driver_id)
        changes.append("assigned")
    elif booking.status == "assigned" and time_changed:
        # Перенесли время или сменили вид поездки - проверяем тех же машину и водителей
        assign(db, booking, booking.vehicle_id, booking.driver_id, co_driver_id)

    if not changes:
        return booking_out(booking, None, now_utc())
    booking.updated_by, booking.updated_at = x_user, now_utc()
    add_event(db, OutboxEvent, "booking.updated", booking_event_data(booking, x_user, changes=changes))
    db.commit()
    return booking_out(booking, None, now_utc())


@app.post("/bookings/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(booking_id: int, body: BookingCancel, x_user: str = Header(default="unknown"),
                   db: Session = Depends(get_db)):
    """ФТ-16: клиент отказался или заявку нельзя выполнить. Причина обязательна."""
    booking = find_booking(db, booking_id)
    if booking.status not in ("new", "assigned"):
        raise HTTPException(409, "Отменить можно только заявку, по которой машина ещё не выехала")
    booking.status = "cancelled"
    booking.cancel_reason = body.reason.strip()
    booking.updated_by, booking.updated_at = x_user, now_utc()
    add_event(db, OutboxEvent, "booking.cancelled", booking_event_data(booking, x_user))
    db.commit()
    return booking_out(booking, None, now_utc())


@app.post("/bookings/{booking_id}/start", response_model=TripOut, status_code=201)
def start_booking(booking_id: int, body: BookingStart, x_user: str = Header(default="unknown"),
                  db: Session = Depends(get_db)):
    """ФТ-17: машина выезжает по заявке. Все правила выпуска проверяются заново."""
    moment = to_utc(body.at)
    booking = find_booking(db, booking_id)
    problem = rules.check_booking_start(booking, moment)
    if problem:
        raise HTTPException(409, problem)
    vehicle = fleet_client.get_vehicle(booking.vehicle_id)
    driver = fleet_client.get_driver(booking.driver_id)
    co_driver = fleet_client.get_driver(booking.co_driver_id) if booking.co_driver_id else None

    lock(db, vehicle["id"], driver["id"], booking.co_driver_id)
    problem = check_departure(db, vehicle, driver, co_driver, booking.mode, moment, booking.planned_end,
                              body, exclude_booking=booking.id)
    if problem:
        raise HTTPException(409, problem)

    trip = create_trip(db, vehicle, driver, f"Заявка №{booking.id}: {booking.purpose}",
                       moment, booking.planned_end, x_user, body, booking=booking,
                       co_driver=co_driver, mode=booking.mode)
    db.commit()
    return trip_out(trip)


def category_situations(db: Session, category: str, now: datetime, around: datetime,
                        exclude_booking: int | None = None, vehicle_id: int | None = None,
                        driver_id: int | None = None) -> tuple[list[Situation], list[Situation]]:
    """Занятость всех подходящих машин и водителей категории, собранная один раз."""
    nobody = {"id": 0, "full_name": "-", "active": True, "categories": [category]}
    any_car = {"id": 0, "plate": "-", "active": True, "category": category}
    vehicles = [build_situation(db, v, nobody, now, exclude_booking, trips_are_busy=True, around=around)
                for v in fleet_client.list_vehicles()
                if v["active"] and v["category"] == category and not db.get(Retired, ("vehicle", v["id"]))
                and (vehicle_id is None or v["id"] == vehicle_id)]
    drivers = [build_situation(db, any_car, d, now, exclude_booking, trips_are_busy=True, around=around)
               for d in fleet_client.list_drivers()
               if d["active"] and category in d["categories"] and not db.get(Retired, ("driver", d["id"]))
               and (driver_id is None or d["id"] == driver_id)]
    return vehicles, drivers


@app.get("/availability")
def availability(start: datetime, end: datetime, category: str, mode: str = "single",
                 two_drivers: bool = False, exclude_booking: int | None = None, db: Session = Depends(get_db)):
    """Подбор: какие машины и водители свободны на [start, end) для категории."""
    start, end, now = to_utc(start), to_utc(end), now_utc()
    problem = rules.check_interval(start, end, "заявки", mode)
    if problem:
        raise HTTPException(400, problem)
    two = two_drivers or mode == "team"
    vehicles, drivers = category_situations(db, category.upper(), now, start, exclude_booking)
    return {
        "vehicles": [{**v.vehicle, "warnings": rules.technical_problems(v, max(start, now))}
                     for v in vehicles if rules.vehicle_free(v, start, end)],
        "drivers": [d.driver for d in drivers if rules.driver_free(d, start, end, mode, two)],
    }


def slot_out(start: datetime, end: datetime, vehicle: Situation, driver: Situation,
             co_driver: Situation | None = None) -> dict:
    return {
        "start": to_local(start).isoformat(timespec="minutes"),
        "end": to_local(end).isoformat(timespec="minutes"),
        "vehicle": {"id": vehicle.vehicle["id"], "plate": vehicle.vehicle["plate"], "model": vehicle.vehicle["model"]},
        "driver": {"id": driver.driver["id"], "full_name": driver.driver["full_name"]},
        "co_driver": ({"id": co_driver.driver["id"], "full_name": co_driver.driver["full_name"]}
                      if co_driver else None),
    }


@app.get("/check-slot")
def check_slot(start: datetime, end: datetime, category: str, mode: str = "single", two_drivers: bool = False,
               vehicle_id: int | None = None, driver_id: int | None = None, exclude_booking: int | None = None,
               db: Session = Depends(get_db)):
    """ФТ-19: получится ли перевозка на это время. Если нет - почему и какое время
    или какой день подойдут (с той же длительностью)."""
    start, end, now = to_utc(start), to_utc(end), now_utc()
    category = category.upper()
    if mode not in rules.MODES:
        raise HTTPException(400, "Неизвестный вид поездки")
    problem = rules.check_interval(start, end, "заявки", mode)
    if problem:
        return {"fits": False, "reason": problem, "pair": None, "same_day": [], "other_days": []}
    vehicles, drivers = category_situations(db, category, now, start, exclude_booking, vehicle_id, driver_id)
    past = start < now - rules.BOOKING_PAST_TOLERANCE
    pair = None if past else rules.find_pair(vehicles, drivers, start, end, mode, two_drivers)
    reason = None
    if past:
        reason = f"Это время уже прошло ({format_local(start)})"
    elif not pair:
        reason = rules.explain_busy(vehicles, drivers, category, start, end, mode, two_drivers)
    same_day, other_days = ([], []) if pair else rules.suggest_slots(
        vehicles, drivers, start, end, now, mode=mode, two_drivers=two_drivers)
    return {
        "fits": bool(pair), "reason": reason,
        "pair": slot_out(start, end, *pair) if pair else None,
        "same_day": [slot_out(*slot) for slot in same_day],
        "other_days": [slot_out(*slot) for slot in other_days],
    }
