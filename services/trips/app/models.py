"""Таблицы сервиса поездок."""
from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Booking(Base):
    """Заявка клиента на перевозку к определённому времени (ФТ-14 - ФТ-17).

    Состояния: new (записана, машина не назначена) -> assigned (назначены машина и водитель)
    -> in_progress (машина выехала) -> completed. Из new и assigned можно перейти в cancelled,
    а если время заявки прошло, а машина так и не выехала - в expired.
    """
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_name: Mapped[str] = mapped_column(String(150))
    client_phone: Mapped[str] = mapped_column(String(30))
    purpose: Mapped[str] = mapped_column(String(300))  # что и куда везти
    category: Mapped[str] = mapped_column(String(1))    # какая машина нужна
    planned_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    planned_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    vehicle_id: Mapped[int | None] = mapped_column(index=True)
    vehicle_plate: Mapped[str | None] = mapped_column(String(20))
    driver_id: Mapped[int | None] = mapped_column(index=True)
    driver_name: Mapped[str | None] = mapped_column(String(150))
    mode: Mapped[str] = mapped_column(String(10), default="single")  # вид поездки, см. rules.MODES
    co_driver_id: Mapped[int | None] = mapped_column(index=True)
    co_driver_name: Mapped[str | None] = mapped_column(String(150))

    status: Mapped[str] = mapped_column(String(15), default="new")
    trip_id: Mapped[int | None] = mapped_column()
    cancel_reason: Mapped[str | None] = mapped_column(String(300))

    created_by: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(String(50))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Trip(Base):
    __tablename__ = "trips"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Машина и водитель живут в сервисе справочников, здесь только их номера
    # и копии данных, нужные для показа (госномер, ФИО)
    vehicle_id: Mapped[int] = mapped_column(index=True)
    vehicle_plate: Mapped[str] = mapped_column(String(20))
    driver_id: Mapped[int] = mapped_column(index=True)
    driver_name: Mapped[str] = mapped_column(String(150))
    co_driver_id: Mapped[int | None] = mapped_column(index=True)  # второй водитель
    co_driver_name: Mapped[str | None] = mapped_column(String(150))
    mode: Mapped[str] = mapped_column(String(10), default="single")
    booking_id: Mapped[int | None] = mapped_column()  # по какой заявке клиента (если по заявке)

    purpose: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active / finished
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # когда обещали вернуться
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    distance_km: Mapped[float | None] = mapped_column(Float)
    odometer_start: Mapped[float | None] = mapped_column(Float)
    odometer_end: Mapped[float | None] = mapped_column(Float)
    medic: Mapped[str | None] = mapped_column(String(100))
    inspector: Mapped[str | None] = mapped_column(String(100))
    defect: Mapped[str | None] = mapped_column(String(300))  # замечания водителя при возвращении

    created_by: Mapped[str] = mapped_column(String(50))  # кто оформил выезд
    finished_by: Mapped[str | None] = mapped_column(String(50))  # кто принял машину (Ц4)

    __table_args__ = (
        # БП-1 и БП-2 на уровне базы: у водителя и у машины не больше одной
        # открытой поездки, даже если два запроса пришли одновременно
        Index("one_active_trip_per_driver", "driver_id", unique=True,
              postgresql_where=text("status = 'active'")),
        Index("one_active_trip_per_vehicle", "vehicle_id", unique=True,
              postgresql_where=text("status = 'active'")),
    )


class VehicleState(Base):
    """Что сервис поездок знает о техническом состоянии машины (для БП-4)."""
    __tablename__ = "vehicle_state"

    vehicle_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    km_since_to: Mapped[float] = mapped_column(Float, default=0.0)  # пробег после последнего ТО
    last_to_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    free_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # вышла из ремонта
    odometer: Mapped[float | None] = mapped_column(Float)
    to_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Block(Base):
    """Запрет выпуска машины до ремонта (БП-4).

    kind: defect - водитель сообщил о неисправности; repair - механик открыл заявку на ремонт;
    in_service - машина у механика; done - заявка уже выполнена (защита от событий не по порядку).
    """
    __tablename__ = "vehicle_blocks"

    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(15))
    reason: Mapped[str] = mapped_column(String(400))
    trip_id: Mapped[int | None] = mapped_column()
    order_id: Mapped[int | None] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Retired(Base):
    """Машины и водители, которых справочник списывает. Ставится под той же блокировкой,
    под которой назначаются заявки, поэтому списание и назначение не проскочат одновременно."""
    __tablename__ = "retired"

    kind: Mapped[str] = mapped_column(String(10), primary_key=True)  # vehicle / driver
    item_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)


class OutboxEvent(Base):
    """Исходящие события, см. messaging.py."""
    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    event_type: Mapped[str] = mapped_column(String(50))
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
