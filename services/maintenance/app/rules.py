"""Бизнес-правила обслуживания.

Главное правило БП-5: обслуживание проводится только в будни с 8:00 до 17:00.
Функции возвращают текст причины отказа или None, если всё в порядке.
"""
from datetime import datetime, time, timedelta

from .timeutil import format_local, is_future, is_holiday, to_local

WORK_START = time(8, 0)
WORK_END = time(17, 0)


def is_working_time(moment: datetime) -> bool:
    local = to_local(moment)
    is_weekday = local.weekday() < 5  # 0 = понедельник, 5 и 6 = выходные
    return is_weekday and not is_holiday(local.date()) and WORK_START <= local.time() <= WORK_END


def _check_moment(moment: datetime) -> str | None:
    if is_future(moment):
        return "Время не может быть в будущем"
    if not is_working_time(moment):
        return (f"Обслуживание проводится только в рабочие дни с 8:00 до 17:00 (не в выходные и праздники), "
                f"а указано {format_local(moment)}")
    return None


def trip_overlap(order, trips: list[dict], begin: datetime, end: datetime) -> str | None:
    """Машина не может быть у механика и в рейсе одновременно (в том числе задним числом)."""
    for trip in trips:
        started = datetime.fromisoformat(trip["started_at"])
        finished = datetime.fromisoformat(trip["finished_at"]) if trip.get("finished_at") else datetime.max.replace(tzinfo=started.tzinfo)
        if started < end and begin < finished:
            when = (f"с {format_local(started)} по {format_local(finished)}" if trip.get("finished_at")
                    else f"с {format_local(started)}, ещё не вернулась")
            return f"Машина {order.vehicle_plate} в это время была в поездке №{trip['id']} ({when})"
    return None


def check_service_start(order, moment: datetime, trips: list[dict] | None = None,
                        now: datetime | None = None) -> str | None:
    if order.status != "waiting":
        return "Обслуживание по этой заявке уже начато или завершено"
    problem = _check_moment(moment)
    if problem:
        return problem
    # машина должна стоять в парке с начала работы и до сих пор
    problem = trip_overlap(order, trips or [], moment, max(now or moment, moment) + timedelta(seconds=1))
    if problem:
        return problem
    # БП-8: после поездки - не раньше возвращения машины, по заявке механика - не раньше
    # обнаружения. Заявку на ТО, которую система создала заранее, можно выполнить и раньше
    # её создания: ТО могли провести, пока заявка ещё не появилась.
    planned = getattr(order, "trip_id", None) is None and getattr(order, "created_by", None) is None
    if not planned and moment < order.created_at:
        return (f"Обслуживание не может начаться раньше возвращения машины "
                f"({format_local(order.created_at)})")
    return None


def check_service_finish(order, moment: datetime, trips: list[dict] | None = None) -> str | None:
    if order.status != "in_progress":
        return "Завершить можно только начатое обслуживание"
    problem = _check_moment(moment)
    if problem:
        return problem
    if moment <= order.started_at:
        return (f"Окончание должно быть позже начала обслуживания "
                f"({format_local(order.started_at)})")
    return trip_overlap(order, trips or [], order.started_at, moment)
