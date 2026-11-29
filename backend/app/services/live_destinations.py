"""Внешние площадки трансляций (RUTUBE, VK Видео, YouTube, Twitch, произвольный RTMP/RTMPS): настройки, проверка, подключение «на лету», состояние по каждой площадке.

Один процесс Egress уже формирует картинку; площадки — дополнительные адреса его RTMP-выхода (`update_stream` добавляет и убирает их, не прерывая эфир, MP4 и HLS). Ошибка одной
площадки остаётся её ошибкой: остальные, собственный просмотр и конференция продолжают работать.

Ключ потока — как пароль: хранится зашифрованно (AAD привязан к строке), наружу не отдаётся ни в API, ни в журнал, ни в сообщения об ошибках (`scrub`). Адреса проверяются от SSRF:
сервер Egress не должен ходить на внутренние адреса организации по просьбе владельца комнаты, поэтому по умолчанию разрешены только адреса в интернете (`is_global`), а внутренние сети
включает администратор (`allow_private_destinations`)."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import uuid
from datetime import datetime, timezone
from urllib.parse import SplitResult, urlsplit

from livekit.protocol import egress as eg
from sqlalchemy import func, select

from ..models import Broadcast, LiveDestination, Room
from .settings import SettingsError

log = logging.getLogger("app.live")

RELAY_KEY = "live:relay:{}"            # эфир идёт через службу ретрансляции: значение — локальный адрес, откуда площадки читают поток
RELAY_WARMUP_S = 45                    # первые секунды эфира поток ещё не опубликован в MediaMTX: повторы службы в это время не ошибка площадки
RELAY_UNAVAILABLE = "Служба ретрансляции недоступна. Внешняя площадка не подключена."
PLATFORMS = {"rutube": "RUTUBE", "vk": "VK Видео", "youtube": "YouTube", "twitch": "Twitch", "custom": "Другой RTMP/RTMPS-сервер"}
KEY_RE = re.compile(r"^[A-Za-z0-9_\-.~:@%+=&?/!*]{1,512}$")
PATH_RE = re.compile(r"^(/[A-Za-z0-9_\-.~%+=:@]{1,120}){0,6}$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,251}[A-Za-z0-9])?$")
DENY_PORTS = {1433, 1521, 2375, 2376, 3306, 5432, 5672, 6379, 8200, 9200, 11211, 27017}


class DestinationError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def scrub(text: str, *secrets: str) -> str:
    """Убирает ключ (и адрес вместе с ключом) из текста ошибки перед записью в журнал и интерфейс."""
    out = text or ""
    for s in secrets:
        if s and len(s) >= 4:
            out = out.replace(s, "***")
    return re.sub(r"(rtmps?://[^\s/]+/[^\s/]*)/[^\s]*", r"\1/***", out)[:300]


def normalize_server_url(raw: str) -> tuple[str, str, int]:
    """Адрес сервера без ключа → (адрес, хост, порт). Только rtmp/rtmps; без логина, параметров и пробелов; разумный порт и путь."""
    url = (raw or "").strip()
    if len(url) > 400:
        raise DestinationError("bad_url", "Адрес сервера: rtmp://… или rtmps://…, без пробелов.")
    u, host, port = rtmp_endpoint(url)
    if u.query:
        raise DestinationError("bad_url", "В адресе сервера не должно быть логина, параметров и «#»: ключ вводится отдельно.")
    path = (u.path or "").rstrip("/")
    if not PATH_RE.match(path):
        raise DestinationError("bad_path", "Путь в адресе сервера содержит недопустимые знаки.")
    netloc = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{netloc}{':' + str(port) if u.port is not None else ''}{path}", host, port


def rtmp_endpoint(url: str) -> tuple[SplitResult, str, int]:
    """Проверяет адрес соединения отдельно от пути и параметров ключа потока."""
    if not url or re.search(r"[\s\x00-\x1f]", url):
        raise DestinationError("bad_url", "Адрес сервера: rtmp://… или rtmps://…, без пробелов.")
    try:
        u = urlsplit(url)
    except ValueError:
        raise DestinationError("bad_url", "Некорректный адрес сервера.") from None
    if u.scheme.lower() not in ("rtmp", "rtmps"):
        raise DestinationError("bad_scheme", "Поддерживаются только адреса rtmp:// и rtmps://.")
    if u.username is not None or u.password is not None or "#" in url:
        raise DestinationError("bad_url", "В адресе сервера не должно быть логина, параметров и «#»: ключ вводится отдельно.")
    host = (u.hostname or "").lower()
    if not host or not (HOST_RE.match(host) or _is_ip(host)):
        raise DestinationError("bad_host", "В адресе нет корректного имени сервера.")
    try:
        port = u.port if u.port is not None else (443 if u.scheme == "rtmps" else 1935)
    except ValueError:
        raise DestinationError("bad_port", "Некорректный порт в адресе сервера.") from None
    if not (1 <= port <= 65535) or port in DENY_PORTS or (port < 1024 and port not in (80, 443)):
        raise DestinationError("bad_port", f"Порт {port} для вещания не разрешён (обычно 1935 для rtmp и 443 для rtmps).")
    return u, host, port


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


async def check_host_allowed(host: str, *, allow_private: bool) -> list[str]:
    """Возвращает проверенные адреса. Приватные сети и loopback доступны по разрешению администратора."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        raise DestinationError("dns", "Имя сервера не найдено: проверьте адрес.") from None
    addrs = sorted({i[4][0] for i in infos})
    if not addrs:
        raise DestinationError("dns", "Имя сервера не найдено: проверьте адрес.")
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_loopback and allow_private:
            continue                              # свой приёмник на этом же сервере (проверки); в продакшене внутреннюю сеть открывает администратор
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise DestinationError("forbidden_address", "Этот адрес сервера не разрешён: он ведёт во внутреннюю или служебную сеть.")
        if not ip.is_global and not allow_private:
            raise DestinationError("private_address", "Адрес сервера ведёт во внутреннюю сеть. Администратор может разрешить такие серверы (Администрирование → Трансляции).")
    return addrs


