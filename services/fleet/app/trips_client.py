"""Обращение к сервису поездок перед списанием машины или увольнением водителя (БП-14)."""
import os

import httpx
from fastapi import HTTPException

TRIPS_URL = os.getenv("TRIPS_URL", "http://trips:8000")


def _post(path: str, params: dict):
    try:
        return httpx.post(f"{TRIPS_URL}{path}", params=params, timeout=5)
    except httpx.HTTPError:
        raise HTTPException(503, "Сервис поездок недоступен, сейчас нельзя проверить, свободны ли машина и водитель")


def retire(kind: str, item_id: int, label: str):
    """Сервис поездок под блокировкой проверяет, что нет поездки и заявок, и запрещает новые назначения.
    Если сервис недоступен, отказываем: проверить нельзя, а ошибка оставила бы клиентов без машины."""
    response = _post("/usage/retire", {"kind": kind, "item_id": item_id, "label": label})
    if response.status_code == 409:
        raise HTTPException(409, response.json()["detail"])
    if response.status_code != 200:
        raise HTTPException(503, "Сервис поездок ответил с ошибкой")


def restore(kind: str, item_id: int):
    response = _post("/usage/restore", {"kind": kind, "item_id": item_id})
    if response.status_code != 200:
        raise HTTPException(503, "Сервис поездок ответил с ошибкой")
