"""Сервис обслуживания: ремонт неисправностей и плановое ТО (ФТ-8 - ФТ-10).

Обслуживание нужно не после каждой поездки, а когда:
- водитель при возвращении сообщил о неисправности - заявка на ремонт, машина не выезжает;
- подходит срок планового ТО по пробегу или по дате - заявка на ТО создаётся заранее;
- механик сам открыл заявку (заметил неисправность, ТО по графику).
"""
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import fleet_client, rules, trips_client
from .db import SessionLocal, create_tables, get_db
from .messaging import add_event, start_consumer, start_publisher
from .models import KINDS, OutboxEvent, ServiceOrder
from .schemas import OrderCreate, OrderOut, ServiceFinish, ServiceStart
from .timeutil import is_future, now_utc, to_utc

logging.basicConfig(level=logging.INFO)


def order_event_data(order: ServiceOrder, by: str | None) -> dict:
    return {
        "order_id": order.id,
        "trip_id": order.trip_id,
        "vehicle_id": order.vehicle_id,
        "vehicle_plate": order.vehicle_plate,
        "kind": order.kind,
        "reason": order.reason,
        "blocking": order.blocking,
        "created_at": order.created_at.isoformat(),
        "started_at": order.started_at.isoformat() if order.started_at else None,
        "finished_at": order.finished_at.isoformat() if order.finished_at else None,
        "comment": order.comment,
        "by": by,
    }


def open_order(db: Session, vehicle_id: int, kind: str) -> ServiceOrder | None:
    return db.scalar(select(ServiceOrder).where(
        ServiceOrder.vehicle_id == vehicle_id, ServiceOrder.kind == kind,
        ServiceOrder.status.in_(("waiting", "in_progress"))))


def add_order(db: Session, by: str | None, **fields) -> ServiceOrder:
    order = ServiceOrder(**fields, created_by=by)
    db.add(order)
    db.flush()
    add_event(db, OutboxEvent, "maintenance.ordered", order_event_data(order, by))
    return order


# ---------- События от сервиса поездок ----------

def handle_event(event: dict):
    """Поездка началась или закончилась. После возвращения создаём заявки, если они нужны."""
    data = event["data"]
    with SessionLocal() as db:
        if event["type"] == "vehicle.to_due":
            if not open_order(db, data["vehicle_id"], "to"):
                due = data.get("due_date")
                add_order(db, None, kind="to", blocking=False, trip_id=None,
                          vehicle_id=data["vehicle_id"], vehicle_plate=data["vehicle_plate"],
                          created_at=now_utc(),
                          reason=f"Подходит плановое ТО: пробег после ТО {data.get('km_since_to')} км"
                                 + (f", срок до {date.fromisoformat(due).strftime('%d.%m.%Y')}" if due else ""))
            db.commit()
            return
        if event["type"] == "trip.started":
            return

        returned_at = datetime.fromisoformat(data["finished_at"])
        common = {"trip_id": data["trip_id"], "vehicle_id": data["vehicle_id"],
                  "vehicle_plate": data["vehicle_plate"], "created_at": returned_at}
        try:
            # БП-3: о неисправности сообщили при возвращении - нужен ремонт
            if data.get("defect"):
                exists = db.scalar(select(ServiceOrder).where(
                    ServiceOrder.trip_id == data["trip_id"], ServiceOrder.kind == "repair"))
                if not exists:
                    add_order(db, None, kind="repair", blocking=True,
                              reason=f"Замечание водителя после поездки №{data['trip_id']}: {data['defect']}",
                              **common)
            # Подходит плановое ТО - заказываем заранее, но машину пока не блокируем
            if data.get("needs_to") and not open_order(db, data["vehicle_id"], "to"):
                add_order(db, None, kind="to", blocking=False,
                          reason=f"Подходит срок планового ТО (пробег после ТО {data.get('km_since_to')} км)",
                          **common)
            db.commit()
        except IntegrityError:
            db.rollback()  # событие пришло повторно, заявки уже есть


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables(upgrades=(
        "ALTER TABLE service_orders ADD COLUMN IF NOT EXISTS finished_by VARCHAR(50)",
        "ALTER TABLE service_orders ADD COLUMN IF NOT EXISTS kind VARCHAR(10) NOT NULL DEFAULT 'repair'",
        "ALTER TABLE service_orders ADD COLUMN IF NOT EXISTS reason VARCHAR(300)",
        "ALTER TABLE service_orders ADD COLUMN IF NOT EXISTS blocking BOOLEAN NOT NULL DEFAULT false",
        "ALTER TABLE service_orders ADD COLUMN IF NOT EXISTS created_by VARCHAR(50)",
        "ALTER TABLE service_orders ALTER COLUMN trip_id DROP NOT NULL",
        "ALTER TABLE service_orders DROP CONSTRAINT IF EXISTS service_orders_trip_id_key",
        "CREATE UNIQUE INDEX IF NOT EXISTS one_order_per_trip_and_kind ON service_orders (trip_id, kind)",
    ))
    start_publisher(SessionLocal, OutboxEvent)
    start_consumer("maintenance.trip-finished", handle_event)
    yield


