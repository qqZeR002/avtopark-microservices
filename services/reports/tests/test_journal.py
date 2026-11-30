"""Тесты текстов журнала. Запуск: cd services/reports && python -m pytest"""
from app import journal

BOOKING = {"booking_id": 4, "client_name": "ООО Ромашка", "client_phone": "+375291112233",
           "purpose": "Переезд офиса", "planned_start": "2026-11-10T07:00:00+00:00",
           "planned_end": "2026-11-10T10:00:00+00:00", "vehicle_plate": None, "driver_name": None,
           "cancel_reason": None, "by": "dispatcher"}


def test_booking_created_and_cancelled():
    text = journal.describe("booking.created", BOOKING)
    assert "Заявка №4" in text and "ООО Ромашка" in text and "10.11.2026 10:00" in text
    assert "машина не назначена" in text
    cancelled = journal.describe("booking.cancelled", {**BOOKING, "cancel_reason": "клиент передумал"})
    assert "отменена" in cancelled and "клиент передумал" in cancelled


def test_trip_finished_with_defect_and_delay():
    text = journal.describe("trip.finished", {
        "trip_id": 9, "finished_at": "2026-11-10T09:30:00+00:00", "vehicle_plate": "1234 AB-7",
        "distance_km": 42, "late_minutes": 30, "defect": "стучит подвеска"})
    assert "опоздание 30 мин" in text and "стучит подвеска" in text


def test_automatic_and_manual_orders():
    data = {"order_id": 3, "kind": "to", "vehicle_plate": "1234 AB-7", "reason": "пробег 9500 км",
            "blocking": False, "by": None}
    assert "создана автоматически" in journal.describe("maintenance.ordered", data)
    manual = journal.describe("maintenance.ordered", {**data, "kind": "repair", "blocking": True, "by": "mechanic"})
    assert "открыта механиком" in manual and "не выезжает" in manual


def test_event_moment_uses_time_entered_by_employee():
    event = {"type": "trip.started", "at": "2026-11-27T10:00:00+00:00",
             "data": {"started_at": "2026-11-10T07:00:00+00:00"}}
    assert journal.event_moment(event).day == 10
    booking = {"type": "booking.created", "at": "2026-11-27T10:00:00+00:00", "data": BOOKING}
    assert journal.event_moment(booking).day == 27
