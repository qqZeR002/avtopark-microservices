"""Обращение к справочнику: механик открывает заявку на машину по её номеру в справочнике."""
import os

import httpx
from fastapi import HTTPException

FLEET_URL = os.getenv("FLEET_URL", "http://fleet:8000")


def get_vehicle(vehicle_id: int) -> dict:
    try:
        response = httpx.get(f"{FLEET_URL}/vehicles/{vehicle_id}", timeout=5)
    except httpx.HTTPError:
        raise HTTPException(503, "Справочник машин недоступен, попробуйте позже")
    if response.status_code == 404:
        raise HTTPException(404, "Машина не найдена")
    if response.status_code != 200:
        raise HTTPException(503, "Справочник машин ответил с ошибкой")
    return response.json()