app = FastAPI(title="Автопарк: обслуживание", lifespan=lifespan)


def find_order(db: Session, order_id: int) -> ServiceOrder:
    order = db.get(ServiceOrder, order_id, with_for_update=True)
    if order is None:
        raise HTTPException(404, "Заявка не найдена")
    return order


@app.get("/health")
def health():
    return {"status": "ok", "service": "maintenance"}


@app.get("/working-hours")
def working_hours():
    return {
        "days": "понедельник - пятница, кроме праздников",
        "from": rules.WORK_START.strftime("%H:%M"),
        "to": rules.WORK_END.strftime("%H:%M"),
        "open_now": rules.is_working_time(now_utc()),
    }


@app.get("/orders", response_model=list[OrderOut])
def list_orders(status: str | None = None, vehicle_id: int | None = None, kind: str | None = None,
                db: Session = Depends(get_db)):
    query = select(ServiceOrder).order_by(ServiceOrder.created_at.desc())
    if status:
        query = query.where(ServiceOrder.status.in_(status.split(",")))
    if vehicle_id:
        query = query.where(ServiceOrder.vehicle_id == vehicle_id)
    if kind:
        query = query.where(ServiceOrder.kind == kind)
    return db.scalars(query).all()


@app.post("/orders", response_model=OrderOut, status_code=201)
def create_order(body: OrderCreate, x_user: str = Header(default="unknown"),
                 db: Session = Depends(get_db)):
    """Механик сам открывает заявку: заметил неисправность или ставит ТО по графику."""
    moment = to_utc(body.at)
    if is_future(moment):
        raise HTTPException(409, "Время не может быть в будущем")
    vehicle = fleet_client.get_vehicle(body.vehicle_id)
    if open_order(db, vehicle["id"], body.kind):
        raise HTTPException(409, f"По машине {vehicle['plate']} уже есть открытая заявка "
                                 f"на {KINDS[body.kind]}")
    order = add_order(db, x_user, vehicle_id=vehicle["id"], vehicle_plate=vehicle["plate"],
                      kind=body.kind, reason=body.reason.strip(),
                      blocking=body.kind == "repair",  # с неисправностью машину не выпускают
                      created_at=moment)
    db.commit()
    return order


@app.post("/orders/{order_id}/start", response_model=OrderOut)
def start_service(order_id: int, body: ServiceStart, x_user: str = Header(default="unknown"),
                  db: Session = Depends(get_db)):
    order = find_order(db, order_id)
    moment = to_utc(body.at)
    problem = rules.check_service_start(order, moment, trips_client.trips_of(order.vehicle_id), now_utc())
    if problem:
        raise HTTPException(409, problem)

    order.status = "in_progress"
    order.started_at = moment
    order.mechanic = x_user
    # По этому событию сервис поездок не выпустит машину, пока она у механика
    add_event(db, OutboxEvent, "maintenance.started", order_event_data(order, x_user))
    db.commit()
    return order


@app.post("/orders/{order_id}/finish", response_model=OrderOut)
def finish_service(order_id: int, body: ServiceFinish, x_user: str = Header(default="unknown"),
                   db: Session = Depends(get_db)):
    order = find_order(db, order_id)
    moment = to_utc(body.at)
    problem = rules.check_service_finish(order, moment, trips_client.trips_of(order.vehicle_id))
    if problem:
        raise HTTPException(409, problem)

    order.status = "done"
    order.finished_at = moment
    order.comment = body.comment
    order.finished_by = x_user
    # По этому событию сервис поездок снимет запрет с машины, а после ТО обнулит пробег
    add_event(db, OutboxEvent, "maintenance.completed", order_event_data(order, x_user))
    db.commit()
    return order
