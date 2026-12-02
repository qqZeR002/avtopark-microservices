"""Тесты правил выпуска, бронирования и допуска машины. Запуск: cd services/trips && python -m pytest"""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import rules
from app.rules import Busy, Situation

MINSK = ZoneInfo("Europe/Minsk")
VEHICLE = {"id": 1, "plate": "1234 AB-7", "category": "C", "active": True, "last_to_date": "2026-10-01"}
DRIVER = {"id": 1, "full_name": "Иванов И. И.", "categories": ["B", "C"], "active": True}


def local(day, hour, minute=0, month=11):
    """Ноябрь 2026: 2-е - понедельник."""
    return datetime(2026, month, day, hour, minute, tzinfo=MINSK)


def situation(**changes) -> Situation:
    return Situation(vehicle=changes.pop("vehicle", VEHICLE), driver=changes.pop("driver", DRIVER), **changes)


def start(s=None, at=None, until=None):
    at = at or local(3, 9)
    return rules.check_trip_start(s or situation(), at, until or at + timedelta(hours=3))


def active_trip(trip_id=7, planned_end=None):
    return SimpleNamespace(id=trip_id, vehicle_plate="5555 AA-1", planned_end=planned_end)


# ---------- Выпуск ----------

def test_free_vehicle_and_driver_can_go():
    assert start() is None


def test_driver_on_active_trip_cannot_take_second_car():  # БП-1
    assert "сейчас в поездке" in start(situation(driver_trip=active_trip()))


def test_vehicle_on_active_trip_is_refused():  # БП-2
    assert "сейчас в поездке" in start(situation(vehicle_trip=active_trip()))


def test_short_trip_without_remarks_needs_no_mechanic():  # БП-3: обслуживание не после каждой поездки
    returned = situation(vehicle_free_from=local(3, 8, 30), km_since_to=35)
    assert start(returned, at=local(3, 9)) is None


def test_vehicle_with_reported_defect_is_refused():  # БП-4
    blocked = situation(blocks=["После поездки №3 водитель сообщил о неисправности: стучит подвеска"])
    assert "стучит подвеска" in start(blocked)


def test_vehicle_over_to_mileage_is_refused():  # БП-4: плановое ТО по пробегу
    assert "плановое ТО" in start(situation(km_since_to=rules.TO_INTERVAL_KM + 5))


def test_vehicle_with_expired_to_date_is_refused():  # БП-4: плановое ТО по сроку
    old = {**VEHICLE, "last_to_date": "2026-01-01"}
    assert "Срок планового ТО истёк" in start(situation(vehicle=old))


def test_to_done_by_mechanic_overrides_old_registration_date():
    old = {**VEHICLE, "last_to_date": "2026-01-01"}
    assert start(situation(vehicle=old, last_to_at=local(30, 10, month=10))) is None


def test_to_is_ordered_in_advance():
    assert rules.needs_to_soon(rules.TO_INTERVAL_KM - 500, VEHICLE, None, local(3, 9))
    assert not rules.needs_to_soon(100, VEHICLE, None, local(3, 9))
    soon = {**VEHICLE, "last_to_date": (date(2026, 11, 3) - timedelta(days=rules.TO_INTERVAL_DAYS - 5)).isoformat()}
    assert rules.needs_to_soon(100, soon, None, local(3, 9))


def test_trip_cannot_start_before_vehicle_was_free():  # БП-8
    assert "раньше" in start(situation(vehicle_free_from=local(3, 10)), at=local(3, 9))


def test_driver_without_category_is_refused():  # БП-6
    assert "нет категории C" in start(situation(driver={**DRIVER, "categories": ["B"]}))


def test_inactive_vehicle_and_driver_are_refused():  # БП-7
    assert "списана" in start(situation(vehicle={**VEHICLE, "active": False}))
    assert "уволен" in start(situation(driver={**DRIVER, "active": False}))


def test_future_time_is_refused():  # БП-9
    assert "будущем" in start(at=datetime(2099, 1, 1, tzinfo=MINSK))


def test_planned_return_must_be_after_departure():
    assert "позже начала" in start(at=local(3, 9), until=local(3, 8))
    assert "12 часов" in start(at=local(3, 9), until=local(3, 22))


def test_urgent_trip_cannot_take_booked_vehicle():  # БП-12
    booked = situation(vehicle_busy=[Busy(local(3, 11), local(3, 13), "заявка №5 (ООО Ромашка)")])
    assert "заявка №5" in start(booked, at=local(3, 9), until=local(3, 12))
    assert start(booked, at=local(3, 9), until=local(3, 11)) is None  # вернётся как раз к заявке


def test_driver_daily_hours_limit():  # БП-11
    worked = situation(driver_work=[(local(3, 0), local(3, 10))])
    assert "за рулём" in start(worked, at=local(3, 11), until=local(3, 14))
    assert start(worked, at=local(3, 11), until=local(3, 13)) is None  # ровно 12 часов - можно


