"""Список машин и водителей для нулевых строк отчёта."""
import os

import httpx

FLEET_URL = os.getenv("FLEET_URL", "http://fleet:8000")


def items(kind: str) -> list[dict]:
    """Только действующие. Справочник недоступен - отчёт строится без нулевых строк."""
    try:
        response = httpx.get(f"{FLEET_URL}/{kind}", timeout=5)
        response.raise_for_status()
    except httpx.HTTPError:
        return []
    return [item for item in response.json() if item["active"]]
