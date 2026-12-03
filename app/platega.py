"""Platega (СБП) — создание платёжной ссылки и проверка статуса.

Доки: https://docs.platega.com
Авторизация: заголовки X-MerchantId + X-Secret.
"""
from __future__ import annotations

import hmac

import httpx

# Статусы транзакции у Platega
PAID = {"CONFIRMED"}
DEAD = {"CANCELED", "CANCELLED", "EXPIRED", "FAILED", "CHARGEBACKED", "DECLINED"}


class PlategaError(Exception):
    pass


class Platega:
    def __init__(self, merchant_id: str, secret: str, base_url: str, method: int = 2,
                 email_tpl: str = "tg{uid}@telezhka.bot"):
        self.merchant_id = merchant_id
        self.secret = secret
        self.method = method
        self.email_tpl = email_tpl
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=20,
            headers={"X-MerchantId": merchant_id, "X-Secret": secret, "Content-Type": "application/json"},
        )

    async def close(self):
        await self.http.aclose()

    @staticmethod
    def _err(r: httpx.Response) -> PlategaError:
        try:
            j = r.json()
            msg = f"{j.get('code')}: {j.get('message')} {j.get('data') or ''} trace={j.get('traceId')}"
        except Exception:
            msg = r.text[:300]
        return PlategaError(f"HTTP {r.status_code} {msg}")

    async def create(self, rub: int, description: str, payload: str, uid: int,
                     return_url: str, fail_url: str) -> dict:
        """Возвращает {'transactionId', 'redirect', 'status', 'expiresIn', ...}."""
        body = {
            "paymentMethod": self.method,
            "paymentDetails": {"amount": rub, "currency": "RUB"},
            "description": description[:250],
            "return": return_url,
            "failedUrl": fail_url,
            "payload": payload,
            "metadata": {"userId": str(uid), "user_email": self.email_tpl.format(uid=uid)},
        }
        r = await self.http.post("/transaction/process", json=body)
        if r.status_code != 200:
            raise self._err(r)
        data = r.json()
        if not data.get("transactionId") or not data.get("redirect"):
            raise PlategaError(f"странный ответ: {data}")
        return data

    async def status(self, tx_id: str) -> str:
        r = await self.http.get(f"/transaction/{tx_id}")
        if r.status_code == 404:
            return "NOT_FOUND"
        if r.status_code != 200:
            raise self._err(r)
        return str(r.json().get("status", "")).upper()

    def check_headers(self, merchant_id: str | None, secret: str | None) -> bool:
        """Колбэк Platega приходит с теми же X-MerchantId / X-Secret."""
        return bool(merchant_id and secret) \
            and hmac.compare_digest(merchant_id, self.merchant_id) \
            and hmac.compare_digest(secret, self.secret)
