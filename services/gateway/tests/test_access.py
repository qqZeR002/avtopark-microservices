"""Тесты прав доступа (ФТ-13). Запуск: cd services/gateway && python -m pytest"""
import pytest

from app.access import ALL_ROLES, allowed_roles


@pytest.mark.parametrize("service", ["fleet", "trips", "maintenance"])
def test_everyone_can_read_fleet_trips_and_orders(service):
    assert allowed_roles(service, "GET") == ALL_ROLES


@pytest.mark.parametrize("service, role", [
    ("fleet", "admin"),
    ("trips", "dispatcher"),
    ("maintenance", "mechanic"),
])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_only_own_role_can_change_data(service, role, method):
    assert allowed_roles(service, method) == {role}


def test_reports_are_for_manager_only():
    assert allowed_roles("reports", "GET") == {"manager"}
    assert allowed_roles("reports", "POST") == set()


def test_journal_is_visible_to_everyone():
    assert allowed_roles("reports", "GET", "journal") == ALL_ROLES
    assert allowed_roles("reports", "GET", "vehicles") == {"manager"}
    assert allowed_roles("reports", "POST", "journal") == set()


def test_unknown_service_gives_no_write_access():
    assert allowed_roles("unknown", "POST") == set()
