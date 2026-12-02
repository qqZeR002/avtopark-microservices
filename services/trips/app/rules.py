"""Бизнес-правила выпуска машины, бронирования и допуска машины к работе.

Функции ничего не знают про базу и сеть: получают данные и возвращают
текст причины отказа (или список предупреждений). Поэтому их легко тестировать.

Интервалы времени везде полуоткрытые: [начало, конец).
"""
import os
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .timeutil import BUSINESS_TZ, format_local, is_future, to_local

# Плановое ТО: каждые TO_INTERVAL_KM километров или TO_INTERVAL_DAYS дней (что раньше).
TO_INTERVAL_KM = float(os.getenv("TO_INTERVAL_KM", "10000"))
TO_INTERVAL_DAYS = int(os.getenv("TO_INTERVAL_DAYS", "180"))
# За сколько до срока механику заранее создаётся заявка на ТО (машина при этом ещё ездит).
TO_WARNING_KM = float(os.getenv("TO_WARNING_KM", "1000"))
TO_WARNING_DAYS = int(os.getenv("TO_WARNING_DAYS", "14"))

MAX_DRIVING_HOURS_PER_DAY = float(os.getenv("MAX_DRIVING_HOURS_PER_DAY", "12"))  # БП-11
MAX_AVG_SPEED_KMH = float(os.getenv("MAX_AVG_SPEED_KMH", "90"))
MAX_TRIP_HOURS = MAX_DRIVING_HOURS_PER_DAY  # длиннее одного водителю не выполнить (БП-11)
MIN_REST_HOURS = float(os.getenv("MIN_REST_HOURS", "11"))
MAX_SHIFT_HOURS = float(os.getenv("MAX_SHIFT_HOURS", "13"))
OVERRUN_ALLOWANCE = timedelta(hours=12)
# Виды поездки (БП-17):
#   single   - обычная, один водитель, до 12 ч;
#   team     - без остановок, два водителя ведут по очереди, до 24 ч;
#   multiday - рейс на несколько дней с ночным отдыхом, один или два водителя, до 14 дней.
MAX_TEAM_TRIP_HOURS = float(os.getenv("MAX_TEAM_TRIP_HOURS", "24"))
MAX_MULTIDAY_DAYS = int(os.getenv("MAX_MULTIDAY_DAYS", "14"))
MODES = {"single": "обычная", "team": "без остановок, два водителя", "multiday": "многодневный рейс с ночным отдыхом"}


def mode_limit(mode: str) -> timedelta:
    return {"single": timedelta(hours=MAX_TRIP_HOURS), "team": timedelta(hours=MAX_TEAM_TRIP_HOURS),
            "multiday": timedelta(days=MAX_MULTIDAY_DAYS)}[mode]


def work_item(start: datetime, end: datetime, mode: str = "single", with_co: bool = False) -> tuple:
    """Как поездка нагружает водителя: (начало, конец, доля времени за рулём, предел смены в часах).
    Без остановок вдвоём каждый за рулём половину времени. В многодневном рейсе за рулём
    не больше 12 ч в сутки (половина), с напарником вдвое меньше; рейс сам по себе одна смена."""
    hours = (end - start).total_seconds() / 3600
    if mode == "team":
        return (start, end, 0.5, MAX_TEAM_TRIP_HOURS + 1)
    if mode == "multiday":
        return (start, end, 0.25 if with_co else 0.5, hours + 1)
    return (start, end, 1.0, None)
EARLY_START = timedelta(hours=2)       # по заявке можно выехать не раньше чем за 2 ч до начала
BOOKING_PAST_TOLERANCE = timedelta(minutes=5)


@dataclass
class Busy:
    """Отрезок, когда машина или водитель уже заняты."""
    start: datetime
    end: datetime
    label: str  # "заявка №5" или "поездка №3"


