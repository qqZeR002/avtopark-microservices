# Для разработчика: API, тесты, настройки

Здесь техническая часть, которая не нужна для понимания самой системы. Общее описание
в [README](../README.md), устройство сервисов в [architecture.md](architecture.md).

## Адреса API

Все запросы идут через шлюз `http://localhost:8080` с заголовком `Authorization: Bearer <токен>`.
Токен выдаёт `POST /api/login`.

| Метод и адрес | Что делает | Роль |
|---------------|------------|------|
| `POST /api/login` | вход, выдаёт токен | все |
| `GET /api/users` | логины и ФИО сотрудников | все |
| `GET /api/health` | состояние всех сервисов | без входа |
| `GET /api/fleet/vehicles?category=C` | список машин | все |
| `POST /api/fleet/vehicles` | поставить машину на учёт (одометр, последнее ТО) | admin |
| `PATCH /api/fleet/vehicles/{id}` | списать или вернуть машину | admin |
| `GET`, `POST`, `PATCH /api/fleet/drivers…` | то же для водителей (категории, срок прав) | все / admin |
| `GET /api/trips/bookings?status=new,assigned&date_from=…&date_to=…` | заявки клиентов с предупреждениями | все |
| `POST /api/trips/bookings` | записать заявку (вид поездки, машина и водители сразу или позже) | dispatcher |
| `PATCH /api/trips/bookings/{id}` | перенести, назначить, сменить, снять назначение (`unassign`) | dispatcher |
| `POST /api/trips/bookings/{id}/cancel` | отменить с причиной | dispatcher |
| `POST /api/trips/bookings/{id}/start` | выпустить машину по заявке (отметки осмотров) | dispatcher |
| `GET /api/trips/availability?start=…&end=…&category=D&mode=team` | свободные машины и водители | все |
| `GET /api/trips/check-slot?start=…&end=…&category=D&mode=single` | получится ли перевозка; если нет, почему и какое время или день подойдут | все |
| `GET /api/trips/status` | допуск машин, пробег до ТО, кто в поездке и опаздывает | все |
| `GET /api/trips/trips?status=active&vehicle_id=1&driver_id=2` | список поездок | все |
| `POST /api/trips/trips` | срочный выпуск без заявки | dispatcher |
| `POST /api/trips/trips/{id}/finish` | принять машину (одометр, замечания) | dispatcher |
| `GET /api/maintenance/orders?status=waiting&kind=repair` | заявки механику | все |
| `POST /api/maintenance/orders` | механик сам открывает заявку на ремонт или ТО | mechanic |
| `POST /api/maintenance/orders/{id}/start` | начать работу | mechanic |
| `POST /api/maintenance/orders/{id}/finish` | завершить работу | mechanic |
| `GET /api/reports/journal?from=…&to=…&kind=booking&booking_id=…` | журнал событий | все |
| `GET /api/reports/vehicles?from=2026-11-02&to=2026-11-08` | отчёт по машинам | manager |
| `GET /api/reports/drivers?from=…&to=…` | отчёт по водителям | manager |

Вид поездки (`mode`): `single` обычная, `team` без остановок вдвоём, `multiday` многодневный рейс.

## Примеры запросов

```bash
# вход: получаем токен диспетчера
TOKEN=$(curl -s localhost:8080/api/login -H 'Content-Type: application/json' \
  -d '{"login":"dispatcher","password":"dispatcher_demo"}' | python3 -c 'import sys,json; print(json.load(sys.stdin)["token"])')

# получится ли перевозка 20.12 с 12:00 до 15:00 на автобусе
curl -s 'localhost:8080/api/trips/check-slot?start=2026-12-20T12:00&end=2026-12-20T15:00&category=D' \
  -H "Authorization: Bearer $TOKEN"

# заявка клиента, сразу с машиной 1 и водителем 1
curl -s localhost:8080/api/trips/bookings -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"client_name":"ООО Ромашка","client_phone":"+375291112233","purpose":"Переезд офиса",
       "category":"B","planned_start":"2026-12-20T09:00","planned_end":"2026-12-20T12:00",
       "vehicle_id":1,"driver_id":1}'

# многодневный рейс с двумя водителями
curl -s localhost:8080/api/trips/bookings -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"client_name":"Турфирма","client_phone":"+375295554433","purpose":"Тур",
       "category":"D","mode":"multiday","planned_start":"2026-12-22T08:00","planned_end":"2026-12-25T18:00",
       "vehicle_id":3,"driver_id":4,"co_driver_id":5}'

# срочный выпуск без заявки (время выезда можно не указывать, тогда текущее)
curl -s localhost:8080/api/trips/trips -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"vehicle_id":2,"driver_id":2,"purpose":"Доставка","planned_end":"2026-12-20T18:00",
       "medic":"Белова Т. П.","inspector":"Жуков С. А."}'

# приём машины: одометр и замечания водителя (без замечаний "defect" не указывать)
curl -s localhost:8080/api/trips/trips/1/finish -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"odometer_km":10042,"defect":"стучит подвеска"}'
```

## Тесты

Правила вынесены в отдельные файлы (`rules.py`, `calc.py`, `journal.py`, права ролей
в `gateway/app/access.py`) и проверяются модульными тестами без базы и сети:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
for s in gateway trips maintenance reports; do (cd services/$s && ../../.venv/bin/python -m pytest -q); done
```

Сквозной сценарий проверяет все критерии приёмки на запущенной системе:

```bash
python3 scripts/check_requirements.py                # без остановки сервисов
python3 scripts/check_requirements.py --with-outage  # ещё останавливает сервис обслуживания (КП-13)
```

Оба набора запускаются в GitHub Actions при каждой отправке кода (вкладка Actions).

## Запуск рядом с другой копией

Если порты 8080 или 15672 заняты, задайте свои и отдельное имя проекта Docker:

```bash
COMPOSE_PROJECT_NAME=avtopark-2 GATEWAY_PORT=8081 RABBIT_UI_PORT=15673 docker compose up -d --build --wait
BASE_URL=http://localhost:8081 COMPOSE_PROJECT_NAME=avtopark-2 python3 scripts/check_requirements.py --with-outage
```

## Настройки

Все значения по умолчанию учебные. Для настоящей установки скопируйте `.env.example` в `.env`.
Там задаются пароли, сотрудники (`USERS`), интервалы ТО, лимиты часов водителя, праздники,
предельная средняя скорость и пределы долгих поездок.

## Диаграммы

Исходники в `docs/diagrams/*.puml`. Перерисовать картинки после правки:

```bash
docker run --rm -v "$PWD/docs/diagrams:/work" -w /work plantuml/plantuml -tpng -charset UTF-8 "*.puml"
```
