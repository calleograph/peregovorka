"""Клиент службы ретрансляции (`live-relay`). Площадки получают поток из MediaMTX отдельными процессами."""
from __future__ import annotations

import httpx


class RelayClient:
    def __init__(self, base: str, token: str):
        self.base, self.token = base.rstrip("/"), token

    def _h(self) -> dict:
        return {"X-Relay-Token": self.token}

    async def put(self, rid: str, src: str, url: str, audio: bool = False, low: bool = False, *, allow_private: bool = False) -> bool:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(3.0)) as c:
                return (await c.put(f"{self.base}/relays/{rid}", json={"src": src, "url": url, "audio": audio, "low": low, "allow_private": allow_private}, headers=self._h())).status_code == 204
        except httpx.HTTPError:
            return False

    async def delete(self, rid: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(3.0)) as c:
                return (await c.delete(f"{self.base}/relays/{rid}", headers=self._h())).status_code == 204
        except httpx.HTTPError:
            return False

    async def status(self) -> dict[str, dict] | None:
        """Состояние всех площадок по их идентификаторам; None — служба не ответила (состояния не трогаем)."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(3.0)) as c:
                r = await c.get(f"{self.base}/relays", headers=self._h())
            return {x["id"]: x for x in r.json()} if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