@dataclass
class Situation:
    """Всё, что известно о машине и водителе на момент проверки."""
    vehicle: dict                      # из справочника
    driver: dict                       # из справочника
    vehicle_trip: object | None = None  # открытая поездка машины
    driver_trip: object | None = None   # открытая поездка водителя
    vehicle_free_from: datetime | None = None  # когда машина вернулась / вышла из ремонта
    driver_free_from: datetime | None = None   # когда водитель вернулся из последней поездки
    blocks: list[str] = field(default_factory=list)  # почему машина не допущена (неисправность, ремонт)
    km_since_to: float = 0.0
    last_to_at: datetime | None = None  # последнее ТО по данным механиков
    vehicle_busy: list[Busy] = field(default_factory=list)  # брони машины (кроме проверяемой)
    driver_busy: list[Busy] = field(default_factory=list)   # брони водителя (кроме проверяемой)
    # поездки и брони водителя: (начало, конец) или (начало, конец, доля), доля 0.5 - ехал со сменщиком
    driver_work: list[tuple] = field(default_factory=list)


# ---------- Техническое состояние машины ----------

def last_to_date(vehicle: dict, last_to_at: datetime | None) -> date:
    """Дата последнего ТО: из справочника (при постановке на учёт) или из заявок механиков."""
    registered = date.fromisoformat(vehicle["last_to_date"]) if vehicle.get("last_to_date") else date.min
    serviced = to_local(last_to_at).date() if last_to_at else date.min
    return max(registered, serviced)


def to_due_date(vehicle: dict, last_to_at: datetime | None) -> date | None:
    last = last_to_date(vehicle, last_to_at)
    return None if last == date.min else last + timedelta(days=TO_INTERVAL_DAYS)


def technical_problems(s: Situation, moment: datetime) -> list[str]:
    """БП-4: причины, по которым машину нельзя выпускать. Пустой список - машина исправна."""
    problems = list(s.blocks)
    if s.km_since_to >= TO_INTERVAL_KM:
        problems.append(f"Пробег после ТО {s.km_since_to:.0f} км, плановое ТО нужно каждые "
                        f"{TO_INTERVAL_KM:.0f} км")
    due = to_due_date(s.vehicle, s.last_to_at)
    if due and to_local(moment).date() > due:
        problems.append(f"Срок планового ТО истёк {due.strftime('%d.%m.%Y')}")
    return problems


def needs_to_soon(km_since_to: float, vehicle: dict, last_to_at: datetime | None, moment: datetime) -> bool:
    """Пора заранее заказать ТО: пробег или срок подходят к пределу."""
    if km_since_to >= TO_INTERVAL_KM - TO_WARNING_KM:
        return True
    due = to_due_date(vehicle, last_to_at)
    return bool(due) and to_local(moment).date() >= due - timedelta(days=TO_WARNING_DAYS)


# ---------- Время ----------

def check_interval(start: datetime, end: datetime, what: str, mode: str = "single") -> str | None:
    if end <= start:
        return f"Время окончания {what} должно быть позже начала"
    if end - start > mode_limit(mode):
        subject = {"поездки": "Поездка", "заявки": "Заявка"}.get(what, what.capitalize())
        if mode == "single":
            return (f"{subject} не может длиться больше {MAX_TRIP_HOURS:.0f} часов: столько может работать "
                    "один водитель. Для долгой поездки выберите «без остановок, два водителя» (до "
                    f"{MAX_TEAM_TRIP_HOURS:.0f} ч) или «многодневный рейс с ночным отдыхом»")
        if mode == "team":
            return (f"Без остановок можно ехать не больше {MAX_TEAM_TRIP_HOURS:.0f} часов даже вдвоём. "
                    "Для поездки на несколько дней выберите «многодневный рейс с ночным отдыхом»")
        return f"Многодневный рейс не может длиться больше {MAX_MULTIDAY_DAYS} дней"
    return None


def first_overlap(busy: list[Busy], start: datetime, end: datetime) -> Busy | None:
    return next((item for item in busy if item.start < end and start < item.end), None)


def _overlap(a_start, a_end, b_start, b_end) -> float:
    return max(0.0, (min(a_end, b_end) - max(a_start, b_start)).total_seconds() / 3600)


def _parts(item) -> tuple:
    return (item[0], item[1], item[2] if len(item) > 2 else 1.0, item[3] if len(item) > 3 else None)


