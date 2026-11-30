"""Кто что может делать (ФТ-13). Файл не знает про сеть, поэтому легко тестируется.

Смотреть справочники, поездки, заявки клиентов, заявки механикам и журнал могут все роли,
отчёты - только руководитель. Изменять данные в каждом сервисе может только «своя» роль:
заявки клиентов и поездки - диспетчер, обслуживание - механик, справочники - администратор.
"""

ALL_ROLES = frozenset({"admin", "dispatcher", "mechanic", "manager"})

# Кто может изменять данные в каждом сервисе
WRITE_ROLES = {
    "fleet": frozenset({"admin"}),
    "trips": frozenset({"dispatcher"}),
    "maintenance": frozenset({"mechanic"}),
}

READ_ONLY_FOR = {
    "reports": frozenset({"manager"}),
}

# Разделы, которые можно смотреть всем, хотя сервис в целом закрыт (журнал событий)
PUBLIC_READ = {("reports", "journal")}


def allowed_roles(service: str, method: str, path: str = "") -> frozenset[str]:
    if method == "GET" and (service, path.strip("/").split("/")[0]) in PUBLIC_READ:
        return ALL_ROLES
    if service in READ_ONLY_FOR:
        return READ_ONLY_FOR[service] if method == "GET" else frozenset()
    if method == "GET":
        return ALL_ROLES
    return WRITE_ROLES.get(service, frozenset())
