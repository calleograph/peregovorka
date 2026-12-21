"""Единый слой файлового хранения.

*Профиль хранилища* (`storage_profiles`) создаёт администратор один раз: «Файловый сервер №1 → SMB → \\\\server\\share → учётная запись».
Функции (записи аудио, протоколы и материалы встречи, вложения чата, журнал) только выбирают профиль (`profile_id` в своей группе настроек) —
адрес и пароль второй раз не вводятся. Внутри профиля подпапки создаются сами:

    Audio/        записи аудио
    Transcripts/  стенограммы
    Protocols/    протокол и резюме (LLM)
    Chat/         переписка встречи и вложения чата
    Boards/       схемы доски (.drawio)
    Logs/         журнал
    Video/        видеозаписи встреч (MP4)

Все потребители работают через интерфейс `StorageBackend` (services/storage.py: локальный диск и SMB); ни чат, ни записи, ни протоколы не
реализуют SMB сами. Старые настройки (адрес прямо в группе, без профиля) продолжают работать как раньше — плоская раскладка без подпапок.
Если хранилище недоступно, `StorageError` поднимается вызывающему: файл не пропадает молча (вызывающий пишет ошибку в журнал).
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import release
from ..models import Protocol, Recording, StorageProfile, utcnow
from .settings import SettingsError, SettingsService, _StorageTarget, _first_error
from .storage import LocalStorage, SmbError, SmbStorage, StorageBackend, StorageError, build_storage
from .volumes import Volumes

log = logging.getLogger("app.filestore")

AUDIO, TRANSCRIPTS, PROTOCOLS, CHAT, BOARDS, LOGS, VIDEO = "Audio", "Transcripts", "Protocols", "Chat", "Boards", "Logs", "Video"
FOLDERS = (AUDIO, TRANSCRIPTS, PROTOCOLS, CHAT, BOARDS, LOGS, VIDEO)
# какая группа настроек выбирает профиль
FUNCTION_GROUPS = {"audio_storage": "Аудиозаписи", "video": "Видеозаписи", "storage": "Протоколы и материалы встречи", "chat_files": "Вложения чата", "journal": "Журнал"}
_CONFIG_KEYS = ("local_path", "smb_server", "smb_share", "smb_base_path", "smb_username", "smb_domain")
_EXTRA_KEYS = ("external_volume", "host_path")          # host_path — путь на сервере: помощник открывает его приложению как /data/ext/ИД (services/volumes.py). external_volume — отметка администратора: каталог — смонтированный внешний том (сетевая папка, диск): включает защиту от записи на системный диск при отключении


def _storage_config_patch(kind: str, config: dict) -> dict:
    if kind != "smb" or "smb_path" not in config:
        return config

    error = r"Укажите адрес сетевой папки целиком, например \\files.example.org\share\Папка"
    value = config["smb_path"]
    if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
        raise SettingsError(error)
    path = value.strip()
    if path[:6].lower() == "smb://":
        raw = path[6:]
        if any(c in raw for c in "\\?#"):
            raise SettingsError(error)
        server, *segments = raw.rstrip("/").split("/")
        try:
            parts = [server, *(unquote(part, errors="strict") for part in segments)]
        except UnicodeDecodeError:
            raise SettingsError(error) from None
    elif path.startswith(("\\\\", "//")):
        parts = path[2:].replace("/", "\\").rstrip("\\").split("\\")
    else:
        raise SettingsError(error)

    if len(parts) < 2 or any(
        not part or part.strip() in ("", ".", "..") or re.search(r'[\x00-\x1f\x7f\\/:*?"<>|]', part)
        for part in parts[1:]
    ):
        raise SettingsError(error)

    server, share, *folders = parts
    # Keep the persisted fields used by older clients, backups and storage consumers.
    cfg = {key: value for key, value in config.items() if key != "smb_path"}
    return {**cfg, "smb_server": server, "smb_share": share, "smb_base_path": "\\".join(folders)}


class PrefixedStorage:
    """Подпапка внутри хранилища: все пути потребителя считаются относительно неё."""

    def __init__(self, base: StorageBackend, prefix: str, profile_id: uuid.UUID | None = None):
        self._base, self._prefix = base, prefix.strip("/")
        self.profile_id = profile_id

    def _p(self, rel: str) -> str:
        return f"{self._prefix}/{rel}" if self._prefix else rel

    def exists(self, rel: str) -> bool:
        return self._base.exists(self._p(rel))

    def write_bytes(self, rel: str, data: bytes) -> str:
        return self._base.write_bytes(self._p(rel), data)

    def read_bytes(self, rel: str) -> bytes:
        return self._base.read_bytes(self._p(rel))

    def rename(self, src: str, dst: str) -> None:
        self._base.rename(self._p(src), self._p(dst))

    def delete(self, rel: str) -> None:
        self._base.delete(self._p(rel))

    def list_dir(self, rel: str) -> list[str]:
        return self._base.list_dir(self._p(rel))

    def delete_dir(self, rel: str) -> None:
        self._base.delete_dir(self._p(rel))

    def test(self) -> str:
        return self._base.test()

    def probe(self) -> None:
        self._base.probe()

    def size_of(self, rel: str) -> int:
        return self._base.size_of(self._p(rel))

    def read_range(self, rel: str, start: int, end: int):
        return self._base.read_range(self._p(rel), start, end)

    def copy_in(self, rel: str, src_path: str) -> str:
        return self._base.copy_in(self._p(rel), src_path)

    def copy_out(self, rel: str, dst_path: str) -> None:
        self._base.copy_out(self._p(rel), dst_path)

    def volume(self) -> tuple[int, int]:
        return self._base.volume()

    def walk(self, rel: str = ""):
        cut = len(self._prefix) + 1 if self._prefix else 0
        for path, size, mtime in self._base.walk(self._p(rel).rstrip("/")):
            yield path[cut:], size, mtime

    def stat_of(self, rel: str) -> tuple[int, float]:
        return self._base.stat_of(self._p(rel))

    def write_stream(self, rel: str, chunks, mtime: float | None = None) -> None:
        self._base.write_stream(self._p(rel), chunks, mtime)

    def location(self, rel: str = "") -> str:
        return self._base.location(self._p(rel))

    def prune_dirs(self, rel: str) -> None:
        self._base.prune_dirs(self._p(rel))


class FileStore:
    def __init__(self, svc: SettingsService, data_dir: str):
        self.volumes = Volumes(data_dir)       # внешние тома: каталог сервера открывает помощник на хосте
        self._svc = svc
        self._data_dir = data_dir
        self.on_smb_failure: Callable[[str, dict], None] | None = None

    def _observe_smb(self, backend: StorageBackend, **context: str) -> None:
        publish = self.on_smb_failure
        if not isinstance(backend, SmbStorage) or publish is None:
            return

        def report(exc: SmbError, rel: str) -> None:
            segment = rel.partition("/")[0]
            folder = next((name for name in FOLDERS if segment.casefold() == name.casefold()), None)
            exc.folder = folder
            name = context.get("profile_name")
            message = f"{exc} Хранилище «{name}»." if name else str(exc)
            publish(message, {**context, **exc.diagnostic()})

        backend.report_failure = report

    # ------------------------------------------------------------------ секрет и сборка
    def _aad(self, pid: uuid.UUID | str) -> bytes:
        return f"storage_profile.{pid}".encode()

    def _encrypt(self, pid: uuid.UUID, secret: str) -> str:
        if not secret:
            return ""
        if self._svc.box is None:
            raise SettingsError("APP_MASTER_KEY не задан — пароль сохранить нельзя")
        return self._svc.box.encrypt(secret, aad=self._aad(pid))

    def _decrypt(self, row: StorageProfile) -> str:
        if not row.secret_enc or self._svc.box is None:
            return ""
        try:
            return self._svc.box.decrypt(row.secret_enc, aad=self._aad(row.id))
        except Exception:  # noqa: BLE001 — повреждённый секрет не должен ронять остальные функции
            return ""

    def _target(self, kind: str, config: dict, secret: str) -> _StorageTarget:
        if kind not in ("local", "smb"):
            raise SettingsError("Тип хранилища: local или smb")
        data = {k: str(v) for k, v in (config or {}).items() if k in _CONFIG_KEYS and v is not None}
        try:
            cfg = _StorageTarget(enabled=True, mode=kind, smb_password=secret, **data)  # type: ignore[arg-type]
        except ValueError as exc:
            raise SettingsError(_first_error(exc)) from None
        if kind == "smb" and not (cfg.smb_server and cfg.smb_share):
            raise SettingsError("Для SMB укажите сервер и общий ресурс")
        return cfg

    def build(self, row: StorageProfile) -> StorageBackend:
        cfg = self._target(row.kind, row.config or {}, self._decrypt(row))
        c = row.config or {}
        backend = build_storage(cfg, self._data_dir, c.get("volume_marker") if row.kind == "local" else None, c.get("volume_mount") if row.kind == "local" else None)
        assert backend is not None
        self._observe_smb(backend, profile=str(row.id), profile_name=row.name)
        return backend

    def _public(self, row: StorageProfile, usage: list[str]) -> dict:
        cfg = {k: v for k, v in (row.config or {}).items() if k in _CONFIG_KEYS or k == "host_path"}
        return {"id": str(row.id), "name": row.name, "kind": row.kind, "config": cfg, "secret_set": bool(row.secret_enc), "used_by": usage,
                "address": self.address(row.kind, cfg), "volume_marked": bool((row.config or {}).get("volume_marker")),
                "external_volume": bool((row.config or {}).get("external_volume")), "volume_mount": (row.config or {}).get("volume_mount"),
                "host_path": (row.config or {}).get("host_path") or None, "volume": self.volumes.info((row.config or {}).get("host_path"))}

    @staticmethod
    def address(kind: str, cfg: dict) -> str:
        if kind == "local":
            return str(cfg.get("host_path") or cfg.get("local_path", ""))
        base = "\\".join(p for p in str(cfg.get("smb_base_path", "")).replace("/", "\\").split("\\") if p)
        return "\\\\" + str(cfg.get("smb_server", "")) + "\\" + str(cfg.get("smb_share", "")) + ("\\" + base if base else "")

    # ------------------------------------------------------------------------ чтение
    async def _usage(self, db: AsyncSession) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        out_audio = ""
        for group, title in FUNCTION_GROUPS.items():
            try:
                cfg = await self._svc.get(db, group)
            except SettingsError:
                continue
            pid = getattr(cfg, "profile_id", "")
            if group == "video":              # видеозаписи «как аудиозаписи» — то же хранилище, что выбрано для аудио (подпапка Video/)
                mode = getattr(cfg, "storage", "local")
                pid = pid if mode == "profile" else (out_audio if mode == "audio" else "")
            if group == "audio_storage":
                out_audio = pid if getattr(cfg, "enabled", False) else ""
            if pid:
                out.setdefault(pid, []).append(title)
        return out

    async def list(self, db: AsyncSession) -> list[dict]:
        usage = await self._usage(db)
        rows = (await db.execute(select(StorageProfile).order_by(StorageProfile.name))).scalars().all()
        return [self._public(r, usage.get(str(r.id), [])) for r in rows]

    async def row(self, db: AsyncSession, profile_id: str) -> StorageProfile:
        try:
            row = await db.get(StorageProfile, uuid.UUID(str(profile_id)))
        except ValueError:
            row = None
        if row is None:
            raise SettingsError("Хранилище не найдено")
        return row

    # ------------------------------------------------------------------------- запись
    async def create(self, db: AsyncSession, name: str, kind: str, config: dict, secret: str) -> dict:
        name = (name or "").strip()
        if not name or len(name) > 120:
            raise SettingsError("Название хранилища: 1–120 символов")
        if (await db.execute(select(StorageProfile).where(StorageProfile.name == name))).scalars().first():
            raise SettingsError("Хранилище с таким названием уже есть")
        config = await self._connect(kind, _storage_config_patch(kind, config))
        self._check(kind, config, secret)
        pid = uuid.uuid4()
        row = StorageProfile(id=pid, name=name, kind=kind, config={k: v for k, v in config.items() if k in _CONFIG_KEYS or k in _EXTRA_KEYS},
                             secret_enc=self._encrypt(pid, secret))
        db.add(row)
        await db.commit()
        return self._public(row, [])

    async def _connect(self, kind: str, config: dict) -> dict:
        """Внешний том по пути на сервере: помощник проверяет каталог и открывает его приложению, профиль хранит оба пути. Путь внутри контейнера (/data/…) работает как раньше."""
        host = str(config.get("host_path") or "").strip().rstrip("/")
        if kind != "local" or not config.get("external_volume") or not host:
            return {k: v for k, v in config.items() if k != "host_path"}
        return {**config, "host_path": host, "local_path": await self.volumes.attach(host)}

    def _check(self, kind: str, config: dict, secret: str) -> None:
        cfg = self._target(kind, config, secret)
        build_storage(cfg, self._data_dir)  # проверяет, что локальный каталог внутри смонтированного тома

    async def update(self, db: AsyncSession, profile_id: str, patch: dict) -> dict:
        row = await self.row(db, profile_id)
        name = patch.get("name")
        if name is not None:
            name = name.strip()
            if not name or len(name) > 120:
                raise SettingsError("Название хранилища: 1–120 символов")
            dup = (await db.execute(select(StorageProfile).where(StorageProfile.name == name, StorageProfile.id != row.id))).scalars().first()
            if dup:
                raise SettingsError("Хранилище с таким названием уже есть")
        cfg = dict(row.config or {})
        for k, v in _storage_config_patch(row.kind, patch.get("config") or {}).items():
            if k in _CONFIG_KEYS or k in _EXTRA_KEYS:
                if k == "local_path" and cfg.get(k) != v:
                    cfg.pop("volume_marker", None)                        # другой каталог — другая метка и другое монтирование (ставятся при «Проверить»)
                    cfg.pop("volume_mount", None)
                if k == "external_volume" and not v:
                    cfg.pop("volume_marker", None)                        # отметку «внешний том» сняли — защита отключается
                    cfg.pop("volume_mount", None)
                cfg[k] = v
        secret = self._decrypt(row)
        if patch.get("secret") is not None:    # None = не менять, "" = очистить
            secret = str(patch["secret"])
        old_host = (row.config or {}).get("host_path")
        cfg = await self._connect(row.kind, cfg)
        if cfg.get("host_path") != old_host:
            cfg.pop("volume_marker", None)                                # другой том — другая метка (ставится при «Проверить»)
            cfg.pop("volume_mount", None)
        self._check(row.kind, cfg, secret)
        if name is not None:
            row.name = name
        row.config = cfg
        if patch.get("secret") is not None:
            row.secret_enc = self._encrypt(row.id, secret)
        row.updated_at = utcnow()
        await db.commit()
        if old_host and old_host != cfg.get("host_path"):
            await self._release(db, old_host)
        return self._public(row, (await self._usage(db)).get(str(row.id), []))

    async def delete(self, db: AsyncSession, profile_id: str) -> None:
        row = await self.row(db, profile_id)
        used = (await self._usage(db)).get(str(row.id), [])
        if used:
            raise SettingsError("Хранилище используется: " + ", ".join(used) + ". Сначала выберите для этих функций другое.")
        from ..models import ChatAttachment  # noqa: PLC0415

        if (await db.execute(select(ChatAttachment.id).where(ChatAttachment.profile_id == row.id).limit(1))).first():
            raise SettingsError("В этом хранилище лежат вложения чата существующих встреч — удалить его нельзя, пока они не удалены.")
        if (await db.execute(select(Recording.id).where(Recording.export_profile_id == row.id).limit(1))).first():
            raise SettingsError("В этом хранилище лежат записи встреч. Перенесите их на другое хранилище, затем удалите это.")
        if (await db.execute(select(Protocol.id).where(Protocol.meta["profile"].as_string() == str(row.id)).limit(1))).first():
            raise SettingsError("В этом хранилище лежат документы встреч (стенограммы, протоколы, переписка). Пока они есть, удалить его нельзя.")
        host = (row.config or {}).get("host_path")
        await db.delete(row)
        await db.commit()
        if host:
            await self._release(db, host)

    async def _release(self, db: AsyncSession, host: str) -> None:
        """Том больше никем не используется — снять подключение. Данные на ресурсе остаются; сбой не мешает: том просто останется подключённым."""
        rows = (await db.execute(select(StorageProfile))).scalars().all()
        if not any((r.config or {}).get("host_path") == host for r in rows):
            await self.volumes.detach(host)

    async def validate_choice(self, db: AsyncSession, patch: dict) -> None:
        """Выбранный функцией профиль должен существовать."""
        pid = patch.get("profile_id")
        if pid:
            await self.row(db, str(pid))

    # ---------------------------------------------------------------------- использование
    async def backend(self, db: AsyncSession, group: str, folder: str, *, legacy_prefix: str = "") -> StorageBackend | None:
        """Хранилище функции или None, если выгрузка выключена. С профилем — подпапка `folder`; без профиля (старые настройки) — как раньше.
        Недоступность/ошибка настройки — `StorageError`."""
        cfg = await self._svc.get(db, group)
        if not getattr(cfg, "enabled", False):
            await release(db)
            return None
        pid = getattr(cfg, "profile_id", "")
        if pid:
            try:
                row = await self.row(db, pid)
                await release(db)                              # дальше работа с хранилищем (сеть/диск): соединение PostgreSQL не удерживается
                base = await asyncio.to_thread(self.build, row)
            except SettingsError as exc:
                raise StorageError(f"Хранилище недоступно: {exc}") from None
            return PrefixedStorage(base, folder, row.id)
        legacy = build_storage(cfg, self._data_dir)  # type: ignore[arg-type]
        if legacy is None:
            return None
        self._observe_smb(legacy, group=group)
        return PrefixedStorage(legacy, legacy_prefix) if legacy_prefix else legacy

    async def profile_backend(self, db: AsyncSession, profile_id: uuid.UUID | str, folder: str) -> StorageBackend:
        """Подпапка конкретного профиля: для файлов, которые уже лежат там, независимо от текущего выбора функции."""
        try:
            row = await self.row(db, str(profile_id))
            await release(db)
            base = await asyncio.to_thread(self.build, row)
        except SettingsError as exc:
            raise StorageError(f"Хранилище недоступно: {exc}") from None
        return PrefixedStorage(base, folder, row.id)

    async def current_profile(self, db: AsyncSession, area: str) -> uuid.UUID | None:
        """Профиль, в который сейчас пишутся записи области audio или video, или документы (documents); None — старые настройки без профиля."""
        if area == "documents":
            d = await self._svc.get(db, "storage")
            pid = getattr(d, "profile_id", "") if getattr(d, "enabled", False) else ""
            return uuid.UUID(pid) if pid else None
        a = await self._svc.get(db, "audio_storage")
        pid = getattr(a, "profile_id", "") if getattr(a, "enabled", False) else ""
        if area == "video":
            v = await self._svc.get(db, "video")
            pid = v.profile_id if v.storage == "profile" else (pid if v.storage == "audio" else "")  # type: ignore[attr-defined]
        return uuid.UUID(pid) if pid else None

    async def video_backend(self, db: AsyncSession) -> StorageBackend | None:
        """Хранилище видеозаписей или None — только локальный диск. «Как аудиозаписи»: то же хранилище, подпапка Video/ (у старых настроек без профиля —
        подкаталог video/ рядом с audio/); «Выбранное хранилище»: профиль, подпапка Video/. Недоступность — `StorageError`."""
        cfg = await self._svc.get(db, "video")
        mode = getattr(cfg, "storage", "local")
        if mode == "local":
            await release(db)
            return None
        if mode == "profile":
            pid = getattr(cfg, "profile_id", "")
            if not pid:
                raise StorageError("Для видеозаписей не выбрано файловое хранилище")
            try:
                row = await self.row(db, pid)
                await release(db)
                base = await asyncio.to_thread(self.build, row)
            except SettingsError as exc:
                raise StorageError(f"Хранилище видеозаписей недоступно: {exc}") from None
            return PrefixedStorage(base, VIDEO, row.id)
        return await self.backend(db, "audio_storage", VIDEO, legacy_prefix="video")

    async def chat_backend(self, db: AsyncSession) -> tuple[StorageBackend, uuid.UUID | None]:
        """Где лежат вложения чата: выбранный профиль (подпапка Chat/files) или локальный диск приложения. Возвращает и id профиля."""
        cfg = await self._svc.get(db, "chat_files")
        pid = getattr(cfg, "profile_id", "")
        if pid:
            try:
                row = await self.row(db, pid)
                await release(db)
                base = await asyncio.to_thread(self.build, row)
            except SettingsError as exc:
                raise StorageError(f"Хранилище вложений недоступно: {exc}") from None
            return PrefixedStorage(base, f"{CHAT}/files"), row.id
        return LocalStorage(str(Path(self._data_dir) / "chat-files")), None

    async def chat_backend_for(self, db: AsyncSession, profile_id: uuid.UUID | None) -> StorageBackend:
        """Хранилище, в котором лежит уже загруженное вложение (профиль мог смениться после загрузки)."""
        if profile_id is None:
            return LocalStorage(str(Path(self._data_dir) / "chat-files"))
        try:
            row = await self.row(db, str(profile_id))
            await release(db)
            base = await asyncio.to_thread(self.build, row)
        except SettingsError as exc:
            raise StorageError(f"Хранилище вложений недоступно: {exc}") from None
        return PrefixedStorage(base, f"{CHAT}/files")

    # ------------------------------------------------------------------------- проверка
    async def test_profile(self, db: AsyncSession, profile_id: str) -> str:
        """Пробная запись и создание подпапок (Audio/, Protocols/ …) — так права и пути проверяются сразу, а не при первой выгрузке."""
        row = await self.row(db, profile_id)
        c = row.config or {}
        if row.kind == "local" and c.get("host_path"):
            # том мог быть не подключён: новый сервер после восстановления настроек, ресурс появился позже. Проверка подключает его заново.
            await self.volumes.attach(c["host_path"])
            from . import mounts  # noqa: PLC0415

            info = await asyncio.to_thread(mounts.describe, str(c.get("local_path", "")))
            if info is not None and info["mountpoint"] != c.get("local_path"):
                raise SettingsError(f"Том {c['host_path']} подключён на сервере, но не виден приложению. Перезапустите приложение (scripts/ctl.sh restart backend) и повторите проверку.")
        backend = await asyncio.to_thread(self.build, row)
        note = ""
        if row.kind == "local" and isinstance(backend, LocalStorage) and c.get("external_volume") and not c.get("volume_marker"):
            # Защита включается только для папок, которые администратор отметил как внешний том (смонтированная сетевая папка, внешний диск): обычная локальная папка на диске
            # сервера работает как раньше. Метку нельзя ставить «вслепую»: если том не смонтирован, метка легла бы в пустой каталог на системном диске и защита потеряла бы смысл.
            from . import mounts  # noqa: PLC0415

            info = await asyncio.to_thread(mounts.describe, str(c.get("local_path", "")))
            if info is not None and info["on_root"]:
                raise SettingsError("Каталог отмечен как внешний том, но лежит на системном диске сервера: том не смонтирован. Подключите сетевую папку или диск и повторите проверку "
                                    "(метка тома на системном диске не ставится, чтобы запись не заполнила его).")
            marker = await asyncio.to_thread(backend.mark_volume)           # метка тома: без неё запись в каталог, потерявший монтирование, не отличить от обычной
            row.config = {**c, "volume_marker": marker}
            if info is not None:
                row.config["volume_mount"] = {"mountpoint": info["mountpoint"], "fstype": info["fstype"], "source": info["source"]}
            await db.commit()
            backend = await asyncio.to_thread(self.build, row)
            note = " На том поставлена метка и запомнено, что он смонтирован: если том отключится, запись в него остановится, а не пойдёт на локальный диск."

        def run() -> str:
            if isinstance(backend, SmbStorage):
                backend.report_failure = None  # ручная проверка регистрируется в API вместе с именем администратора
            with backend.fresh_session() if isinstance(backend, SmbStorage) else nullcontext():
                for folder in FOLDERS:
                    probe = f"{folder}/.peregovorka-write-test-{uuid.uuid4().hex[:8]}"
                    try:
                        backend.write_bytes(probe, b"ok")
                        if isinstance(backend, SmbStorage):
                            renamed = probe + ".renamed"
                            try:
                                backend.rename(probe, renamed)
                            except StorageError:
                                try:
                                    backend.delete(probe)
                                except StorageError:
                                    pass  # важна исходная ошибка операции
                                raise
                            probe = renamed
                        backend.delete(probe)
                    except SmbError as exc:
                        exc.folder = folder
                        raise
            where = ""
            if c.get("host_path") and row.kind == "local":
                total, free = backend.volume()
                where = f" Том {c['host_path']}: свободно {free / 1024**3:.1f} из {total / 1024**3:.1f} ГБ."
            return f"Запись возможна, подпапки созданы: {', '.join(FOLDERS)}." + where + note

        return await asyncio.to_thread(run)