def busiest_day(intervals: list[tuple], start: datetime, end: datetime):
    """Самые загруженные скользящие 24 часа, задевающие [start, end).

    Максимум суммы достигается на окне, которое начинается с начала какого-то отрезка
    или заканчивается концом какого-то отрезка, поэтому перебираем только такие окна."""
    day = timedelta(hours=24)
    intervals = [_parts(item) for item in intervals]
    candidates = {t for a, b, _, _ in intervals for t in (a, b - day)}
    best = (0.0, None)
    for window_start in candidates:
        window_end = window_start + day
        if window_end <= start or window_start >= end:
            continue
        hours = sum(_overlap(a, b, window_start, window_end) * w for a, b, w, _ in intervals)
        if hours > best[0]:
            best = (hours, window_start)
    return best


def shift_problem(s: Situation, start: datetime, end: datetime, item: tuple | None = None) -> str | None:
    """БП-11: смена (работа с перерывами короче MIN_REST_HOURS) не длиннее MAX_SHIFT_HOURS,
    значит между сменами всегда не меньше MIN_REST_HOURS отдыха. Поездка без остановок вдвоём
    и многодневный рейс разрешают смену длиннее (свой предел в work_item), но отдых до и после
    всё равно нужен: всё, что ближе 11 ч, сливается со сменой и превышает предел."""
    work = sorted((_parts(i) for i in s.driver_work + [item or (start, end)]), key=lambda x: x[0])
    rest = timedelta(hours=MIN_REST_HOURS)
    a0, b0, _, l0 = work[0]
    shift_start, shift_end, limit, shifts = a0, b0, l0, []
    for a, b, _, own_limit in work[1:]:
        if a - shift_end < rest:
            shift_end = max(shift_end, b)
            limit = max(filter(None, [limit, own_limit]), default=None)
        else:
            shifts.append((shift_start, shift_end, limit))
            shift_start, shift_end, limit = a, b, own_limit
    shifts.append((shift_start, shift_end, limit))
    for a, b, limit in shifts:
        limit = limit or MAX_SHIFT_HOURS
        if a <= start and end <= b and b - a > timedelta(hours=limit):
            return (f"У водителя {s.driver['full_name']} получится смена {format_local(a)} - {format_local(b)} "
                    f"({(b - a).total_seconds() / 3600:.1f} ч) без отдыха {MIN_REST_HOURS:.0f} ч подряд. "
                    f"Смена не длиннее {limit:.0f} ч, между сменами нужен отдых")
    return None


def check_driving_hours(s: Situation, start: datetime, end: datetime, mode: str = "single",
                        with_co: bool = False) -> str | None:
    """БП-11: за любые 24 часа подряд не больше MAX_DRIVING_HOURS_PER_DAY часов за рулём
    и смена не длиннее MAX_SHIFT_HOURS (см. shift_problem)."""
    item = work_item(start, end, mode, with_co)
    hours, window_start = busiest_day(s.driver_work + [item], start, end)
    if hours > MAX_DRIVING_HOURS_PER_DAY + 1e-9:
        return (f"У водителя {s.driver['full_name']} получится {hours:.1f} ч за рулём за 24 часа "
                f"(с {format_local(window_start)}), а можно не больше {MAX_DRIVING_HOURS_PER_DAY:.0f}: "
                "нужен отдых")
    return shift_problem(s, start, end, item)


# ---------- Справочные данные ----------

def license_problem(driver: dict, until: datetime) -> str | None:
    valid = driver.get("license_valid_until")
    if valid and date.fromisoformat(valid) < to_local(until).date():
        return (f"Срок водительского удостоверения {driver['full_name']} истекает "
                f"{date.fromisoformat(valid).strftime('%d.%m.%Y')}, раньше окончания поездки")
    return None


def check_people_and_category(s: Situation, category: str | None = None,
                              until: datetime | None = None) -> str | None:
    vehicle, driver = s.vehicle, s.driver
    # БП-7
    if not vehicle["active"]:
        return f"Машина {vehicle['plate']} списана"
    if not driver["active"]:
        return f"Водитель {driver['full_name']} уволен"
    # заявке нужна машина определённой категории
    if category and vehicle["category"] != category:
        return f"Для заявки нужна машина категории {category}, а {vehicle['plate']} - категории {vehicle['category']}"
    # БП-6
    if vehicle["category"] not in driver["categories"]:
        return (f"У водителя {driver['full_name']} нет категории {vehicle['category']}, "
                f"нужной для машины {vehicle['plate']}")
    return license_problem(driver, until) if until else None


