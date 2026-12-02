#!/usr/bin/env python3
"""Сквозная проверка критериев приёмки из REQUIREMENTS.md (раздел 10).

Скрипт работает с запущенной системой через шлюз, как обычный пользователь.
Нужен только Python 3, дополнительные библиотеки не требуются.

    python3 scripts/check_requirements.py                # все критерии, кроме остановки сервиса
    python3 scripts/check_requirements.py --with-outage  # ещё и КП-13: остановка сервиса обслуживания

Поездки и обслуживание оформляются задним числом на неделю 2-6 ноября 2026,
поэтому результат не зависит от дня и часа запуска. Заявки клиентов записываются
через несколько часов от момента запуска: на прошедшее время их записать нельзя (БП-13).
"""
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE_URL = os.getenv("BASE_URL", "http://localhost:8080")
BUSINESS_TZ = ZoneInfo(os.getenv("BUSINESS_TZ", "Europe/Minsk"))
PASSWORDS = {
    "admin": os.getenv("ADMIN_PASSWORD", "admin_demo"),
    "dispatcher": os.getenv("DISPATCHER_PASSWORD", "dispatcher_demo"),
    "mechanic": os.getenv("MECHANIC_PASSWORD", "mechanic_demo"),
    "manager": os.getenv("MANAGER_PASSWORD", "manager_demo"),
    "dispatcher2": os.getenv("DISPATCHER2_PASSWORD", "dispatcher2_demo"),
}

tokens = {}
failed = []


def call(role, method, path, body=None):
    """Запрос к шлюзу от имени роли. Возвращает (код ответа, данные)."""
    headers = {"Content-Type": "application/json"}
    if role:
        headers["Authorization"] = "Bearer " + tokens[role]
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE_URL + "/api/" + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def check(code, title, condition, details=""):
    mark = "OK  " if condition else "FAIL"
    print(f"  [{mark}] {code}: {title}" + (f"  ->  {details}" if details else ""))
    if not condition:
        failed.append(code)


def refused(code, title, response, status=409, text=""):
    """Проверяет, что система отказала и объяснила причину."""
    actual_status, data = response
    reason = str(data.get("detail", ""))
    check(code, title, actual_status == status and text.lower() in reason.lower(), f"{actual_status}: {reason}")


def accepted(code, title, response, status=200):
    actual_status, data = response
    check(code, title, actual_status == status, f"{actual_status}: {data.get('detail', '')}" if actual_status != status else "")
    return data


