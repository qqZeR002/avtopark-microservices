"""Таблицы сервиса обслуживания."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

KINDS = {"repair": "ремонт", "to": "плановое ТО"}


class ServiceOrder(Base):
    """Заявка механику.

    kind: repair - ремонт неисправности (машина не выезжает, пока ремонт не завершён);
          to - плановое ТО по пробегу или сроку.
    Заявку создаёт система (после поездки с замечаниями или когда подходит срок ТО)
    или механик сам (заметил неисправность, плановое ТО по графику).
    """
    __tablename__ = "service_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int | None] = mapped_column()  # после какой поездки (пусто - открыл механик)
    vehicle_id: Mapped[int] = mapped_column(index=True)
    vehicle_plate: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(10), default="repair")
    reason: Mapped[str | None] = mapped_column(String(300))
    blocking: Mapped[bool] = mapped_column(Boolean, default=True)  # запрещает выпуск машины

    status: Mapped[str] = mapped_column(String(15), default="waiting")  # waiting / in_progress / done
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(String(50))  # пусто - создана системой
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mechanic: Mapped[str | None] = mapped_column(String(50))  # кто начал обслуживание
    finished_by: Mapped[str | None] = mapped_column(String(50))  # кто завершил (Ц4)
    comment: Mapped[str | None] = mapped_column(String(300))

    __table_args__ = (
        # по одной поездке - не больше одной заявки каждого вида
        Index("one_order_per_trip_and_kind", "trip_id", "kind", unique=True),
    )


class OutboxEvent(Base):
    """Исходящие события, см. messaging.py."""
    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    event_type: Mapped[str] = mapped_column(String(50))
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