def busy_problem(s: Situation, start: datetime, end: datetime) -> str | None:
    """БП-12: бронь машины и водителя не может пересекаться с другими."""
    clash = first_overlap(s.vehicle_busy, start, end)
    if clash:
        return (f"Машина {s.vehicle['plate']} в это время занята: {clash.label} "
                f"({format_local(clash.start)} - {format_local(clash.end)})")
    clash = first_overlap(s.driver_busy, start, end)
    if clash:
        return (f"Водитель {s.driver['full_name']} в это время занят: {clash.label} "
                f"({format_local(clash.start)} - {format_local(clash.end)})")
    return None


# ---------- Выпуск в поездку ----------

def check_prechecks(medic: str | None, inspector: str | None) -> str | None:
    """БП-16: без предрейсового медосмотра водителя и техосмотра машины на линию не выпускают."""
    if not medic or not medic.strip():
        return "Не отмечен предрейсовый медосмотр водителя (кто провёл)"
    if not inspector or not inspector.strip():
        return "Не отмечен предрейсовый техосмотр машины (кто выпустил на линию)"
    return None


def check_trip_start(s: Situation, moment: datetime, planned_end: datetime, mode: str = "single",
                     with_co: bool = False) -> str | None:
    """Можно ли выпустить машину с водителем в момент moment до planned_end.
    Второго водителя, если он есть, проверяет check_co_driver."""
    # БП-9
    if is_future(moment):
        return "Время выезда не может быть в будущем"
    problem = (check_mode(mode, with_co) or check_interval(moment, planned_end, "поездки", mode)
               or check_people_and_category(s, until=planned_end))
    if problem:
        return problem

    # БП-1
    if s.driver_trip is not None:
        return (f"Водитель {s.driver['full_name']} сейчас в поездке "
                f"на машине {s.driver_trip.vehicle_plate}")
    # БП-2
    if s.vehicle_trip is not None:
        return f"Машина {s.vehicle['plate']} сейчас в поездке"
    # БП-8
    if s.driver_free_from and moment < s.driver_free_from:
        return ("Время выезда раньше, чем водитель вернулся из прошлой поездки "
                f"({format_local(s.driver_free_from)})")

    # БП-4
    problems = technical_problems(s, moment)
    if problems:
        return f"Машина {s.vehicle['plate']} не допущена к выезду: " + "; ".join(problems)
    # БП-8
    if s.vehicle_free_from and moment < s.vehicle_free_from:
        return ("Время выезда раньше, чем машина освободилась "
                f"({format_local(s.vehicle_free_from)})")

    return (busy_problem(s, moment, planned_end)
            or check_driving_hours(s, moment, planned_end, mode, with_co))


def check_mode(mode: str, with_co: bool) -> str | None:
    if mode not in MODES:
        return "Неизвестный вид поездки"
    if mode == "team" and not with_co:
        return "Для поездки без остановок нужен второй водитель"
    if mode == "single" and with_co:
        return "Второй водитель нужен только для поездки без остановок или многодневного рейса"
    return None


def check_co_driver(cs: Situation, main_driver_id: int, start: datetime, end: datetime,
                    mode: str, trip_start: bool = False) -> str | None:
    """Второй водитель (сменщик): те же правила, что для основного, но за рулём он половину времени."""
    if cs.driver["id"] == main_driver_id:
        return "Второй водитель должен быть другим человеком"
    problem = check_people_and_category(cs, until=end)
    if not problem and trip_start:
        if cs.driver_trip is not None:
            problem = f"Водитель {cs.driver['full_name']} сейчас в поездке на машине {cs.driver_trip.vehicle_plate}"
        elif cs.driver_free_from and start < cs.driver_free_from:
            problem = ("Время выезда раньше, чем водитель вернулся из прошлой поездки "
                       f"({format_local(cs.driver_free_from)})")
    if not problem:
        clash = first_overlap(cs.driver_busy, start, end)
        if clash:
            problem = (f"Водитель {cs.driver['full_name']} в это время занят: {clash.label} "
                       f"({format_local(clash.start)} - {format_local(clash.end)})")
    problem = problem or check_driving_hours(cs, start, end, mode, True)
    return f"Второй водитель: {problem}" if problem else None


