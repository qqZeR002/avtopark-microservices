"""Обращение к сервису поездок: когда машина была в рейсе."""
import os

import httpx
from fastapi import HTTPException

TRIPS_URL = os.getenv("TRIPS_URL", "http://trips:8000")


def trips_of(vehicle_id: int) -> list[dict]:
    """Если сервис поездок недоступен, работу механика не оформляем: нельзя проверить,
    что машина в это время стояла в парке."""
    try:
        response = httpx.get(f"{TRIPS_URL}/trips", params={"vehicle_id": vehicle_id}, timeout=5)
        response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "Сервис поездок недоступен: нельзя проверить, что машина в парке")
    return response.json()
