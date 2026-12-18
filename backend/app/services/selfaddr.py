"""Адреса сервера при смене домена или IP: вход, звонки и ссылки продолжают работать без правки `.env`.

* Вход. Страница, открытая по HTTPS с любого имени, которое ведёт на этот сервер, проходит проверку Origin (config.same_origin_https).
* Звонки. Если LiveKit опубликован на том же адресе, что и приложение (`wss://<адрес>/livekit`, так ставит установщик), браузер получает
  адрес LiveKit с тем именем, по которому открыта страница (livekit_url).
* Ссылки в письмах, приглашениях Outlook и настройках приложения строятся от основного адреса (APP_PUBLIC_URL). Сервер раз в 5 минут
  проверяет его имя в DNS. Если имени больше нет (два ответа подряд «такого имени нет»), ссылки строятся от адреса, по которому входили
  последним (адреса успешных входов хранятся 30 дней). Имя вернулось — снова основной адрес. Временный сбой DNS ничего не меняет.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from urllib.parse import urlsplit, urlunsplit

from ..config import Settings, _host_is_ip, normalize_origin, origin_allowed, same_origin_https

log = logging.getLogger(__name__)

KEY = "selfaddr:seen"
KEEP_S = 30 * 86400
CHECK_S = 300
GONE_AFTER = 2            # подряд ответов «имени нет», после которых основной адрес считается пропавшим
_NO_NAME = {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)}


def livekit_url(settings: Settings, headers) -> str:
    """Адрес LiveKit для браузера: с именем страницы, если LiveKit — на том же адресе, что приложение, и страница открыта с этого сервера."""
    url = settings.livekit_public_url
    origin, host = headers.get("origin"), headers.get("host")
    if not url or not origin or not same_origin_https(origin, host) or not origin_allowed(origin, settings, host):
        return url
    lk = urlsplit(url)
    if lk.netloc.lower() != urlsplit(settings.app_public_url).netloc.lower():
        return url                                              # LiveKit на отдельном адресе — его администратор задаёт сам
    return urlunsplit(("wss", normalize_origin(origin).split("://", 1)[1], lk.path, lk.query, ""))


class SelfAddress:
    def __init__(self, settings: Settings, redis) -> None:
        self._settings = settings
        self._redis = redis
        self.configured = settings.link_base
        self.base = self.configured                             # адрес для ссылок сейчас
        self.state = "unknown"                                  # ok | gone | unknown (имя не проверялось или DNS не ответил)
        self.misses = 0
        self.checked_at = 0

    @property
    def origin(self) -> str:
        return normalize_origin(self.base) or self.base

    async def note(self, origin: str | None, host: str | None) -> None:
        """Успешный вход: запомнить адрес, если его нет в настройках (новое имя сервера)."""
        o = normalize_origin(origin or "")
        if not o or o in self._settings.allowed_origin_set or not same_origin_https(o, host):
            return
        try:
            await self._redis.hset(KEY, o, int(time.time()))
        except Exception:  # noqa: BLE001 — вход не зависит от учёта адресов
            log.debug("адрес входа не записан", exc_info=True)

    async def seen(self) -> list[dict]:
        """Адреса входа, которых нет в настройках: новые первыми. Старше 30 дней удаляются."""
        try:
            raw = await self._redis.hgetall(KEY)
        except Exception:  # noqa: BLE001
            return []
        now, out, old = time.time(), [], []
        for k, v in (raw or {}).items():
            k = k.decode() if isinstance(k, bytes) else str(k)
            ts = int(v)
            if now - ts > KEEP_S or k in self._settings.allowed_origin_set:
                old.append(k)
            else:
                out.append({"origin": k, "last_login": ts})
        if old:
            try:
                await self._redis.hdel(KEY, *old)
            except Exception:  # noqa: BLE001
                pass
        return sorted(out, key=lambda x: -x["last_login"])

    async def _resolves(self, host: str) -> bool | None:
        """True — имя есть в DNS, False — имени нет, None — DNS не ответил определённо."""
        try:
            await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None), 10)
            return True
        except socket.gaierror as e:
            return False if e.errno in _NO_NAME else None
        except (OSError, asyncio.TimeoutError):
            return None

    async def check(self) -> None:
        self.checked_at = int(time.time())
        host = urlsplit(self.configured).hostname
        if not host or host == "localhost" or _host_is_ip(host):
            self.state, self.base = "unknown", self.configured   # адрес-IP изнутри контейнера не проверить
            return
        ok = await self._resolves(host)
        if ok is None:
            self.state = "unknown"
            return
        if ok:
            if self.base != self.configured:
                log.warning("основной адрес снова в DNS — ссылки снова строятся от него", extra={"address": self.configured})
            self.misses, self.state, self.base = 0, "ok", self.configured
            return
        self.misses += 1
        if self.misses < GONE_AFTER:
            return
        self.state = "gone"
        for s in await self.seen():
            h = urlsplit(s["origin"]).hostname or ""
            if _host_is_ip(h) or await self._resolves(h):
                if self.base != s["origin"]:
                    log.warning("основного адреса нет в DNS — ссылки строятся от адреса последнего входа",
                                extra={"address": self.configured, "now": s["origin"]})
                self.base = s["origin"]
                return

    async def run(self) -> None:
        while True:
            try:
                await self.check()
            except Exception:  # noqa: BLE001 — цикл не должен останавливаться
                log.exception("проверка адреса сервера")
            await asyncio.sleep(CHECK_S)

    async def view(self) -> dict:
        return {"configured": self.configured, "links": self.base, "state": self.state, "checked_at": self.checked_at, "seen": await self.seen()}
