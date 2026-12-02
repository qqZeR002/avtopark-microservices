"""Журнал (ФТ-18): человекочитаемая запись о каждом событии системы.

Функции работают с обычными словарями событий, без базы и сети.
"""
from datetime import datetime, timezone

from .timeutil import format_local

KINDS = {"repair": "ремонт", "to": "плановое ТО"}

FIELD_NAMES = {
    "client_name": "клиент", "client_phone": "телефон", "purpose": "описание",
    "time": "время", "category": "категория", "assigned": "машина и водитель",
    "unassigned": "снято назначение",
}


def _time(value: str | None) -> str:
    return format_local(datetime.fromisoformat(value)) if value else "-"


MODES = {"team": "без остановок, два водителя", "multiday": "многодневный рейс с ночным отдыхом"}


def _crew(data: dict) -> str:
    if data.get("vehicle_plate") and data.get("driver_name"):
        crew = f"{data['vehicle_plate']}, водитель {data['driver_name']}"
        if data.get("co_driver_name"):
            crew += f" и {data['co_driver_name']}"
        return crew
    return "машина не назначена"


def _mode(data: dict) -> str:
    return f" ({MODES[data['mode']]})" if data.get("mode") in MODES else ""


def describe(event_type: str, data: dict) -> str:
    """Текст записи журнала для события."""
    if event_type.startswith("booking."):
        head = (f"Заявка №{data['booking_id']} ({data['client_name']}, {data['client_phone']}) "
                f"на {_time(data['planned_start'])} - {_time(data['planned_end'])}")
        if event_type == "booking.created":
            return f"{head}{_mode(data)} записана: {data['purpose']}; {_crew(data)}"
        if event_type == "booking.updated":
            changed = ", ".join(FIELD_NAMES.get(c, c) for c in data.get("changes", []))
            return f"{head} изменена ({changed}); {_crew(data)}"
        if event_type == "booking.cancelled":
            return f"{head} отменена. Причина: {data.get('cancel_reason')}"
        if event_type == "booking.expired":
            return f"{head} не выполнена: время прошло, а машина так и не выехала; {_crew(data)}"

    if event_type == "vehicle.to_due":
        due = f", срок до {data['due_date'][8:10]}.{data['due_date'][5:7]}.{data['due_date'][:4]}" if data.get("due_date") else ""
        return (f"{data['vehicle_plate']}: подходит плановое ТО (пробег после ТО "
                f"{data.get('km_since_to')} км{due}), механику отправлена заявка")

    if event_type == "trip.started":
        source = f" по заявке №{data['booking_id']}" if data.get("booking_id") else " без заявки"
        text = (f"Поездка №{data['trip_id']}{source}{_mode(data)}: выезд {_time(data['started_at'])}, "
                f"{_crew(data)}, вернуться до {_time(data.get('planned_end'))}")
        if data.get("medic"):
            text += f". Медосмотр: {data['medic']}, техосмотр: {data.get('inspector')}"
        return text
    if event_type == "trip.finished":
        text = (f"Поездка №{data['trip_id']} завершена {_time(data['finished_at'])}, "
                f"{data['vehicle_plate']}, пробег {data['distance_km']} км")
        if data.get("late_minutes"):
            text += f", опоздание {data['late_minutes']} мин"
        text += f". Замечания: {data['defect']}" if data.get("defect") else ". Замечаний нет"
        return text

    if event_type.startswith("maintenance."):
        kind = KINDS.get(data.get("kind"), "обслуживание")
        head = f"Заявка механику №{data['order_id']} ({kind}), {data['vehicle_plate']}"
        if event_type == "maintenance.ordered":
            who = "открыта механиком" if data.get("by") else "создана автоматически"
            block = ", машина не выезжает до ремонта" if data.get("blocking") else ""
            return f"{head} {who}: {data.get('reason') or ''}{block}"
        if event_type == "maintenance.started":
            return f"{head}: работа начата {_time(data['started_at'])}"
        if event_type == "maintenance.completed":
            comment = f". Комментарий: {data['comment']}" if data.get("comment") else ""
            return f"{head}: работа завершена {_time(data['finished_at'])}, машина допущена{comment}"

    return event_type


def event_moment(event: dict) -> datetime:
    """Когда произошло событие по словам сотрудника; если не указано - когда записано."""
    data = event["data"]
    candidates = {
        "trip.started": data.get("started_at"),
        "trip.finished": data.get("finished_at"),
        "maintenance.ordered": data.get("created_at"),
        "maintenance.started": data.get("started_at"),
        "maintenance.completed": data.get("finished_at"),
    }
    value = candidates.get(event["type"]) or event.get("at")
    return datetime.fromisoformat(value) if value else datetime.now(timezone.utc)