def check_trip_finish(trip, moment: datetime, distance_km: float) -> str | None:
    if trip.status != "active":
        return "Поездка уже закрыта"
    if is_future(moment):
        return "Время возвращения не может быть в будущем"
    if moment <= trip.started_at:
        return f"Время возвращения должно быть позже выезда ({format_local(trip.started_at)})"
    # БП-9
    if distance_km <= 0:
        return "Показание одометра должно быть больше, чем при выезде"
    hours = (moment - trip.started_at).total_seconds() / 3600
    if trip.planned_end:
        # опоздание на сутки не значит, что машина всё это время ехала
        planned = (trip.planned_end + OVERRUN_ALLOWANCE - trip.started_at).total_seconds() / 3600
        hours = min(hours, max(planned, 0.01))
    if distance_km / hours > MAX_AVG_SPEED_KMH:
        return (f"Пробег {distance_km:.0f} км за {hours:.1f} ч - это {distance_km / hours:.0f} км/ч в среднем, "
                f"больше {MAX_AVG_SPEED_KMH:.0f}. Проверьте одометр и время возвращения")
    return None


# ---------- Заявки клиентов ----------

def check_booking_time(start: datetime, end: datetime, now: datetime, start_changed: bool = True,
                       mode: str = "single") -> str | None:
    """БП-13: заявку нельзя записать или перенести на прошедшее время.
    Если меняется только конец уже начавшейся заявки, проверяется только конец."""
    if start_changed and start < now - BOOKING_PAST_TOLERANCE:
        return f"Нельзя записать заявку на прошедшее время ({format_local(start)})"
    if end <= now:
        return f"Время окончания заявки уже прошло ({format_local(end)})"
    return check_interval(start, end, "заявки", mode)


def check_assignment(s: Situation, category: str, start: datetime, end: datetime, mode: str = "single",
                     with_co: bool = False) -> str | None:
    """Можно ли закрепить машину и водителя за заявкой на [start, end)."""
    return (check_mode(mode, with_co)
            or check_interval(start, end, "заявки", mode)
            or check_people_and_category(s, category, until=end)
            or busy_problem(s, start, end)
            or check_driving_hours(s, start, end, mode, with_co))


def booking_warnings(s: Situation | None, start: datetime, now: datetime, end: datetime | None = None) -> list[str]:
    """Что может сорвать назначенную заявку. Это не запрет, а подсказка диспетчеру."""
    warnings = []
    if start < now:
        warnings.append("Время начала прошло, а машина ещё не выпущена")
    if s is None:
        return warnings
    if not s.vehicle["active"]:
        warnings.append(f"Машина {s.vehicle['plate']} списана - назначьте другую")
    if not s.driver["active"]:
        warnings.append(f"Водитель {s.driver['full_name']} уволен - назначьте другого")
    if s.vehicle["category"] not in s.driver["categories"]:
        warnings.append(f"У водителя больше нет категории {s.vehicle['category']}")
    expired = license_problem(s.driver, end or start)
    if expired:
        warnings.append(expired)
    problems = technical_problems(s, max(start, now))
    if problems:
        warnings.append("Машина сейчас не допущена: " + "; ".join(problems))
    for who, trip in (("Машина", s.vehicle_trip), ("Водитель", s.driver_trip)):
        if trip is not None:
            expected = trip.planned_end or now
            if expected < now:
                warnings.append(f"{who} ещё в поездке №{trip.id}, опаздывает: плановое возвращение "
                                f"было в {format_local(expected)}")
            elif expected > start:
                warnings.append(f"{who} в поездке №{trip.id} до {format_local(expected)}, "
                                "позже начала заявки")
    return warnings


def check_booking_start(booking, moment: datetime) -> str | None:
    """Выезд по заявке. По заявке, которую система уже пометила невыполненной, можно оформить
    выезд задним числом, если он был в её время (диспетчер просто не успел внести)."""
    late_entry = booking.status == "expired" and booking.vehicle_id is not None
    if booking.status != "assigned" and not late_entry:
        if booking.status in ("new", "expired"):
            return "Сначала назначьте машину и водителя"
        return "Заявка уже выполняется, выполнена или отменена"
    if moment < booking.planned_start - EARLY_START:
        return (f"Слишком рано: заявка начинается в {format_local(booking.planned_start)}, "
                "выпустить можно не раньше чем за 2 часа")
    if moment >= booking.planned_end:
        return "Время заявки уже прошло - перенесите её на другое время или отмените"
    return None