def test_no_back_to_back_shifts_across_midnight():  # БП-11: отдых между сменами
    evening = situation(driver_work=[(local(3, 12), local(4, 0))])
    assert "нужен отдых" in start(evening, at=local(4, 0), until=local(4, 6))
    assert start(evening, at=local(4, 12), until=local(4, 18)) is None  # после 12 часов отдыха


def test_six_on_six_off_is_not_rest():  # БП-11: 12 ч из 24, но отдыха нет
    shifts = situation(driver_work=[(local(3, 0), local(3, 6))])
    assert "отдых" in start(shifts, at=local(3, 12), until=local(3, 18))
    assert start(shifts, at=local(3, 17), until=local(3, 23)) is None  # 11 ч отдыха


def test_booking_longer_than_one_driver_can_work_is_refused():
    assert "12 часов" in rules.check_booking_time(local(4, 6), local(4, 22), NOW)


def test_only_end_of_started_booking_can_be_moved():
    assert rules.check_booking_time(local(3, 8), local(3, 14), NOW, start_changed=False) is None
    assert "прошедшее" in rules.check_booking_time(local(3, 8), local(3, 14), NOW)


def test_long_overrun_does_not_hide_fake_mileage():  # БП-9
    trip = SimpleNamespace(status="active", started_at=local(2, 8), planned_end=local(2, 10))
    assert "км/ч" in rules.check_trip_finish(trip, local(30, 8), 60000)


def test_license_must_be_valid_until_return():
    expiring = {**DRIVER, "license_valid_until": "2026-11-03"}
    assert "удостоверения" in start(situation(driver=expiring), at=local(3, 22), until=local(4, 2))
    assert start(situation(driver=expiring), at=local(3, 9), until=local(3, 12)) is None


def test_prechecks_are_required():  # БП-16
    assert "медосмотр" in rules.check_prechecks("", "Иванов")
    assert "техосмотр" in rules.check_prechecks("Петрова", None)
    assert rules.check_prechecks("Петрова", "Иванов") is None


def test_finish_must_be_after_start():  # БП-8
    trip = SimpleNamespace(status="active", started_at=local(2, 6), planned_end=None)
    assert rules.check_trip_finish(trip, local(2, 5), 10) is not None
    assert rules.check_trip_finish(trip, local(2, 8), 10) is None


def test_finished_trip_cannot_be_finished_again():
    trip = SimpleNamespace(status="finished", started_at=local(2, 6))
    assert "уже закрыта" in rules.check_trip_finish(trip, local(2, 11), 10)


def test_unrealistic_mileage_is_refused():  # БП-9
    trip = SimpleNamespace(status="active", started_at=local(2, 8), planned_end=None)
    assert "км/ч" in rules.check_trip_finish(trip, local(2, 10), 9500)
    assert "одометр" in rules.check_trip_finish(trip, local(2, 10), -5).lower()
    assert rules.check_trip_finish(trip, local(2, 10), 150) is None


# ---------- Заявки клиентов ----------

NOW = local(3, 9)


def test_booking_cannot_be_in_the_past():  # БП-13
    assert "прошедшее" in rules.check_booking_time(local(2, 9), local(2, 12), NOW)
    assert rules.check_booking_time(local(4, 9), local(4, 12), NOW) is None


def test_booking_needs_matching_category():
    truck_booking = rules.check_assignment(situation(vehicle={**VEHICLE, "category": "B"}),
                                           "C", local(4, 9), local(4, 12))
    assert "категории C" in truck_booking


def test_overlapping_bookings_are_refused():  # БП-12
    s = situation(driver_busy=[Busy(local(4, 10), local(4, 14), "заявка №2 (Петров)")])
    assert "Водитель" in rules.check_assignment(s, "C", local(4, 13), local(4, 15))
    assert rules.check_assignment(s, "C", local(4, 14), local(4, 16)) is None  # встык можно


def test_booking_warns_when_vehicle_is_late_from_previous_trip():
    late = situation(vehicle_trip=active_trip(planned_end=local(3, 8)))
    warnings = rules.booking_warnings(late, local(3, 10), NOW)
    assert any("опаздывает" in text for text in warnings)


def test_booking_warns_about_defect_and_passed_start():
    s = situation(blocks=["неисправность: не горят фары"])
    warnings = rules.booking_warnings(s, local(3, 8), NOW)
    assert any("не допущена" in text for text in warnings)
    assert any("прошло" in text for text in warnings)


def test_booking_start_window():
    booking = SimpleNamespace(status="assigned", planned_start=local(3, 12), planned_end=local(3, 15))
    assert "рано" in rules.check_booking_start(booking, local(3, 9))
    assert rules.check_booking_start(booking, local(3, 10, 30)) is None
    assert "прошло" in rules.check_booking_start(booking, local(3, 15))
    assert "назначьте" in rules.check_booking_start(SimpleNamespace(status="new"), local(3, 12))
    late = SimpleNamespace(status="expired", vehicle_id=1, planned_start=local(3, 12), planned_end=local(3, 15))
    assert rules.check_booking_start(late, local(3, 12, 5)) is None  # выезд был вовремя, внесли позже
    assert "назначьте" in rules.check_booking_start(SimpleNamespace(status="expired", vehicle_id=None), local(3, 12))