def wait_for(description, get_value, seconds=30):
    """Сервисы обмениваются событиями не мгновенно, поэтому результат ждём."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = get_value()
        if value:
            return value
        time.sleep(0.5)
    print(f"  [FAIL] не дождались: {description}")
    failed.append(description)
    return None


def local(moment: datetime) -> str:
    """Время для запроса: без пояса = время автопарка."""
    return moment.astimezone(BUSINESS_TZ).strftime("%Y-%m-%dT%H:%M")


def orders_of(vehicle_id, kind=None):
    path = f"maintenance/orders?vehicle_id={vehicle_id}" + (f"&kind={kind}" if kind else "")
    return call("mechanic", "GET", path)[1]


def vehicle_problems(vehicle_id):
    return call("dispatcher", "GET", "trips/status")[1]["vehicles"].get(str(vehicle_id), {}).get("problems", [])


def main():
    with_outage = "--with-outage" in sys.argv
    tag = random.randint(1000, 9999)  # чтобы номера не повторялись при повторном запуске

    print("Вход: четыре роли и второй диспетчер")
    for role, password in PASSWORDS.items():
        status, data = call(None, "POST", "login", {"login": role, "password": password})
        if status != 200:
            sys.exit(f"Не удалось войти как {role}: {data}. Система запущена?")
        tokens[role] = data["token"]
    refused("ФТ-13", "неверный пароль не принимается",
            call(None, "POST", "login", {"login": "admin", "password": "wrong"}), status=401)

    print("\nСправочники (администратор)")
    def add_vehicle(number, model, category, last_to_date=None, odometer=0, to_odometer=None):
        body = {"plate": f"{tag} AB-{number}", "model": model, "category": category, "odometer_km": odometer}
        if last_to_date:
            body["last_to_date"] = last_to_date
        if to_odometer is not None:
            body["last_to_odometer_km"] = to_odometer
        status, data = call("admin", "POST", "fleet/vehicles", body)
        assert status == 201, data
        return data

    def add_driver(number, name, categories, license_until="2030-12-31"):
        status, data = call("admin", "POST", "fleet/drivers",
                            {"full_name": f"{name} ({tag})", "license_number": f"BY{tag}{number}",
                             "categories": categories, "license_valid_until": license_until})
        assert status == 201, data
        return data

    car = add_vehicle(1, "Skoda Octavia", "B", odometer=10000)
    truck = add_vehicle(2, "МАЗ-5340", "C")
    old_car = add_vehicle(3, "Lada Granta", "B")
    ivanov = add_driver(1, "Иванов И. И.", ["B"])
    petrov = add_driver(2, "Петров П. П.", ["B", "C"])
    sidorov = add_driver(3, "Сидоров С. С.", ["B"])
    check("ФТ-1/2", "машины и водители добавлены", True, f"{car['plate']}, {truck['plate']}, 3 водителя")
    refused("БП-10", "повторный госномер не принимается",
            call("admin", "POST", "fleet/vehicles", {"plate": car["plate"], "model": "Копия", "category": "B"}))
    status, data = call("dispatcher", "GET", "fleet/vehicles?category=C")
    check("ФТ-4", "фильтр по категории", all(v["category"] == "C" for v in data) and len(data) >= 1)

    print("\nПрава доступа")
    refused("КП-10", "диспетчер не может добавить машину",
            call("dispatcher", "POST", "fleet/vehicles", {"plate": "X", "model": "X", "category": "B"}), status=403)
    refused("КП-10", "механик не может открыть поездку",
            call("mechanic", "POST", "trips/trips", {"vehicle_id": car["id"], "driver_id": ivanov["id"], "purpose": "x",
                                                     "planned_end": "2026-11-02T10:00"}), status=403)
    refused("КП-10", "механик не может записать заявку клиента",
            call("mechanic", "POST", "trips/bookings", {}), status=403)
    refused("КП-10", "диспетчер не видит отчёты",
            call("dispatcher", "GET", "reports/vehicles?from=2026-11-02&to=2026-11-08"), status=403)
    refused("КП-10", "обход прав через «journal/../»",
            call("dispatcher", "GET", "reports/journal/../vehicles?from=2026-11-02&to=2026-11-08"), status=404)
    refused("КП-10", "без входа запросы не принимаются", call(None, "GET", "fleet/vehicles"), status=401)

    print("\nПоездки (диспетчер)")
    def start_trip(vehicle, driver, at, until, purpose="Доставка документов", checks=True):
        body = {"vehicle_id": vehicle["id"], "driver_id": driver["id"], "purpose": purpose, "at": at, "planned_end": until}
        if checks:
            body.update(medic="Медсестра Белова Т. П.", inspector="Контролёр Жуков С. А.")
        return call("dispatcher", "POST", "trips/trips", body)

    def finish_trip(trip, distance, at, defect=None, odometer=None):
        body = {"at": at, "defect": defect}
        if odometer is None:
            odometer = trip["odometer_start"] + distance  # пробег вводится только через одометр
        body["odometer_km"] = odometer
        return call("dispatcher", "POST", f"trips/trips/{trip['id']}/finish", body)

    refused("БП-16", "без отметки предрейсового медосмотра на линию не выпускают",
            start_trip(car, ivanov, "2026-11-02T09:00", "2026-11-02T13:00", checks=False), text="медосмотр")
    status, trip1 = start_trip(car, ivanov, "2026-11-02T09:00", "2026-11-02T13:00")
    check("КП-1", "свободная машина выпущена со свободным водителем", status == 201, f"поездка №{trip1.get('id')}")
    refused("КП-2", "водитель не может вести вторую машину",
            start_trip(old_car, ivanov, "2026-11-02T09:30", "2026-11-02T10:00"), text="сейчас в поездке")
    refused("КП-3", "машина не может быть в двух поездках",
            start_trip(car, petrov, "2026-11-02T09:30", "2026-11-02T10:00"), text="сейчас в поездке")
    refused("КП-4", "водителю категории B не дают грузовик",
            start_trip(truck, sidorov, "2026-11-02T09:30", "2026-11-02T10:00"), text="нет категории")
    refused("БП-8", "поездка не может закончиться раньше, чем началась",
            finish_trip(trip1, 10, "2026-11-02T08:00"))
    refused("БП-9", "нельзя оформить выезд из будущего",
            start_trip(old_car, sidorov, "2099-01-01T09:00", "2099-01-01T10:00"), text="будущем")

    refused("БП-9", "нереальный пробег (2 000 км за 3.5 ч) не принимается",
            finish_trip(trip1, None, "2026-11-02T12:30", odometer=12000), text="км/ч")
    status, data = finish_trip(trip1, None, "2026-11-02T12:30", defect="не работают стоп-сигналы", odometer=10120)
    check("ФТ-6", "поездка закрыта по одометру с замечанием водителя",
          status == 200 and data["status"] == "finished" and data.get("distance_km") == 120.0,
          f"пробег {data.get('distance_km')} км")
    check("БП-16", "в путевом листе записаны медосмотр и техосмотр",
          bool(data.get("medic")) and bool(data.get("inspector")))
    check("Ц4", "в поездке записано, кто выпустил и кто принял машину",
          data.get("created_by") == "dispatcher" and data.get("finished_by") == "dispatcher")
    status, data = call("manager", "GET", f"trips/trips?status=active&driver_id={ivanov['id']}")
    check("ФТ-7", "фильтр поездок по состоянию и водителю", status == 200 and data == [])
    refused("КП-6", "машину с неисправностью выпускать нельзя (сразу, без ожидания механика)",
            start_trip(car, ivanov, "2026-11-02T13:00", "2026-11-02T14:00"), text="неисправност")
    repair = wait_for("заявка на ремонт", lambda: next(iter(orders_of(car["id"], "repair")), None))
    check("КП-5", "по замечанию водителя создана заявка на ремонт", bool(repair),
          f"заявка №{repair['id']}: {repair['reason']}" if repair else "")

    print("\nРемонт (механик)")
    path = f"maintenance/orders/{repair['id']}"
    refused("КП-7", "вечером (19:00) сервис не работает",
            call("mechanic", "POST", path + "/start", {"at": "2026-11-02T19:00"}), text="рабочие дни")
    refused("КП-7", "в субботу сервис не работает",
            call("mechanic", "POST", path + "/start", {"at": "2026-11-07T10:00"}), text="рабочие дни")
    refused("КП-7", "в праздник (7 января, среда) сервис не работает",
            call("mechanic", "POST", path + "/start", {"at": "2026-01-07T10:00"}), text="праздники")
    refused("БП-8", "обслуживание не может начаться, пока машина ещё в рейсе",
            call("mechanic", "POST", path + "/start", {"at": "2026-11-02T10:00"}), text="в поездке")
    status, data = call("mechanic", "POST", path + "/start", {"at": "2026-11-03T08:30"})
    check("КП-8", "ремонт начат во вторник в 8:30", status == 200 and data["status"] == "in_progress")
    refused("КП-7", "закончить в 17:30 нельзя",
            call("mechanic", "POST", path + "/finish", {"at": "2026-11-03T17:30"}), text="рабочие дни")
    status, data = call("mechanic", "POST", path + "/finish", {"at": "2026-11-03T10:00", "comment": "заменены лампы"})
    check("КП-8", "ремонт завершён в 10:00", status == 200 and data["status"] == "done")
    check("Ц4", "в заявке записано, кто начал и кто завершил",
          data.get("mechanic") == "mechanic" and data.get("finished_by") == "mechanic")

    print("\nПовторный выпуск")
    wait_for("сервис поездок узнал о ремонте", lambda: not vehicle_problems(car["id"]))
    refused("БП-8", "выезд не может быть раньше конца ремонта",
            start_trip(car, ivanov, "2026-11-03T09:00", "2026-11-03T10:30"), text="раньше")
    status, trip2 = start_trip(car, ivanov, "2026-11-03T11:00", "2026-11-03T14:00")
    check("КП-9", "отремонтированная машина снова выпущена", status == 201, f"поездка №{trip2.get('id')}")
    status, data = finish_trip(trip2, 80, "2026-11-03T15:00")
    check("ФТ-6", "опоздание на час записано", data.get("late_minutes") == 60, f"опоздание {data.get('late_minutes')} мин")
    status, trip3 = start_trip(car, ivanov, "2026-11-03T15:30", "2026-11-03T16:00")
    check("БП-3", "после короткой поездки без замечаний механик не нужен - машина сразу выезжает",
          status == 201, f"{status}: {trip3.get('detail', '')}")
    finish_trip(trip3, 10, "2026-11-03T16:00")
    check("БП-3", "заявка механику после поездки без замечаний не создаётся",
          len(orders_of(car["id"])) == 1)

    print("\nСписание")
    call("admin", "PATCH", f"fleet/vehicles/{old_car['id']}", {"active": False})
    refused("КП-12", "списанную машину нельзя выпустить",
            start_trip(old_car, sidorov, "2026-11-04T09:00", "2026-11-04T10:00"), text="списана")

    print("\nОдновременные запросы")
    # Пять диспетчеров в один момент назначают одного водителя на пять разных машин
    cars = [add_vehicle(10 + i, "Renault Logan", "B") for i in range(5)]
    results = []
    threads = [threading.Thread(target=lambda c=c: results.append(
        start_trip(c, sidorov, "2026-11-04T10:00", "2026-11-04T12:00")[0])) for c in cars]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    check("НФТ-4", "из пяти одновременных выпусков одного водителя прошёл ровно один",
          results.count(201) == 1 and results.count(409) == 4, f"коды ответов: {sorted(results)}")
    refused("БП-14", "нельзя уволить водителя, пока он в поездке",
            call("admin", "PATCH", f"fleet/drivers/{sidorov['id']}", {"active": False}), text="поездка")

    print("\nЛимит часов за рулём")
    kuznetsov = add_driver(4, "Кузнецов К. К.", ["B"])
    # своя машина: одна из пяти выше осталась в поездке, и заранее неизвестно какая
    taxi = add_vehicle(21, "Kia Rio", "B")
    status, long_trip = start_trip(taxi, kuznetsov, "2026-11-05T05:00", "2026-11-05T15:00")
    finish_trip(long_trip, 400, "2026-11-05T15:00")
    refused("БП-11", "после 10 часов нельзя выпустить ещё на 3 часа в тот же день",
            start_trip(taxi, kuznetsov, "2026-11-05T15:30", "2026-11-05T18:30"), text="за рулём")
    status, data = start_trip(taxi, kuznetsov, "2026-11-05T15:30", "2026-11-05T17:30")
    check("БП-11", "а на 2 часа (всего 12) - можно", status == 201, f"{status}: {data.get('detail', '')}")
    finish_trip(data, 50, "2026-11-05T17:30")
    refused("БП-11", "сразу после полуночи снова за руль нельзя: за 24 часа набегает 14 ч",
            start_trip(taxi, kuznetsov, "2026-11-06T00:00", "2026-11-06T02:00"), text="отдых")
    status, data = start_trip(taxi, kuznetsov, "2026-11-06T06:00", "2026-11-06T07:00")
    check("БП-11", "после отдыха утром - можно", status == 201, f"{status}: {data.get('detail', '')}")
    finish_trip(data, 30, "2026-11-06T07:00")

    print("\nПлановое ТО по пробегу")
    novikov = add_driver(5, "Новиков Н. Н.", ["B"])
    # машина пришла в парк с пробегом 50 000 км, последнее ТО было на 40 500 км
    van = add_vehicle(22, "Ford Transit", "B", odometer=50000, to_odometer=40500)
    status, data = start_trip(van, novikov, "2026-11-06T08:00", "2026-11-06T10:00", "Межгород")
    finish_trip(data, 100, "2026-11-06T10:00")
    to_order = wait_for("заявка на ТО создана заранее", lambda: next(iter(orders_of(van["id"], "to")), None))
    check("БП-15", "при пробеге после ТО 9 600 км механику заранее создана заявка на ТО", bool(to_order),
          to_order["reason"] if to_order else "")
    status, data = start_trip(van, novikov, "2026-11-06T10:00", "2026-11-06T16:00")
    check("БП-15", "до 10 000 км машина ещё ездит", status == 201, f"{status}: {data.get('detail', '')}")
    finish_trip(data, 500, "2026-11-06T16:00")
    check("БП-15", "вторая заявка на ТО не дублируется", len(orders_of(van["id"], "to")) == 1)
    refused("БП-4", "после 10 000 км без ТО выпуск запрещён",
            start_trip(van, novikov, "2026-11-06T16:30", "2026-11-06T17:00"), text="плановое ТО")
    path = f"maintenance/orders/{to_order['id']}"
    call("mechanic", "POST", path + "/start", {"at": "2026-11-06T16:05"})
    call("mechanic", "POST", path + "/finish", {"at": "2026-11-06T16:50"})
    wait_for("пробег после ТО обнулён", lambda: not vehicle_problems(van["id"]))
    status, data = start_trip(van, novikov, "2026-11-06T17:00", "2026-11-06T17:30")
    check("БП-15", "после ТО машина снова выезжает", status == 201, f"{status}: {data.get('detail', '')}")
    finish_trip(data, 10, "2026-11-06T17:30")

    print("\nПлановое ТО по сроку (машина стоит, поездок нет)")
    gazelle = add_vehicle(20, "ГАЗель", "B", last_to_date="2026-01-15")
    refused("БП-4", "машину с истёкшим сроком ТО выпускать нельзя",
            start_trip(gazelle, novikov, "2026-11-06T18:00", "2026-11-06T18:30"), text="Срок планового ТО истёк")
    auto = wait_for("заявка на ТО по сроку без поездки",
                    lambda: next(iter(orders_of(gazelle["id"], "to")), None), seconds=150)
    check("БП-15", "для стоящей машины заявка на ТО по сроку создана автоматически", bool(auto),
          auto["reason"] if auto else "")
    path = f"maintenance/orders/{auto['id']}"
    call("mechanic", "POST", path + "/start", {"at": "2026-11-06T09:30"})
    status, data = call("mechanic", "POST", path + "/finish", {"at": "2026-11-06T11:00"})
    check("ФТ-9", "механик провёл ТО по сроку", status == 200, f"{status}: {data.get('detail', '')}")
    wait_for("срок ТО продлён", lambda: not vehicle_problems(gazelle["id"]))
    status, data = start_trip(gazelle, novikov, "2026-11-06T18:00", "2026-11-06T18:30")
    check("БП-15", "после ТО по сроку машина выезжает", status == 201, f"{status}: {data.get('detail', '')}")
    finish_trip(data, 15, "2026-11-06T18:30")

    print("\nЗаявки клиентов (диспетчер)")
    now = datetime.now(BUSINESS_TZ)
    # через 6 часов: срочная поездка «до завтра» ещё короче суток и налезает на заявку
    later = (now + timedelta(hours=6)).replace(minute=0, second=0, microsecond=0)
    bus = add_vehicle(30, "ПАЗ-3205", "D")
    bus2 = add_vehicle(31, "МАЗ-206", "D")
    orlov = add_driver(6, "Орлов О. О.", ["B", "D"])
    volkov = add_driver(7, "Волков В. В.", ["D"])

    def book(start, end, vehicle=None, driver=None, client="ООО Ромашка"):
        return call("dispatcher", "POST", "trips/bookings", {
            "client_name": client, "client_phone": "+375 29 111-22-33", "purpose": "Экскурсия, 30 человек",
            "category": "D", "planned_start": local(start), "planned_end": local(end),
            "vehicle_id": vehicle and vehicle["id"], "driver_id": driver and driver["id"]})

    refused("БП-13", "нельзя записать заявку на прошедшее время", book(now - timedelta(days=1), now))
    this_minute = now.replace(second=0, microsecond=0)
    status, short = book(this_minute, this_minute + timedelta(minutes=1), client="Не пришедший клиент")
    check("ФТ-14", "короткая заявка на ближайшую минуту записана", status == 201)
    zaitsev = add_driver(8, "Зайцев З. З.", ["D"], license_until=now.date().isoformat())
    refused("БП-7", "водителю, у которого права кончаются сегодня, не дают заявку на завтра",
            book(later + timedelta(days=1), later + timedelta(days=1, hours=2), bus2, zaitsev), text="удостоверения")
    status, booking = book(later, later + timedelta(hours=3))
    check("КП-14", "клиент записал перевозку на сегодня позже, машина пока не назначена",
          status == 201 and booking["status"] == "new", f"заявка №{booking.get('id')}")
    status, data = call("dispatcher", "PATCH", f"trips/bookings/{booking['id']}",
                        {"vehicle_id": bus["id"], "driver_id": orlov["id"]})
    check("КП-15", "назначены машина и водитель", status == 200 and data["status"] == "assigned",
          f"{data.get('vehicle_plate')}, {data.get('driver_name')}" if status == 200 else data.get("detail"))
    refused("КП-16", "та же машина на пересекающееся время - отказ",
            book(later + timedelta(hours=2), later + timedelta(hours=5), bus, volkov), text="занята")
    refused("КП-16", "тот же водитель на пересекающееся время - отказ",
            book(later + timedelta(hours=2), later + timedelta(hours=5), bus2, orlov), text="занят")
    status, back_to_back = book(later + timedelta(hours=3), later + timedelta(hours=5), bus, orlov, "ИП Сидоренко")
    check("КП-16", "встык после первой заявки - можно", status == 201, f"{status}: {back_to_back.get('detail', '')}")
    status, slot = call("dispatcher", "GET", "trips/check-slot?" + urllib.parse.urlencode({
        "start": local(later + timedelta(hours=1)), "end": local(later + timedelta(hours=3)), "category": "D",
        "vehicle_id": bus["id"], "driver_id": orlov["id"]}))
    busy_from, busy_to = later, later + timedelta(hours=5)
    outside = all(datetime.fromisoformat(x["end"]) <= busy_from or datetime.fromisoformat(x["start"]) >= busy_to
                  for x in slot.get("same_day", []) + slot.get("other_days", []))
    check("ФТ-19", "проверка времени: автобус занят, система объясняет и предлагает другое время и дни",
          status == 200 and not slot["fits"] and slot["same_day"] and slot["other_days"] and outside,
          f"{slot.get('reason')}; варианты: {[x['start'][5:16] for x in slot.get('same_day', [])]}")
    status, free = call("dispatcher", "GET", "trips/availability?" + urllib.parse.urlencode(
        {"start": local(later + timedelta(hours=1)), "end": local(later + timedelta(hours=2)), "category": "D"}))
    free_ids = [v["id"] for v in free.get("vehicles", [])]
    check("ФТ-14", "подбор свободных: занятого автобуса нет, свободный есть",
          bus["id"] not in free_ids and bus2["id"] in free_ids)
    refused("БП-12", "срочная поездка не может забрать машину, забронированную на это время",
            start_trip(bus, volkov, None, local(later + timedelta(hours=1))), text="заявка №")
    refused("БП-14", "нельзя списать машину, назначенную на заявки",
            call("admin", "PATCH", f"fleet/vehicles/{bus['id']}", {"active": False}), text="заявки")
    refused("ФТ-17", "выпустить по заявке за сутки до начала нельзя",
            call("dispatcher", "POST", f"trips/bookings/{booking['id']}/start", {}), text="рано")
    status, data = call("dispatcher2", "POST", f"trips/bookings/{back_to_back['id']}/cancel", {"reason": "клиент отказался"})
    check("ФТ-16", "заявка отменена с причиной", status == 200 and data["status"] == "cancelled")

    # одновременно пять диспетчеров ставят одного водителя на одно и то же время
    day_after = later + timedelta(days=1)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        book(day_after, day_after + timedelta(hours=2), bus2, volkov)[0])) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    check("НФТ-4", "из пяти одновременных бронирований одного водителя прошло ровно одно",
          results.count(201) == 1 and results.count(409) == 4, f"коды ответов: {sorted(results)}")

    now = datetime.now(BUSINESS_TZ)
    soon = book(now.replace(second=0, microsecond=0), now + timedelta(hours=2), bus2, volkov, "Школа №5")[1]
    refused("БП-16", "по заявке без предрейсовых осмотров не выпускают",
            call("dispatcher", "POST", f"trips/bookings/{soon['id']}/start", {}), text="медосмотр")
    status, trip = call("dispatcher", "POST", f"trips/bookings/{soon['id']}/start", {
        "at": local(now - timedelta(minutes=3)), "medic": "Белова Т. П.", "inspector": "Жуков С. А."})
    check("ФТ-17", "машина выехала по заявке", status == 201 and trip.get("booking_id") == soon["id"],
          f"поездка №{trip.get('id')}" if status == 201 else trip.get("detail"))
    finish_trip(trip, 2, None)
    status, data = call("dispatcher", "GET", "trips/bookings?status=completed")
    check("ФТ-17", "после возвращения заявка выполнена", any(b["id"] == soon["id"] for b in data))

    print("\nДолгие поездки: без остановок вдвоём и многодневный рейс")
    far = (later + timedelta(days=4)).replace(hour=6)
    coach = add_vehicle(40, "Neoplan Tourliner", "D")
    gromov = add_driver(9, "Громов Г. Г.", ["D"])
    belov = add_driver(10, "Белов Б. Б.", ["D"])

    def long_booking(start, end, mode, driver, co=None):
        return call("dispatcher", "POST", "trips/bookings", {
            "client_name": "Турфирма Восток", "client_phone": "+375 29 555-44-33", "purpose": "Тур Минск - Варшава",
            "category": "D", "planned_start": local(start), "planned_end": local(end), "mode": mode,
            "vehicle_id": coach["id"], "driver_id": driver["id"], "co_driver_id": co and co["id"]})

    refused("БП-17", "поездка на 20 часов с одним водителем не проходит, система подсказывает вид поездки",
            long_booking(far, far + timedelta(hours=20), "single", gromov), text="без остановок")
    refused("БП-17", "без остановок без второго водителя нельзя",
            long_booking(far, far + timedelta(hours=20), "team", gromov), text="второй водитель")
    status, team = long_booking(far, far + timedelta(hours=20), "team", gromov, belov)
    check("БП-17", "20 часов без остановок с двумя водителями - можно", status == 201,
          f"{status}: {team.get('detail', '')}" if status != 201 else f"заявка №{team['id']}, {team['driver_name']} и {team['co_driver_name']}")
    status, multi = long_booking(far + timedelta(days=2), far + timedelta(days=5, hours=12), "multiday", gromov)
    check("БП-17", "многодневный рейс на 3.5 дня с одним водителем и ночным отдыхом - можно", status == 201,
          f"{status}: {multi.get('detail', '')}" if status != 201 else f"заявка №{multi['id']}")
    refused("БП-11", "сразу после рейса вдвоём тот же водитель без отдыха 11 ч не уедет",
            long_booking(far + timedelta(hours=21), far + timedelta(hours=24), "single", belov), text="отдых")
    status, slot = call("dispatcher", "GET", "trips/check-slot?" + urllib.parse.urlencode({
        "start": local(far), "end": local(far + timedelta(hours=20)), "category": "D", "mode": "team"}))
    check("ФТ-19", "проверка времени подбирает машину и двух свободных водителей",
          status == 200 and slot["fits"] and slot["pair"]["co_driver"] is not None,
          str(slot.get("reason") or "") if not slot.get("fits") else
          f"{slot['pair']['driver']['full_name']} и {slot['pair']['co_driver']['full_name']}")

    print("\nЖурнал")
    def journal_ready():
        entries = call("mechanic", "GET", f"reports/journal?booking_id={soon['id']}")[1]
        return entries if len(entries) >= 3 else None
    entries = wait_for("записи журнала по заявке", journal_ready) or []
    texts = " | ".join(entry["text"] for entry in entries)
    check("ФТ-18", "журнал хранит историю заявки: запись, выезд, возвращение (виден всем ролям)",
          "записана" in texts and "выезд" in texts and "завершена" in texts, f"{len(entries)} записей")
    cancelled = call("manager", "GET", f"reports/journal?booking_id={back_to_back['id']}")[1]
    check("ФТ-18", "в журнале видно, какой именно диспетчер и почему отменил заявку",
          any("клиент отказался" in e["text"] and e["by"] == "dispatcher2" for e in cancelled))

    print("\nНочная поездка на грузовике" + (" и отказ сервиса обслуживания" if with_outage else ""))
    status, night = start_trip(truck, petrov, "2026-11-04T22:00", "2026-11-05T02:00", "Перевозка груза")
    assert status == 201, night
    if with_outage:
        subprocess.run(["docker", "compose", "stop", "maintenance"], check=True, capture_output=True)
        health = call(None, "GET", "health")[1]
        check("КП-13", "сервис обслуживания остановлен", health["maintenance"] != "ok", f"health: {health}")
    status, data = finish_trip(night, 150, "2026-11-05T02:00", defect="треснуло зеркало")
    check("КП-13" if with_outage else "ФТ-6", "поездка закрыта" + (" при остановленном сервисе" if with_outage else ""),
          status == 200)
    refused("КП-13" if with_outage else "БП-4", "машина с неисправностью сразу заблокирована",
            start_trip(truck, petrov, "2026-11-05T03:00", "2026-11-05T04:00"), text="зеркало")
    if with_outage:
        subprocess.run(["docker", "compose", "start", "maintenance"], check=True, capture_output=True)
    order = wait_for("заявка на ремонт после возвращения сервиса", lambda: (
        call("mechanic", "GET", "maintenance/orders")[0] == 200 and next(iter(orders_of(truck["id"], "repair")), None)),
        seconds=90)
    check("КП-13" if with_outage else "КП-5", "сервис обслуживания получил событие и создал заявку", bool(order))

    print("\nОтчёты (руководитель), период 02.11-08.11.2026")
    def vehicle_row():
        rows = call("manager", "GET", "reports/vehicles?from=2026-11-02&to=2026-11-08")[1].get("rows", [])
        row = next((r for r in rows if r["vehicle_id"] == car["id"]), None)
        return row if row and row["hours_in_service"] == 1.5 and row["trips_count"] == 3 else None

    row = wait_for("данные в отчёте по машинам", vehicle_row)
    expected = {"trips_count": 3, "distance_km": 210.0, "hours_on_trips": 8.0,
                "hours_waiting_service": 20.0, "hours_in_service": 1.5, "utilization_percent": 4.8}
    check("КП-11", "отчёт по машине: 3 поездки, 210 км, 8 ч в пути, 20 ч простоя до ремонта, 1.5 ч ремонта",
          bool(row) and all(row[key] == value for key, value in expected.items()), str(row))

    def driver_rows():
        rows = call("manager", "GET", "reports/drivers?from=2026-11-02&to=2026-11-08")[1].get("rows", [])
        found = {r["driver_id"]: r for r in rows}
        ready = found.get(ivanov["id"], {}).get("hours_worked") == 8.0 and found.get(petrov["id"], {}).get("hours_worked") == 4.0
        return found if ready else None

    rows = wait_for("данные в отчёте по водителям", driver_rows) or {}
    row = rows.get(ivanov["id"], {})
    check("КП-11", "Иванов: 8 ч за рулём, по дням 3.5 и 4.5",
          row.get("hours_by_day") == {"2026-11-02": 3.5, "2026-11-03": 4.5} and row.get("distance_km") == 210.0,
          str(row.get("hours_by_day")))
    row = rows.get(petrov["id"], {})
    check("КП-11", "Петров: ночная поездка разделена между двумя днями по 2 ч",
          row.get("hours_by_day") == {"2026-11-04": 2.0, "2026-11-05": 2.0}, str(row.get("hours_by_day")))
    rows = call("manager", "GET", "reports/drivers?from=2026-11-05&to=2026-11-05")[1]["rows"]
    row = next((r for r in rows if r["driver_id"] == petrov["id"]), {})
    check("КП-11", "отчёт за один день считает только часы этого дня",
          row.get("hours_worked") == 2.0 and row.get("distance_km") == 150.0, str(row.get("hours_worked")))

    print("\nОбслуживание задним числом")
    status, order = call("mechanic", "POST", "maintenance/orders",
                         {"vehicle_id": taxi["id"], "kind": "repair", "reason": "скрип тормозов", "at": "2026-11-05T06:00"})
    refused("БП-8", "нельзя оформить ремонт на время, когда машина была в рейсе",
            call("mechanic", "POST", f"maintenance/orders/{order['id']}/start", {"at": "2026-11-05T08:00"}),
            text="в поездке")
    refused("БП-4", "ремонт, открытый механиком, запрещает выпуск сразу, без ожидания событий",
            start_trip(taxi, kuznetsov, local(datetime.now(BUSINESS_TZ) - timedelta(minutes=2)),
                       local(datetime.now(BUSINESS_TZ) + timedelta(hours=1))), text="скрип тормозов")

    print("\nНе выполненная вовремя заявка")
    wait_seconds = (this_minute + timedelta(minutes=1) - datetime.now(BUSINESS_TZ)).total_seconds() + 2
    if wait_seconds > 0:
        time.sleep(wait_seconds)
    expired = call("dispatcher", "GET", "trips/bookings?status=expired")[1]
    check("ФТ-16", "заявка, по которой машина не выехала, сама помечена как невыполненная",
          any(b["id"] == short["id"] for b in expired))

    print()
    if failed:
        print(f"ИТОГ: есть ошибки ({len(failed)}): {', '.join(failed)}")
        sys.exit(1)
    print("ИТОГ: все проверки пройдены")


if __name__ == "__main__":
    main()
