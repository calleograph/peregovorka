"""Хранилище протоколов: локальный каталог или сетевой ресурс SMB.

Для SMB используется pure-python клиент (smbprotocol): внутри контейнера ничего не монтируется
(CIFS требовал бы привилегий). Сервисная учётка с правом записи на ресурс задаётся в админке;
пароль хранится зашифрованным. Структура:

    <корень>/<комната>/<ГГГГ-ММ-ДД, день недели>/<ЧЧ-ММ начало>/protocol.txt
"""
from __future__ import annotations

import asyncio
import contextvars
import errno
import functools
import logging
import os
import re
import socket
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator, Protocol

from .settings import _StorageTarget as StorageSettings

log = logging.getLogger("app.storage")

CHUNK = 1 << 20          # размер куска при потоковом чтении/записи файлов
WEEKDAYS_RU = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# Свой пул, как у каталога (auth/directory.py): операция с замолчавшим SMB держит поток минуты и не должна занимать общий пул asyncio.to_thread.
STORAGE_WORKERS = 16
_storage_pool = ThreadPoolExecutor(max_workers=STORAGE_WORKERS, thread_name_prefix="storage")


async def storage_call(fn, /, *args, **kwargs):
    """Как asyncio.to_thread, но в пуле хранилищ."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_storage_pool, functools.partial(ctx.run, fn, *args, **kwargs))


class StorageError(Exception):
    pass


async def storage_down(storage: StorageBackend) -> bool:
    """После сбоя одного файла: виноват сам файл или не отвечает всё хранилище (тогда остальные файлы ждал бы тот же тайм-аут, и проход прекращают)."""
    try:
        await storage_call(storage.probe)
    except (StorageError, OSError):
        return True
    return False


class StreamStopped(Exception):
    """Источник кусков для write_stream прерван намеренно: файл не дописан, это не ошибка хранилища."""


class StorageNotFound(StorageError):
    """Файла нет в хранилище (а само хранилище отвечает) — в отличие от «хранилище недоступно»."""


_ACCESS = "Сервер отказал в доступе. Проверьте разрешения SMB и права этой учётной записи в целевой папке."
_TIMEOUT = "Сервер не ответил вовремя. Проверьте доступность сервера из Переговорки и порт SMB."
_CONNECTION = "Связь с сервером прервалась. Проверьте сеть и доступность порта SMB."
_AUTH = "Сервер не принял учётную запись. Проверьте домен, имя и пароль."
_SMB_STATUS = {
    0xC0000022: ("NT_STATUS_ACCESS_DENIED", _ACCESS),
    0xC0000034: ("NT_STATUS_OBJECT_NAME_NOT_FOUND", "Сервер не нашёл папку или файл. Проверьте путь."),
    0xC000003A: ("NT_STATUS_OBJECT_PATH_NOT_FOUND", "Сервер не нашёл вложенную папку. Проверьте путь и права в родительской папке."),
    0xC0000043: ("NT_STATUS_SHARING_VIOLATION", "Файл занят другой программой. Закройте его и повторите операцию."),
    0xC0000044: ("NT_STATUS_QUOTA_EXCEEDED", "Превышена квота. Проверьте лимит папки и учётной записи."),
    0xC000006D: ("NT_STATUS_LOGON_FAILURE", _AUTH),
    0xC0000071: ("NT_STATUS_PASSWORD_EXPIRED", "Срок действия пароля истёк. Обновите пароль хранилища."),
    0xC0000072: ("NT_STATUS_ACCOUNT_DISABLED", "Учётная запись отключена. Проверьте её состояние в домене или на сервере."),
    0xC000007F: ("NT_STATUS_DISK_FULL", "На файловом сервере нет места. Проверьте свободное место и квоту."),
    0xC00000A2: ("NT_STATUS_MEDIA_WRITE_PROTECTED", "Хранилище доступно только для чтения. Проверьте режим общего ресурса."),
    0xC00000B5: ("NT_STATUS_IO_TIMEOUT", _TIMEOUT),
    0xC00000C9: ("NT_STATUS_NETWORK_NAME_DELETED", _CONNECTION),
    0xC00000CC: ("NT_STATUS_BAD_NETWORK_NAME", "Сервер не нашёл общий ресурс. Проверьте его имя."),
    0xC000020C: ("NT_STATUS_CONNECTION_DISCONNECTED", _CONNECTION),
    0xC0000234: ("NT_STATUS_ACCOUNT_LOCKED_OUT", "Учётная запись заблокирована. Проверьте её состояние в домене или на сервере."),
}
_SMB_STAGES = {
    "connect": "подключиться к серверу или войти",
    "mkdir": "открыть или создать папку",
    "write": "записать файл",
    "replace": "переименовать или заменить файл",
    "read": "прочитать файл",
    "delete": "удалить файл",
    "list": "прочитать каталог",
    "delete_dir": "удалить каталог",
    "space": "узнать свободное место",
    "open_share": "открыть общий ресурс",
}


class SmbError(StorageError):
    """Диагноз SMB без строки исключения, имён файлов и данных соединения."""

    def __init__(self, stage: str, code: str, detail: str):
        self.stage, self.code, self.detail = stage, code, detail
        self.folder: str | None = None
        super().__init__()

    def __str__(self) -> str:
        prefix = f"{self.folder}/ — " if self.folder else ""
        return f"{prefix}SMB: не удалось {_SMB_STAGES[self.stage]}. {self.detail}"

    def diagnostic(self) -> dict:
        data = {"stage": self.stage, "code": self.code}
        if self.folder:
            data["folder"] = self.folder
        return data


def _smb_error(stage: str, exc: Exception) -> SmbError:
    from smbprotocol.exceptions import SMBAuthenticationError, SMBConnectionClosed  # noqa: PLC0415

    # Текст исключения библиотеки может содержать полный UNC-путь и данные соединения.
    code = getattr(exc, "ntstatus", getattr(exc, "status", None))
    if isinstance(code, int):
        code &= 0xFFFFFFFF
        label = f"0x{code:08X}"
        known = _SMB_STATUS.get(code)
        detail = f"{known[0]} ({label}). {known[1]}" if known else f"Файловый сервер вернул код {label}. Уточните причину в его журнале."
        return SmbError(stage, label, detail)
    if isinstance(exc, SMBAuthenticationError):
        return SmbError(stage, "authentication_failed", _AUTH)
    # smbprotocol оборачивает сетевой OSError в ValueError с указанием исходной причины.
    cause = exc.__cause__ if isinstance(exc.__cause__, OSError) else exc
    code = getattr(cause, "errno", None)
    if isinstance(cause, socket.gaierror):
        return SmbError(stage, "dns_failed", "Имя сервера не разрешается. Проверьте имя и DNS из сети Переговорки.")
    if isinstance(cause, TimeoutError) or code == errno.ETIMEDOUT:
        return SmbError(stage, "timeout", _TIMEOUT)
    if isinstance(cause, (ConnectionError, SMBConnectionClosed)) or code in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return SmbError(stage, "connection_failed", _CONNECTION)
    if isinstance(cause, PermissionError) or code in (errno.EACCES, errno.EPERM):
        return SmbError(stage, "access_denied", _ACCESS)
    if code == errno.ENOSPC:
        return SmbError(stage, "no_space", _SMB_STATUS[0xC000007F][1])
    return SmbError(stage, type(exc).__name__, "Причина не определена. Сопоставьте время сбоя с журналом файлового сервера.")


def safe_component(name: str, fallback: str = "room") -> str:
    """Имя каталога/файла без запрещённых символов и без «..». Пользовательский ввод в путь не попадает «как есть»."""
    cleaned = _BAD.sub("_", name).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].strip(" .")
    return cleaned or fallback


def meeting_relpath(room_name: str, start_local: datetime, meeting_id: object = None) -> str:
    """Каталог встречи. Имена комнат не уникальны: две «Планёрки» в одну минуту без идентификатора писали бы в один каталог и заменяли записи друг друга."""
    tail = f"{start_local:%H-%M}"
    return "/".join([
        safe_component(room_name),
        f"{start_local:%Y-%m-%d}, {WEEKDAYS_RU[start_local.weekday()]}",
        f"{tail} ({str(meeting_id).replace('-', '')[:8]})" if meeting_id else tail,
    ])


class StorageBackend(Protocol):
    def exists(self, rel: str) -> bool: ...
    def write_bytes(self, rel: str, data: bytes) -> str: ...
    def read_bytes(self, rel: str) -> bytes: ...
    def delete(self, rel: str) -> None: ...
    def rename(self, src: str, dst: str) -> None: ...
    def list_dir(self, rel: str) -> list[str]: ...
    def delete_dir(self, rel: str) -> None: ...
    def test(self) -> str: ...
    def probe(self) -> None: ...   # лёгкая проверка доступности хранилища (без записи); StorageError — недоступно
    # Потоковые операции для больших файлов (записи встреч): файл целиком в память не читается и не собирается
    def size_of(self, rel: str) -> int: ...
    def read_range(self, rel: str, start: int, end: int) -> Iterator[bytes]: ...      # байты start…end включительно, кусками
    def copy_in(self, rel: str, src_path: str) -> str: ...                              # локальный файл → хранилище (через временное имя, затем переименование)
    def copy_out(self, rel: str, dst_path: str) -> None: ...                            # хранилище → локальный файл
    def volume(self) -> tuple[int, int]: ...                                            # (всего, свободно) байт тома хранилища
    def walk(self, rel: str = "") -> Iterator[tuple[str, int, float]]: ...              # все файлы внутри rel: (путь, размер, время изменения)
    def stat_of(self, rel: str) -> tuple[int, float]: ...                               # (размер, время изменения)
    def write_stream(self, rel: str, chunks, mtime: float | None = None) -> None: ...   # поток кусков → файл (через временное имя); локальный диск не нужен
    def location(self, rel: str = "") -> str: ...                                       # адрес для показа: тот же, что возвращают write_bytes и copy_in
    def prune_dirs(self, rel: str) -> None: ...                                         # убрать пустые каталоги внутри rel


def _check_rel(rel: str) -> PurePosixPath:
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise StorageError("Недопустимый путь")
    # На Linux обратная косая — обычный символ имени, а на SMB-сервере (Windows) — разделитель: компонент «..\..\x» вышел бы из каталога хранилища.
    # Двоеточие — альтернативные потоки NTFS. Все наши компоненты проходят safe_component (он эти символы заменяет), так что нормальные пути не затрагиваются.
    if any(("\\" in part or ":" in part or "\x00" in part) for part in p.parts):
        raise StorageError("Недопустимый путь")
    return p


MARKER = ".peregovorka-volume"


class LocalStorage:
    """Локальный каталог. Если задана метка тома (`marker`), запись и проверка доступности разрешены, только когда в каталоге лежит файл-метка с тем же значением:
    так отключившаяся сетевая папка (пустая точка монтирования на системном диске) не принимается за хранилище и не заполняется файлами."""

    def __init__(self, root: str, marker: str | None = None, mount: dict | None = None):
        self._root = Path(root)
        self._marker = marker
        self._mount = mount                       # какая файловая система должна быть смонтирована по этому пути (запоминается при первой проверке; см. mounts.py)

    def _require_marker(self) -> None:
        if not self._marker:
            return
        from . import mounts  # noqa: PLC0415

        if not mounts.alive(str(self._root)):
            raise StorageError(f"Том хранилища {self._root} не отвечает: сетевой ресурс недоступен. Операция остановлена, данные на месте; после восстановления связи всё продолжится.")
        if self._mount:
            if not mounts.same_mount(self._mount, mounts.describe(str(self._root))):
                raise StorageError(f"Том хранилища {self._root} не смонтирован: по этому пути сейчас другая файловая система (ожидалась {self._mount.get('fstype')} "
                                   f"в {self._mount.get('mountpoint')}). Запись остановлена, чтобы не заполнять локальный диск.")
        try:
            ok = (self._root / MARKER).read_text(encoding="utf-8").strip() == self._marker
        except OSError:
            ok = False
        if not ok:
            raise StorageError(f"Том хранилища {self._root} не подключён: в каталоге нет метки тома (сетевая папка не смонтирована?). "
                               "Запись остановлена, чтобы не заполнять локальный диск; после подключения тома нажмите «Проверить» у хранилища.")

    def mark_volume(self) -> str:
        """Поставить метку тома (при первой проверке хранилища) и вернуть её значение; уже стоящая метка не меняется."""
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            p = self._root / MARKER
            if p.is_file() and p.read_text(encoding="utf-8").strip():
                return p.read_text(encoding="utf-8").strip()
            value = uuid.uuid4().hex
            p.write_text(value, encoding="utf-8")
            return value
        except OSError as exc:
            raise StorageError(f"Не удалось поставить метку тома в {self._root}: {exc.strerror or exc}") from None

    def _full(self, rel: str) -> Path:
        full = (self._root / _check_rel(rel)).resolve()
        if self._root.resolve() not in full.parents:
            raise StorageError("Путь выходит за пределы хранилища")
        return full

    def exists(self, rel: str) -> bool:
        self._require_marker()                 # на отключённом томе «нет файла» неотличимо от «том не подключён»: лучше честная ошибка
        return self._full(rel).exists()

    def write_bytes(self, rel: str, data: bytes) -> str:
        self.write_stream(rel, (data,))
        return str(self._full(rel))

    def read_bytes(self, rel: str) -> bytes:
        self._require_marker()
        try:
            return self._full(rel).read_bytes()
        except FileNotFoundError:
            raise StorageNotFound("Файл не найден в хранилище") from None
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл: {exc.strerror or exc}") from None

    def probe(self) -> None:
        if not self._root.is_dir():
            raise StorageError(f"Каталог хранилища {self._root} не найден (том не подключён?)")
        self._require_marker()

    def size_of(self, rel: str) -> int:
        try:
            return self._full(rel).stat().st_size
        except FileNotFoundError:
            raise StorageNotFound("Файл не найден в хранилище") from None
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл: {exc.strerror or exc}") from None

    def read_range(self, rel: str, start: int, end: int) -> Iterator[bytes]:
        full = self._full(rel)
        try:
            with open(full, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(CHUNK, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk
        except FileNotFoundError:
            raise StorageNotFound("Файл не найден в хранилище") from None
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл: {exc.strerror or exc}") from None

    def copy_in(self, rel: str, src_path: str) -> str:
        import shutil  # noqa: PLC0415

        full = self._full(rel)
        self._require_marker()
        tmp = full.with_name(full.name + f".{uuid.uuid4().hex[:8]}.tmp")
        try:
            full.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_path, tmp)
            os.replace(tmp, full)
        except OSError as exc:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise StorageError(f"Не удалось записать в {self._root}: {exc.strerror or exc}") from None
        return str(full)

    def copy_out(self, rel: str, dst_path: str) -> None:
        import shutil  # noqa: PLC0415

        try:
            shutil.copyfile(self._full(rel), dst_path)
        except FileNotFoundError:
            raise StorageNotFound("Файл не найден в хранилище") from None
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл: {exc.strerror or exc}") from None

    def volume(self) -> tuple[int, int]:
        import shutil  # noqa: PLC0415

        try:
            u = shutil.disk_usage(self._root)
        except OSError as exc:
            raise StorageError(f"Не удалось узнать свободное место: {exc.strerror or exc}") from None
        return u.total, u.free

    def location(self, rel: str = "") -> str:
        return str(self._root / rel) if rel else str(self._root)

    def walk(self, rel: str = "") -> Iterator[tuple[str, int, float]]:
        self._require_marker()
        top = self._full(rel) if rel else self._root.resolve()
        base = self._root.resolve()
        for folder, dirs, names in os.walk(top):
            dirs.sort()
            for name in sorted(names):
                full = Path(folder) / name
                try:
                    st = full.lstat()
                except OSError:
                    continue                           # файл исчез во время обхода
                if full.is_symlink() or not full.is_file():
                    continue
                yield str(full.relative_to(base)).replace("\\", "/"), st.st_size, st.st_mtime

    def stat_of(self, rel: str) -> tuple[int, float]:
        try:
            st = self._full(rel).stat()
        except FileNotFoundError:
            raise StorageNotFound("Файл не найден в хранилище") from None
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать {self._root}: {exc.strerror or exc}") from None
        return st.st_size, st.st_mtime

    def write_stream(self, rel: str, chunks, mtime: float | None = None) -> None:
        self._require_marker()
        full = self._full(rel)
        tmp = full.with_name(full.name + f".{uuid.uuid4().hex[:8]}.tmp")
        try:
            full.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as fh:
                for chunk in chunks:
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            if mtime is not None:
                os.utime(tmp, (mtime, mtime))
            os.replace(tmp, full)
        except OSError as exc:
            raise StorageError(f"Не удалось записать в {self._root}: {exc.strerror or exc}") from None
        finally:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)

    def prune_dirs(self, rel: str) -> None:
        self._require_marker()
        top = self._full(rel)
        for folder, _dirs, _names in os.walk(top, topdown=False):
            try:
                os.rmdir(folder)
            except OSError:
                pass                                   # не пустой или уже убран

    def rename(self, src: str, dst: str) -> None:
        try:
            os.replace(self._full(src), self._full(dst))
        except OSError as exc:
            raise StorageError(f"Не удалось переименовать файл: {exc.strerror or exc}") from None

    def delete(self, rel: str) -> None:
        self._require_marker()                 # иначе удаление на отключённом томе считалось бы удачным, а файл оставался на томе навсегда
        try:
            self._full(rel).unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError(f"Не удалось удалить файл: {exc.strerror or exc}") from None

    def list_dir(self, rel: str) -> list[str]:
        full = self._root.resolve() if rel in ("", ".") else self._full(rel)          # "" — корень хранилища (нужно сканированию при восстановлении материалов)
        try:
            return sorted(p.name for p in full.iterdir()) if full.is_dir() else []
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать каталог: {exc.strerror or exc}") from None

    def delete_dir(self, rel: str) -> None:
        import shutil  # noqa: PLC0415

        try:
            shutil.rmtree(self._full(rel), ignore_errors=False)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageError(f"Не удалось удалить каталог: {exc.strerror or exc}") from None

    def test(self) -> str:
        probe = f".peregovorka-write-test-{uuid.uuid4().hex[:8]}"
        self.write_bytes(probe, b"ok")
        self._full(probe).unlink(missing_ok=True)
        return f"Запись в {self._root} возможна"


class _Kw:
    """Подставляет одни и те же параметры соединения (например, порт) во все вызовы smbclient."""

    def __init__(self, mod, kw: dict):
        self._m, self._kw = mod, kw

    def __getattr__(self, name):
        attr = getattr(self._m, name)
        if name == "path":
            return _Kw(attr, self._kw)
        return functools.partial(attr, **self._kw) if callable(attr) and self._kw else attr


_anonymous_connections: dict = {}


class SmbStorage:
    """Запись на SMB-ресурс от имени сервисной учётки (NTLM/Kerberos — как согласует сервер). Адрес сервера — имя или «имя:порт» (нестандартный порт)."""

    def __init__(self, server: str, share: str, base_path: str, username: str, password: str, domain: str = ""):
        host, _, port = server.rpartition(":") if server.count(":") == 1 and server.rsplit(":", 1)[1].isdigit() else (server, "", "")
        self._server, self._share = host or server, share
        self._kw = {"port": int(port)} if port else {}
        self._base = [p for p in re.split(r"[\\/]", base_path) if p]
        self._user = f"{domain}\\{username}" if domain and username else username
        self._password = password
        self._connections = None if self._user else _anonymous_connections
        self.report_failure: Callable[[SmbError, str], None] | None = None

    def _unc(self, rel: str | None = None) -> str:
        parts = list(self._base) + (list(_check_rel(rel).parts) if rel else [])
        return "\\\\" + self._server + "\\" + self._share + ("\\" + "\\".join(parts) if parts else "")

    def _session(self):
        import smbclient  # noqa: PLC0415

        # Без имени в самом файловом вызове smbclient выбирает первый сеанс в общем пуле.
        kw = {**self._kw, "username": self._user or None, "password": self._password or None,
              "connection_timeout": 10, "connection_cache": self._connections}
        try:
            smbclient.register_session(self._server, **kw)
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("connect", exc) from None
        return _Kw(smbclient, kw)

    @contextmanager
    def fresh_session(self):
        """Разовая проверка новых учётных данных, даже если на сервере ещё открыт старый сеанс."""
        connections: dict = {}
        old, self._connections = self._connections, connections
        try:
            yield
        finally:
            self._connections = old
            for connection in connections.values():
                try:
                    connection.disconnect(close=False)  # при сбое связи не ждём ответ на завершение сеанса
                except Exception:  # noqa: BLE001 — ошибка закрытия не меняет результат пробы
                    log.warning("Не удалось закрыть проверочное соединение SMB")

    def _write_session(self, rel: str):
        try:
            return self._session()
        except SmbError as exc:
            if self.report_failure is not None:
                self.report_failure(exc, rel)
            raise

    def _write_error(self, stage: str, exc: Exception, rel: str) -> SmbError:
        failure = _smb_error(stage, exc)
        if self.report_failure is not None:
            self.report_failure(failure, rel)
        return failure

    @staticmethod
    def _replace(smb, src: str, dst: str) -> None:
        """Сервер может запретить замену существующего файла, но разрешать переименование. Сохраняем прежний файл до успеха."""
        try:
            smb.replace(src, dst)
        except OSError as exc:
            if getattr(exc, "ntstatus", None) != 0xC0000022 and not isinstance(exc, PermissionError) and exc.errno != errno.EACCES:
                raise
            if not smb.path.exists(dst) or not smb.path.exists(src):
                raise
            backup = dst + f".{uuid.uuid4().hex[:8]}.bak"
            smb.rename(dst, backup)
            try:
                smb.rename(src, dst)
            except Exception:
                smb.rename(backup, dst)
                raise
            smb.remove(backup)

    @staticmethod
    def _mkdirs(smb, path: str) -> None:
        """Создать каталог со всеми родителями. Сначала обычным способом; если сервер на «нет родителя» отвечает нестандартным кодом (так делают не все серверы),
        создаём по одному уровню от корня ресурса."""
        try:
            smb.makedirs(path, exist_ok=True)
            return
        except Exception:  # noqa: BLE001
            pass
        parts = path.split("\\")                                   # ['', '', server, share, a, b …]
        for i in range(5, len(parts) + 1):
            cur = "\\".join(parts[:i])
            if not smb.path.isdir(cur):
                smb.mkdir(cur)

    def exists(self, rel: str) -> bool:
        smb = self._session()
        try:
            return smb.path.exists(self._unc(rel))
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("read", exc) from None

    def write_bytes(self, rel: str, data: bytes) -> str:
        self.write_stream(rel, (data,))
        return self._unc(rel)

    def read_bytes(self, rel: str) -> bytes:
        smb = self._session()
        try:
            with smb.open_file(self._unc(rel), mode="rb") as fh:
                return fh.read()
        except Exception as exc:  # noqa: BLE001
            raise self._read_error(exc) from None

    def size_of(self, rel: str) -> int:
        smb = self._session()
        try:
            return int(smb.stat(self._unc(rel)).st_size)
        except Exception as exc:  # noqa: BLE001
            raise self._read_error(exc) from None

    @staticmethod
    def _read_error(exc: Exception) -> StorageError:
        text = f"{type(exc).__name__} {exc}".lower()
        if isinstance(exc, FileNotFoundError) or getattr(exc, "errno", None) == 2 or "object_name_not_found" in text or "object_path_not_found" in text or "no such file" in text:
            return StorageNotFound("Файл не найден в хранилище")
        return _smb_error("read", exc)

    def read_range(self, rel: str, start: int, end: int) -> Iterator[bytes]:
        smb = self._session()
        try:
            with smb.open_file(self._unc(rel), mode="rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(CHUNK, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk
        except Exception as exc:  # noqa: BLE001
            raise self._read_error(exc) from None

    def copy_in(self, rel: str, src_path: str) -> str:
        smb = self._write_session(rel)
        path = self._unc(rel)
        tmp = path + f".{uuid.uuid4().hex[:8]}.tmp"
        stage = "mkdir"
        try:
            self._mkdirs(smb, path.rsplit("\\", 1)[0])
            stage = "source"
            with open(src_path, "rb") as src:
                stage = "write"
                with smb.open_file(tmp, mode="wb") as dst:
                    while True:
                        stage = "source"
                        chunk = src.read(CHUNK)
                        stage = "write"
                        if not chunk:
                            break
                        dst.write(chunk)
            stage = "replace"
            self._replace(smb, tmp, path)                 # подмена после полной записи временного файла
        except Exception as exc:  # noqa: BLE001
            self._remove_tmp(smb, tmp)
            if stage == "source":
                raise StorageError("Не удалось прочитать локальный файл для записи в SMB.") from None
            raise self._write_error(stage, exc, rel) from None
        return path

    @staticmethod
    def _remove_tmp(smb, tmp: str) -> None:
        try:
            if smb.path.exists(tmp):
                smb.remove(tmp)
        except Exception:  # noqa: BLE001 — сохраняем исходную ошибку записи
            pass

    def copy_out(self, rel: str, dst_path: str) -> None:
        smb = self._session()
        try:
            with smb.open_file(self._unc(rel), mode="rb") as src, open(dst_path, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
        except Exception as exc:  # noqa: BLE001
            raise self._read_error(exc) from None

    def volume(self) -> tuple[int, int]:
        smb = self._session()
        try:
            v = smb.stat_volume("\\\\" + self._server + "\\" + self._share)
            return int(v.total_size), int(v.actual_available_size)
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("space", exc) from None

    def probe(self) -> None:
        smb = self._session()
        try:
            if not smb.path.isdir("\\\\" + self._server + "\\" + self._share):
                raise SmbError("open_share", "share_not_found", "Общий ресурс не найден. Проверьте адрес хранилища.")
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("open_share", exc) from None

    def location(self, rel: str = "") -> str:
        return self._unc(rel or None)

    def walk(self, rel: str = "") -> Iterator[tuple[str, int, float]]:
        smb = self._session()

        def scan(path: str, prefix: str):
            for e in sorted(smb.scandir(path), key=lambda x: x.name):
                child = f"{prefix}/{e.name}" if prefix else e.name
                if e.is_dir():
                    yield from scan(path + "\\" + e.name, child)
                elif e.is_file():
                    st = e.stat()
                    yield child, int(st.st_size), float(st.st_mtime)

        try:
            root = self._unc(rel or None)
            if smb.path.isdir(root):
                yield from scan(root, rel)
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("list", exc) from None

    def stat_of(self, rel: str) -> tuple[int, float]:
        smb = self._session()
        try:
            st = smb.stat(self._unc(rel))
            return int(st.st_size), float(st.st_mtime)
        except Exception as exc:  # noqa: BLE001
            raise self._read_error(exc) from None

    def write_stream(self, rel: str, chunks, mtime: float | None = None) -> None:
        smb = self._write_session(rel)
        path = self._unc(rel)
        tmp = path + f".{uuid.uuid4().hex[:8]}.tmp"
        stage = "mkdir"
        try:
            self._mkdirs(smb, path.rsplit("\\", 1)[0])
            stage = "write"
            with smb.open_file(tmp, mode="wb") as dst:
                stage = "source"
                for chunk in chunks:
                    stage = "write"
                    dst.write(chunk)
                    stage = "source"
                stage = "write"
            if mtime is not None:
                try:
                    smb.utime(tmp, times=(mtime, mtime))
                except Exception:  # noqa: BLE001 — время файла важно, но не настолько, чтобы отказать в переносе
                    log.warning("Сервер SMB не принял время изменения файла", extra={"file": rel})
            stage = "replace"
            self._replace(smb, tmp, path)
        except Exception as exc:  # noqa: BLE001
            self._remove_tmp(smb, tmp)
            if isinstance(exc, (StorageError, StreamStopped)):
                raise
            if stage == "source":
                raise StorageError("Не удалось получить исходные данные для записи в SMB.") from None
            raise self._write_error(stage, exc, rel) from None

    def prune_dirs(self, rel: str) -> None:
        smb = self._session()

        def prune(path: str) -> None:
            for name in smb.listdir(path):
                child = path + "\\" + name
                if smb.path.isdir(child):
                    prune(child)
            if not smb.listdir(path):
                smb.rmdir(path)

        try:
            if smb.path.isdir(self._unc(rel)):
                prune(self._unc(rel))
        except Exception:  # noqa: BLE001 — лишний пустой каталог не повод для ошибки
            log.warning("Пустые каталоги не убраны", extra={"dir": rel})

    def rename(self, src: str, dst: str) -> None:
        smb = self._write_session(dst)
        try:
            self._replace(smb, self._unc(src), self._unc(dst))
        except Exception as exc:  # noqa: BLE001
            raise self._write_error("replace", exc, dst) from None

    def delete(self, rel: str) -> None:
        smb = self._write_session(rel)
        try:
            if smb.path.exists(self._unc(rel)):
                smb.remove(self._unc(rel))
        except Exception as exc:  # noqa: BLE001
            raise self._write_error("delete", exc, rel) from None

    def list_dir(self, rel: str) -> list[str]:
        smb = self._session()
        try:
            path = self._unc(None if rel in ("", ".") else rel)
            return sorted(smb.listdir(path)) if smb.path.isdir(path) else []
        except Exception as exc:  # noqa: BLE001
            raise _smb_error("list", exc) from None

    def delete_dir(self, rel: str) -> None:
        smb = self._write_session(rel)

        def rm(path: str) -> None:
            for name in smb.listdir(path):
                child = path + "\\" + name
                rm(child) if smb.path.isdir(child) else smb.remove(child)
            smb.rmdir(path)

        try:
            path = self._unc(rel)
            if smb.path.isdir(path):
                rm(path)
        except Exception as exc:  # noqa: BLE001
            raise self._write_error("delete_dir", exc, rel) from None

    def test(self) -> str:
        probe = f".peregovorka-write-test-{uuid.uuid4().hex[:8]}"
        with self.fresh_session():
            self.write_bytes(probe, b"ok")
            self.delete(probe)
        return f"Запись на {self._unc()} возможна"


def build_storage(cfg: StorageSettings, allowed_root: str | None = None, marker: str | None = None, mount: dict | None = None) -> StorageBackend | None:
    """allowed_root — локальный каталог должен лежать внутри него (смонтированные тома контейнера, DATA_DIR)."""
    if not cfg.enabled:
        return None
    if cfg.mode == "local":
        if allowed_root is not None:
            root, want = Path(allowed_root).resolve(), Path(cfg.local_path).resolve()
            if want != root and root not in want.parents:
                raise StorageError(f"Каталог должен находиться внутри {allowed_root} (смонтированный том)")
        return LocalStorage(cfg.local_path, marker, mount)
    return SmbStorage(cfg.smb_server, cfg.smb_share, cfg.smb_base_path, cfg.smb_username, cfg.smb_password, cfg.smb_domain)


async def unique_meeting_dir(storage: StorageBackend, base_rel: str) -> str:
    """Если в ту же минуту уже была встреча в этой комнате — добавляем « (2)», « (3)»…"""
    for n in range(1, 50):
        rel = base_rel if n == 1 else f"{base_rel} ({n})"
        if not await storage_call(storage.exists, rel + "/protocol.txt"):
            return rel
    return f"{base_rel} ({uuid.uuid4().hex[:6]})"