def full_url(server_url: str, key: str) -> str:
    return f"{server_url.rstrip('/')}/{key.lstrip('/')}"


def clean_key(raw: str) -> str:
    key = (raw or "").strip()
    if not KEY_RE.match(key):
        raise DestinationError("bad_key", "Ключ потока: от 1 до 512 знаков без пробелов (латиница, цифры и знаки - _ . ~ : @ % + = & ? / ! *).")
    return key


def clean_watch_url(raw: str | None) -> str | None:
    v = (raw or "").strip()
    if not v:
        return None
    if len(v) > 400 or not re.match(r"^https://[^\s/]+(/\S*)?$", v):
        raise DestinationError("bad_watch_url", "Ссылка для зрителей на площадке: https://… без пробелов.")
    return v


class Destinations:
    def __init__(self, settings_svc, redis, api, journal=None):
        self._svc, self._r, self.api, self.journal = settings_svc, redis, api, journal
        self.relay = None                 # Без RelayClient внешние площадки недоступны

    # ------------------------------------------------------------------ шифрование
    def _aad(self, did) -> bytes:
        return f"live_destination.{did}".encode()

    def _encrypt(self, did, key: str) -> str:
        if self._svc.box is None:
            raise DestinationError("no_master_key", "APP_MASTER_KEY не задан — ключ потока сохранить нельзя.", 409)
        return self._svc.box.encrypt(key, aad=self._aad(did))

    def _decrypt(self, row: LiveDestination) -> str:
        if not row.key_enc or self._svc.box is None:
            return ""
        try:
            return self._svc.box.decrypt(row.key_enc, aad=self._aad(row.id))
        except Exception:  # noqa: BLE001 — повреждённый ключ не должен ронять запуск эфира
            return ""

    # ------------------------------------------------------------------ CRUD
    @staticmethod
    def public(row: LiveDestination) -> dict:
        return {"id": str(row.id), "platform": row.platform, "platform_name": PLATFORMS.get(row.platform, row.platform), "name": row.name, "server_url": row.server_url,
                "channel": row.channel, "watch_url": row.watch_url, "enabled": row.enabled, "has_key": bool(row.key_enc), "status": row.status,
                "last_ok_at": row.last_ok_at, "last_error": row.last_error}

    async def rows(self, db, room: Room) -> list[LiveDestination]:
        return list((await db.execute(select(LiveDestination).where(LiveDestination.room_id == room.id).order_by(LiveDestination.position, LiveDestination.created_at))).scalars())

    async def _policy(self, db, platform: str):
        cfg = await self._svc.get(db, "live")
        if platform not in PLATFORMS:
            raise DestinationError("bad_platform", "Неизвестная площадка.")
        if not getattr(cfg, f"allow_{platform}", True):
            raise DestinationError("platform_forbidden", f"Площадка «{PLATFORMS[platform]}» отключена администратором сервера.", 403)
        return cfg

    async def _ensure_unique(self, db, room_id, url: str, key: str, skip=None) -> None:
        """Один и тот же сервер с тем же ключом — одна площадка: Egress держит один выход на адрес, и у второй записи статус навсегда оставался «подключается»."""
        for other in (await db.execute(select(LiveDestination).where(LiveDestination.room_id == room_id, LiveDestination.server_url == url))).scalars():
            if other.id != skip and self._decrypt(other) == key:
                raise DestinationError("duplicate", f"Эта площадка уже добавлена: «{other.name}» — тот же сервер и ключ потока.", 409)

    async def create(self, db, room: Room, body: dict) -> LiveDestination:
        platform = str(body.get("platform") or "")
        cfg = await self._policy(db, platform)
        if (await db.execute(select(func.count()).select_from(LiveDestination).where(LiveDestination.room_id == room.id))).scalar_one() >= cfg.max_destinations:
            raise DestinationError("too_many", f"Площадок у комнаты не больше {cfg.max_destinations}.", 409)
        url, host, _ = normalize_server_url(str(body.get("server_url") or ""))
        await check_host_allowed(host, allow_private=cfg.allow_private_destinations)
        key = clean_key(str(body.get("key") or ""))
        await self._ensure_unique(db, room.id, url, key)
        name = " ".join(str(body.get("name") or PLATFORMS[platform]).split())[:120] or PLATFORMS[platform]
        did = uuid.uuid4()
        row = LiveDestination(id=did, room_id=room.id, platform=platform, name=name, server_url=url, key_enc=self._encrypt(did, key), channel=(str(body.get("channel") or "").strip()[:160] or None),
                              watch_url=clean_watch_url(body.get("watch_url")), enabled=bool(body.get("enabled", True)),
                              position=int((await db.execute(select(func.coalesce(func.max(LiveDestination.position), -1)).where(LiveDestination.room_id == room.id))).scalar_one()) + 1)
        db.add(row)
        await db.commit()
        return row

    async def update(self, db, row: LiveDestination, body: dict) -> LiveDestination:
        cfg = await self._svc.get(db, "live")
        url, key = row.server_url, None
        if "server_url" in body and str(body["server_url"]).strip() != row.server_url:
            url, host, _ = normalize_server_url(str(body["server_url"]))
            await check_host_allowed(host, allow_private=cfg.allow_private_destinations)
        if body.get("key"):
            key = clean_key(str(body["key"]))
        if url != row.server_url or key is not None:
            await self._ensure_unique(db, row.room_id, url, key if key is not None else self._decrypt(row), skip=row.id)
        row.server_url = url
        if key is not None:
            row.key_enc = self._encrypt(row.id, key)        # замена ключа; прежний нигде не остаётся
            row.status, row.last_error = "idle", None
        if "name" in body:
            row.name = " ".join(str(body["name"] or "").split())[:120] or row.name
        if "channel" in body:
            row.channel = (str(body["channel"] or "").strip()[:160] or None)
        if "watch_url" in body:
            row.watch_url = clean_watch_url(body["watch_url"])
        if "enabled" in body:
            row.enabled = bool(body["enabled"])
        await db.commit()
        return row

    # ------------------------------------------------------------------ проверка (без ключа площадки: ключ проверит сама площадка при начале эфира)
    async def probe(self, db, row: LiveDestination | None = None, *, server_url: str | None = None) -> dict:
        cfg = await self._svc.get(db, "live")
        url, host, port = normalize_server_url(server_url if server_url is not None else (row.server_url if row else ""))
        addrs = await check_host_allowed(host, allow_private=cfg.allow_private_destinations)
        ok, why = False, ""
        for a in addrs[:3]:
            try:
                _r, w = await asyncio.wait_for(asyncio.open_connection(a, port), timeout=5)
                w.close()
                ok = True
                break
            except (OSError, asyncio.TimeoutError) as exc:
                why = "время ожидания истекло" if isinstance(exc, asyncio.TimeoutError) else (exc.strerror or "соединение не установлено")
        return {"ok": ok, "message": "Сервер отвечает по сети. Ключ потока проверит сама площадка при начале эфира." if ok else f"Сервер не отвечает: {why}."}

    # ------------------------------------------------------------------ запуск эфира и «на лету»
    async def prepare_start(self, db, room: Room, *, relay_ready: bool) -> int:
        """Проверяет настройки площадок и возвращает только их число. Адреса остаются внутри службы ретрансляции."""
        cfg = await self._svc.get(db, "live")
        count = 0
        for row in await self.rows(db, room):
            if not row.enabled:
                continue
            try:
                await self._policy(db, row.platform)
                _u, host, _p = normalize_server_url(row.server_url)
                await check_host_allowed(host, allow_private=cfg.allow_private_destinations)
                key = self._decrypt(row)
                if not key:
                    raise DestinationError("no_key", "Ключ потока не задан или не читается: задайте его заново.")
                count += 1
                row.status, row.last_error = ("connecting", None) if relay_ready else ("failed", RELAY_UNAVAILABLE)
            except DestinationError as exc:
                row.status, row.last_error = "failed", exc.message[:290]
        await db.commit()
        return count

    # ------------------------------------------------------------------ ретрансляция: площадки вне конвейера Egress
    async def relay_src(self, broadcast: Broadcast) -> str | None:
        v = await self._r.get(RELAY_KEY.format(broadcast.id))
        return (v.decode() if isinstance(v, bytes) else v) or None

    async def relay_sync(self, db, broadcast: Broadcast, room: Room) -> None:
        """Привести службу ретрансляции к списку включённых площадок и забрать от неё состояния. Идемпотентно: вызывается при запуске и раз в 10 с из сверки, поэтому
        перезапуск службы или потеря её состояния устраняются сами. Адрес с ключом уходит в службу только при первом запуске и смене (отпечаток в ответе службы)."""
        src = await self.relay_src(broadcast)
        if src is None or self.relay is None:
            return
        rows = await self.rows(db, room)
        st = await self.relay.status()
        if st is None:
            pending = [row for row in rows if row.enabled and row.status == "connecting"]
            for row in pending:
                row.status, row.last_error = "failed", RELAY_UNAVAILABLE
            if pending:
                await db.commit()
            return
        want = {str(r.id): r for r in rows if r.enabled}
        allow_private = bool((await self._svc.get(db, "live")).allow_private_destinations) if want else False
        from ..relay.manager import fingerprint, scrub as _s, secrets_of  # noqa: PLC0415
        changed = False
        for rid, row in want.items():
            key = self._decrypt(row)
            if not key:
                new, err = "failed", "Ключ потока не задан или не читается: задайте его заново."
            else:
                url = full_url(row.server_url, key)
                cur = st.get(rid)
                if cur is None or cur.get("fp") != fingerprint(src, url, allow_private=allow_private):
                    ok = await self.relay.put(rid, src, url, allow_private=allow_private)
                    new, err = ("connecting", None) if ok else ("failed", RELAY_UNAVAILABLE)
                else:
                    state = cur.get("state")
                    err = _s(cur.get("error") or "", secrets_of(url)) or None
                    if state == "live":
                        new, err = "live", None
                        if row.status != "live":
                            row.last_ok_at = datetime.now(timezone.utc)
                    elif state == "retrying" and int(cur.get("fails") or 0) >= 2 and (datetime.now(timezone.utc) - broadcast.started_at).total_seconds() > RELAY_WARMUP_S:
                        new, err = "failed", (err or "площадка не принимает поток") + ". Повторы продолжаются сами; эфир и остальные площадки это не затрагивает."
                    else:
                        new, err = "connecting", None
            if (new, err) != (row.status, row.last_error):
                if new == "failed" and row.status != "failed" and self.journal is not None:
                    try:
                        self.journal.emit("storage", "live_destination_failed", level="warning", meeting_id=str(broadcast.meeting_id), message=f"{row.name}: {err}"[:300], data={"platform": row.platform})
                    except Exception:  # noqa: BLE001
                        pass
                row.status, row.last_error = new, err
                changed = True
        # служба одна на все эфиры: убираем только выключенные площадки этой комнаты и процессы удалённых площадок, а не площадки соседнего эфира
        extra = {rid for rid in st.keys() - want.keys() if not rid.startswith(("a-", "b-"))}   # «a-…»/«b-…» — дорожки зрителей, их ведёт LiveBroadcaster.audio_sync/low_sync
        if extra:
            known = {str(i) for i in (await db.execute(select(LiveDestination.id))).scalars()}
            own = {str(r.id) for r in rows}
            for rid in extra:
                if rid in own or rid not in known:
                    await self.relay.delete(rid)
        if changed:
            await db.commit()

    async def relay_stop(self, db, room_id: uuid.UUID) -> None:
        if self.relay is None:
            return
        for row in (await db.execute(select(LiveDestination).where(LiveDestination.room_id == room_id))).scalars():
            await self.relay.delete(str(row.id))

    async def set_live(self, db, broadcast: Broadcast, row: LiveDestination, enabled: bool) -> None:
        """Подключить площадку через службу ретрансляции. Старые выходы Egress можно только снять."""
        row.enabled = enabled
        key = self._decrypt(row)
        if not key:
            raise DestinationError("no_key", "Ключ потока не задан или не читается: задайте его заново.")
        url = full_url(row.server_url, key)
        relay_src = await self.relay_src(broadcast)
        if relay_src is not None and self.relay is not None:
            if enabled:
                cfg = await self._svc.get(db, "live")
                _u, host, _p = normalize_server_url(row.server_url)
                await check_host_allowed(host, allow_private=cfg.allow_private_destinations)
                ok = await self.relay.put(str(row.id), relay_src, url, allow_private=cfg.allow_private_destinations)
                row.status, row.last_error = ("connecting", None) if ok else ("failed", RELAY_UNAVAILABLE)
            else:
                await self.relay.delete(str(row.id))
                row.status = "finished"
            await db.commit()
            return
        if enabled:
            row.status, row.last_error = "failed", RELAY_UNAVAILABLE
        elif row.status in ("connecting", "live"):
            try:
                await self.api.update_stream(broadcast.egress_id, remove=[url])
            except Exception as exc:  # noqa: BLE001
                row.status, row.last_error = "failed", scrub(str(exc), key, url) or "Egress не принял изменение"
                await db.commit()
                raise DestinationError("egress", f"Не удалось снять площадку: {row.last_error}", 503) from None
        if not enabled:
            row.status, row.last_error = "finished", None
        await db.commit()

    def live_url(self, row: LiveDestination) -> str:
        return full_url(row.server_url, self._decrypt(row) or "")

    async def reconnect(self, db, broadcast: Broadcast, row: LiveDestination, old_url: str) -> None:
        """Ключ или адрес сменили во время эфира: прежний выход закрывается, поток идёт по новому. Иначе новый ключ начал бы работать только со следующего эфира."""
        if await self.relay_src(broadcast) is None:
            try:
                await self.api.update_stream(broadcast.egress_id, remove=[old_url])
            except Exception:  # noqa: BLE001 — прежний выход мог уже упасть: новый всё равно подключаем
                pass
        await self.set_live(db, broadcast, row, True)          # в службе ретрансляции новый адрес заменяет прежний процесс

    @staticmethod
    def _match(sr_url: str, row: LiveDestination, key: str) -> bool:
        """Egress скрывает ключ в адресах результатов: `rtmp://хост:порт/приложение/{начало...конец}`; порядок результатов произвольный (проверено на настоящем Egress:
        отсортированы по адресу). Площадку находим по адресу сервера и совпадению начала и конца ключа; неоднозначное совпадение не угадываем."""
        if key and sr_url == full_url(row.server_url, key):
            return True
        m = re.match(r"^(.*)/\{(.*?)\.\.\.(.*?)\}$", sr_url or "") or re.match(r"^(.*)/\{(\.\.\.)()\}$", sr_url or "")
        if not m:
            return False
        server, head, tail = m.group(1).rstrip("/").lower(), m.group(2).replace("...", ""), m.group(3)
        return server == row.server_url.rstrip("/").lower() and key.startswith(head) and key.endswith(tail)

    async def on_info(self, db, broadcast: Broadcast, info: eg.EgressInfo) -> None:
        """Снимает распознанные прямые выходы старого эфира, оставляя внутренние потоки и запись."""
        if await self.relay_src(broadcast) is not None:
            return
        results = [sr for sr in info.stream_results if sr.status != eg.StreamInfo.Status.FINISHED]
        if not results:
            return
        room = await db.get(Room, broadcast.room_id)
        if room is None:
            return
        rows = await self.rows(db, room)
        keys = {r.id: self._decrypt(r) for r in rows}
        remove = []
        for row in rows:
            key = keys[row.id]
            if not key:
                continue
            mine = [sr for sr in results if self._match(sr.url, row, key)]
            others = [r for r in rows if r.id != row.id and any(self._match(sr.url, r, keys[r.id]) for sr in mine)]
            if mine and not others:
                remove.append((row, full_url(row.server_url, key)))
        if not remove:
            return
        try:
            await self.api.update_stream(broadcast.egress_id, remove=[url for _, url in remove])
            error = RELAY_UNAVAILABLE
        except Exception:  # noqa: BLE001 — повторим при следующей сверке
            error = "Не удалось снять прежнее прямое подключение площадки. Отключение будет повторено."
        for row, _ in remove:
            row.status, row.last_error = "failed", error
        await db.commit()

    async def finish_all(self, db, room_id: uuid.UUID) -> None:
        """Эфир закончился: «идущие» и «подключающиеся» площадки переходят в «завершена» (ошибки остаются как есть)."""
        rows = (await db.execute(select(LiveDestination).where(LiveDestination.room_id == room_id, LiveDestination.status.in_(("live", "connecting"))))).scalars()
        for r in rows:
            r.status = "finished"
        await db.commit()
        await self.relay_stop(db, room_id)

    async def live_state(self, db, room: Room, broadcast: Broadcast | None) -> list[dict]:
        return [self.public(r) for r in await self.rows(db, room)]