# ---------- Подбор времени для заявки ----------

SLOT_STEP = timedelta(minutes=30)
SAME_DAY_SHIFT = timedelta(hours=12)
SEARCH_DAYS = 14


def vehicle_free(vs: Situation, start: datetime, end: datetime) -> bool:
    return first_overlap(vs.vehicle_busy, start, end) is None


def driver_free(ds: Situation, start: datetime, end: datetime, mode: str = "single", with_co: bool = False) -> bool:
    return (first_overlap(ds.driver_busy, start, end) is None
            and not check_driving_hours(ds, start, end, mode, with_co)
            and not license_problem(ds.driver, end))


def find_pair(vehicles: list[Situation], drivers: list[Situation], start: datetime, end: datetime,
              mode: str = "single", two_drivers: bool = False):
    """Свободные машина, водитель и (если нужен) второй водитель на [start, end) или None.
    vehicles и drivers уже отобраны по категории и собраны заранее."""
    two = two_drivers or mode == "team"
    if check_interval(start, end, "поездки", mode):
        return None
    vehicle = next((v for v in vehicles if vehicle_free(v, start, end)), None)
    free = [d for d in drivers if driver_free(d, start, end, mode, two)]
    if not vehicle or len(free) < (2 if two else 1):
        return None
    return vehicle, free[0], free[1] if two else None


def explain_busy(vehicles: list[Situation], drivers: list[Situation], category: str,
                 start: datetime, end: datetime, mode: str = "single", two_drivers: bool = False) -> str:
    two = two_drivers or mode == "team"
    problem = check_interval(start, end, "поездка", mode)
    if problem:
        return problem
    if not vehicles:
        return f"В парке нет подходящих машин категории {category}"
    if not drivers:
        return f"Нет подходящих водителей с категорией {category}"
    if not any(vehicle_free(v, start, end) for v in vehicles):
        return f"Все подходящие машины категории {category} ({len(vehicles)}) в это время заняты"
    free = [d for d in drivers if driver_free(d, start, end, mode, two)]
    if two and len(free) == 1:
        return f"Свободен только один водитель с категорией {category} ({free[0].driver['full_name']}), а нужно два"
    return (f"Все подходящие водители с категорией {category} ({len(drivers)}) в это время заняты, "
            "им нужен отдых или у них истекают права")


def candidate_starts(start: datetime, now: datetime) -> tuple[list[datetime], list[datetime]]:
    """Другое время в тот же день (ближайшее сначала) и то же время в другие дни."""
    day = to_local(start).date()
    same_day = []
    steps = int(SAME_DAY_SHIFT / SLOT_STEP)
    for k in range(1, steps + 1):
        for sign in (1, -1):
            moment = start + sign * k * SLOT_STEP
            if to_local(moment).date() == day and moment >= now:
                same_day.append(moment)
    other_days = []
    for k in range(1, SEARCH_DAYS + 1):
        for sign in (1, -1):
            moment = start + sign * timedelta(days=k)
            if moment >= now:
                other_days.append(moment)
    return same_day, other_days


def suggest_slots(vehicles: list[Situation], drivers: list[Situation], start: datetime, end: datetime,
                  now: datetime, limit: int = 3, mode: str = "single", two_drivers: bool = False) -> tuple[list, list]:
    duration = end - start
    same_day, other_days = candidate_starts(start, now)
    found = ([], [])
    for result, candidates in zip(found, (same_day, other_days)):
        for moment in candidates:
            # варианты не должны перекрываться: 15:00, 15:30 и 16:00 почти одно и то же
            if any(abs(moment - other[0]) < duration for other in result):
                continue
            pair = find_pair(vehicles, drivers, moment, moment + duration, mode, two_drivers)
            if pair:
                result.append((moment, moment + duration, *pair))
                if len(result) == limit:
                    break
    return found
