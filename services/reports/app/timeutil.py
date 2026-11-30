"""Работа со временем.

В базе время хранится в UTC. Сотрудники вводят и видят время автопарка
(часовой пояс задаётся переменной BUSINESS_TZ).
"""
import os
from datetime import date, datetime, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import PlainSerializer

BUSINESS_TZ = ZoneInfo(os.getenv("BUSINESS_TZ", "Europe/Minsk"))

# Нерабочие праздничные дни: "ММ-ДД" повторяется каждый год, "ГГГГ-ММ-ДД" - разовая дата
# (Радуница и другие переходящие праздники). По умолчанию - праздники Беларуси.
HOLIDAYS = [item.strip() for item in os.getenv(
    "HOLIDAYS",
    "01-01,01-02,01-07,03-08,05-01,05-09,07-03,11-07,12-25,2026-04-21,2027-05-11",
).split(",") if item.strip()]


def is_holiday(day: date) -> bool:
    return day.strftime("%m-%d") in HOLIDAYS or day.isoformat() in HOLIDAYS


def is_workday(day: date) -> bool:
    return day.weekday() < 5 and not is_holiday(day)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(moment: datetime | None) -> datetime:
    """Время из запроса -> UTC. Если время не указано, берём текущее.

    Время без часового пояса считаем временем автопарка.
    """
    if moment is None:
        return now_utc()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=BUSINESS_TZ)
    return moment.astimezone(timezone.utc)


def to_local(moment: datetime) -> datetime:
    return moment.astimezone(BUSINESS_TZ)


def is_future(moment: datetime) -> bool:
    """Минута запаса нужна на случай небольшой разницы часов."""
    return moment > now_utc() + timedelta(minutes=1)


def format_local(moment: datetime) -> str:
    return to_local(moment).strftime("%d.%m.%Y %H:%M")


# Тип для ответов API: время показываем в поясе автопарка
LocalDateTime = Annotated[
    datetime,
    PlainSerializer(lambda value: to_local(value).isoformat(timespec="seconds"), return_type=str),
]