def test_busiest_window_finds_night_shift():
    hours, _ = rules.busiest_day([(local(4, 20), local(5, 2)), (local(5, 6), local(5, 10))],
                                 local(5, 6), local(5, 10))
    assert hours == 10.0


# ---------- Подбор времени ----------

def bus_situation(busy):
    return situation(vehicle={**VEHICLE, "category": "D"}, vehicle_busy=busy)


def driver_situation(busy=(), work=()):
    return situation(driver={**DRIVER, "categories": ["D"]}, driver_busy=list(busy), driver_work=list(work))


def test_free_slot_is_found():
    pair = rules.find_pair([bus_situation([])], [driver_situation()], local(20, 12), local(20, 15))
    assert pair is not None


def test_busy_slot_suggests_same_day_and_other_days():
    evening = Busy(local(20, 11), local(20, 15), "заявка №1 (ООО Вектор)")
    vehicles, drivers = [bus_situation([evening])], [driver_situation()]
    assert rules.find_pair(vehicles, drivers, local(20, 12), local(20, 15)) is None
    assert "машины категории D" in rules.explain_busy(vehicles, drivers, "D", local(20, 12), local(20, 15))
    same_day, other_days = rules.suggest_slots(vehicles, drivers, local(20, 12), local(20, 15), local(10, 9))
    assert same_day[0][0] == local(20, 15)   # ближайшее: сразу после занятого отрезка
    assert local(20, 8) in [slot[0] for slot in same_day]  # или с утра, до него
    assert other_days[0][0] == local(21, 12)  # то же время на следующий день


def test_suggestions_respect_driver_rest():
    day_work = Busy(local(20, 6), local(20, 14), "заявка №2")
    drivers = [driver_situation([day_work], [(local(20, 6), local(20, 14))])]
    assert "водители" in rules.explain_busy([bus_situation([])], drivers, "D", local(20, 20), local(20, 23))


def test_no_suggestions_in_the_past():
    same_day, other_days = rules.suggest_slots([bus_situation([])], [driver_situation()],
                                               local(3, 9), local(3, 10), local(3, 12))
    assert all(slot[0] >= local(3, 12) for slot in same_day + other_days)


# ---------- Виды поездки: без остановок вдвоём и многодневный рейс ----------

CO = {"id": 2, "full_name": "Петров П. П.", "categories": ["C"], "active": True}


def test_long_trip_needs_mode():
    assert "многодневный" in start(at=local(3, 6), until=local(4, 2))
    assert "второй водитель" in rules.check_trip_start(situation(), local(3, 6), local(4, 2), "team").lower()


def test_team_trip_up_to_24_hours():
    assert rules.check_trip_start(situation(), local(3, 6), local(4, 4), "team", with_co=True) is None
    assert "24 часов" in rules.check_trip_start(situation(), local(3, 6), local(4, 8), "team", with_co=True)


def test_co_driver_is_checked_like_driver():
    co = situation(driver=CO)
    assert rules.check_co_driver(co, DRIVER["id"], local(3, 6), local(4, 4), "team") is None
    assert "другим человеком" in rules.check_co_driver(situation(), DRIVER["id"], local(3, 6), local(4, 4), "team")
    busy = situation(driver=CO, driver_busy=[Busy(local(3, 20), local(3, 23), "заявка №9")])
    assert "Второй водитель" in rules.check_co_driver(busy, DRIVER["id"], local(3, 6), local(4, 4), "team")
    no_category = situation(driver={**CO, "categories": ["B"]})
    assert "нет категории C" in rules.check_co_driver(no_category, DRIVER["id"], local(3, 6), local(4, 4), "team")


def test_multiday_trip_with_one_driver():
    assert rules.check_trip_start(situation(), local(2, 8), local(5, 18), "multiday") is None
    assert "14 дней" in rules.check_trip_start(situation(), local(2, 8), local(20, 18), "multiday")


def test_rest_required_before_and_after_multiday_trip():
    worked = situation(driver_work=[(local(2, 0), local(2, 7))])
    assert "отдых" in rules.check_trip_start(worked, local(2, 8), local(5, 18), "multiday")
    after = situation(driver_work=[rules.work_item(local(2, 8), local(5, 18), "multiday")])
    assert "отдых" in start(after, at=local(5, 20), until=local(5, 23))
    assert start(after, at=local(6, 6), until=local(6, 9)) is None  # отдохнул 12 часов


def test_suggestions_for_two_drivers():
    bus = [bus_situation([])]
    one = [driver_situation()]
    assert rules.find_pair(bus, one, local(20, 6), local(21, 4), "team") is None
    assert "только один водитель" in rules.explain_busy(bus, one, "D", local(20, 6), local(21, 4), "team")
    two = [driver_situation(), situation(driver={**CO, "categories": ["D"]})]
    vehicle, driver, co = rules.find_pair(bus, two, local(20, 6), local(21, 4), "team")
    assert driver.driver["id"] != co.driver["id"]
