"""Обращение к сервису обслуживания: какие заявки сейчас запрещают выпуск машины."""
import os

import httpx
from fastapi import HTTPException

MAINTENANCE_URL = os.getenv("MAINTENANCE_URL", "http://maintenance:8000")


def blocking_orders(vehicle_id: int) -> list[str]:
    try:
        response = httpx.get(f"{MAINTENANCE_URL}/orders",
                             params={"vehicle_id": vehicle_id, "status": "waiting,in_progress"}, timeout=5)
        response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "Сервис обслуживания недоступен: нельзя проверить, не в ремонте ли машина, "
                                 "выпуск отложен")
    reasons = []
    for order in response.json():
        if order["status"] == "in_progress":
            reasons.append(f"машина у механика (заявка №{order['id']})")
        elif order["blocking"]:
            reasons.append(f"ремонт по заявке №{order['id']}: {order.get('reason') or ''}")
    return reasons
