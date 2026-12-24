"""Вложения чата: проверка, имена, хранение, удаление.

Правила:
  * в базе — только метаданные (`meeting_chat_attachments`); сам файл — в общем файловом хранилище (services/filestore.py);
  * путь в хранилище формирует сервер (`<встреча>/<id вложения>.<расширение>`); имя файла от клиента — только отображаемое, очищенное;
  * тип определяется по СОДЕРЖИМОМУ (сигнатуры), а не по заголовку Content-Type от клиента; картинки показываются прямо в чате только если
    содержимое действительно png/jpeg/gif/webp; всё остальное отдаётся скачиванием (`Content-Disposition: attachment`, nosniff, sandbox);
  * размер, число файлов и допустимые расширения — в настройках («Вложения чата»); исполняемые и «активные» типы запрещены всегда.
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatAttachment, ChatFile, Meeting, utcnow
from .filestore import FileStore
from .settings import ChatFilesSettings
from .reconcile import mark_missing
from .storage import StorageError, StorageNotFound, storage_call, storage_down

log = logging.getLogger("app.chat_files")

PENDING_TTL = timedelta(hours=2)           # загруженное, но не отправленное вложение живёт столько
INLINE_IMAGES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
_MIME = {
    "pdf": "application/pdf", "txt": "text/plain", "md": "text/markdown", "csv": "text/csv", "zip": "application/zip",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text", "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odp": "application/vnd.oasis.opendocument.presentation", "drawio": "application/vnd.jgraph.mxfile",
}
_ZIP_BASED = {"docx", "xlsx", "pptx", "odt", "ods", "odp", "zip"}
_NAME_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]')


REJECT_TEXT = ("Файл превышает допустимый размер 3 МБ или имеет неподдерживаемый формат. Для передачи таких файлов воспользуйтесь электронной почтой "
               "или корпоративным файлообменником")


class AttachmentError(Exception):
    """Ошибка проверки вложения — текст безопасен для показа пользователю."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def clean_filename(raw: str | None) -> str:
    """Только имя файла (без пути), без управляющих символов и «разворота» текста, не длиннее 120 символов, расширение сохраняется."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"\s+", " ", _NAME_BAD.sub("_", name)).strip(" .")
    if not name:
        return "file"
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 119 - len(ext)] + "." + ext) if dot and len(ext) <= 10 else name[:120]
    return name


def extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _sniff_image(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def inspect(name: str, data: bytes, cfg: ChatFilesSettings) -> tuple[str, str, str]:
    """(расширение, mime, kind): проверка размера, расширения и соответствия содержимого. Иначе AttachmentError."""
    if not data:
        raise AttachmentError("Файл пустой")
    if len(data) > cfg.max_size_mb * 1024 * 1024:
        raise AttachmentError(REJECT_TEXT, 413)
    ext = extension(name)
    if not ext or ext not in cfg.extensions():
        raise AttachmentError(REJECT_TEXT)
    real = _sniff_image(data)
    if ext in INLINE_IMAGES:
        if real is None:
            raise AttachmentError("Содержимое файла не соответствует картинке")
        return real, INLINE_IMAGES[real], "image"        # расширение по факту содержимого
    if real is not None:
        raise AttachmentError("Содержимое файла — картинка, а расширение другое")
    if ext == "pdf" and not data.startswith(b"%PDF"):
        raise AttachmentError("Содержимое файла не соответствует PDF")
    if ext in _ZIP_BASED and not data.startswith(b"PK"):
        raise AttachmentError("Содержимое файла не соответствует заявленному типу")
    if data.startswith((b"MZ", b"\x7fELF")):
        raise AttachmentError("Исполняемые файлы загружать нельзя")
    return ext, _MIME.get(ext, "application/octet-stream"), "file"


def verify_upload(data: bytes, declared_sha256: str | None, declared_length: str | None) -> str:
    """Подтверждение, что файл дошёл до сервера целиком и без искажений: сравнивается длина (`Content-Length`) и SHA-256, который посчитал отправитель
    (`X-Content-SHA256`). Возвращает SHA-256 принятых байт — клиент сверяет его со своим и только после этого считает вложение отправленным.
    Прокси, антивирусы и сетевые фильтры иногда обрезают или подменяют тело запроса, а картинка при этом по первым байтам выглядит исправной."""
    if declared_length and declared_length.isdigit() and int(declared_length) != len(data):
        raise AttachmentError(f"Файл дошёл не целиком: получено {len(data)} байт из {declared_length}. Повторите отправку.", 422)
    digest = hashlib.sha256(data).hexdigest()
    if declared_sha256 and declared_sha256.strip().lower() != digest:
        raise AttachmentError("Файл дошёл до сервера изменённым: контрольная сумма не совпала. Повторите отправку; если повторяется — сообщите администратору.", 422)
    return digest


def storage_key(meeting_id: uuid.UUID, attachment_id: uuid.UUID, ext: str) -> str:
    return f"{meeting_id}/{attachment_id}.{ext}"


class ChatFilesService:
    def __init__(self, files: FileStore, svc, journal=None):
        self._files = files
        self._svc = svc
        self.journal = journal

    async def settings(self, db: AsyncSession) -> ChatFilesSettings:
        return await self._svc.get(db, "chat_files")  # type: ignore[return-value]

    def _fail(self, event: str, exc: Exception, meeting_id: uuid.UUID | None, extra: dict | None = None) -> None:
        log.error("Вложение чата: %s", event, extra={"error": str(exc), "meeting_id": str(meeting_id) if meeting_id else None})
        if self.journal is not None:
            self.journal.emit("storage", event, level="error", meeting_id=str(meeting_id) if meeting_id else None, message=str(exc)[:300], data=extra)

    async def _put(self, db: AsyncSession, raw_name: str, data: bytes, key_for, owner: uuid.UUID) -> dict:
        """Проверка и запись файла; возвращает поля метаданных. Если хранилище недоступно — понятная ошибка (503) и запись в журнале."""
        cfg = await self.settings(db)
        if not cfg.enabled:
            raise AttachmentError("Вложения в чат отключены администратором", 403)
        name = clean_filename(raw_name)
        ext, mime, kind = inspect(name, data, cfg)
        if kind == "image" and extension(name) != ext:
            name = name.rsplit(".", 1)[0] + "." + ext if "." in name else name + "." + ext
        aid = uuid.uuid4()
        key = key_for(aid, ext)
        try:
            backend, profile_id = await self._files.chat_backend(db)
            await storage_call(backend.write_bytes, key, data)
            stored = await storage_call(backend.size_of, key)
            if stored != len(data):                                     # записано не всё (диск заполнен, обрыв сети до SMB): вложение не создаём
                await storage_call(backend.delete, key)
                raise StorageError(f"в хранилище {stored} байт из {len(data)}")
        except StorageError as exc:
            self._fail("chat_file_save_failed", exc, owner, {"name": name, "size": len(data)})
            raise AttachmentError("Не удалось сохранить файл: хранилище вложений недоступно. Сообщите администратору — ошибка записана в журнал.", 503) from None
        return {"id": aid, "name": name, "mime": mime, "size": len(data), "kind": kind, "storage_key": key, "profile_id": profile_id}

    async def store(self, db: AsyncSession, meeting: Meeting, *, uploader_type: str, uploader_id: uuid.UUID, raw_name: str, data: bytes) -> ChatAttachment:
        """Вложение чата встречи. Метаданные создаются только после успешной записи файла."""
        f = await self._put(db, raw_name, data, lambda aid, ext: storage_key(meeting.id, aid, ext), meeting.id)
        att = ChatAttachment(meeting_id=meeting.id, uploader_type=uploader_type, uploader_id=uploader_id, **f)
        db.add(att)
        await db.commit()
        return att

    async def store_for_chat(self, db: AsyncSession, chat_id: uuid.UUID, *, uploader_id: uuid.UUID, raw_name: str, data: bytes) -> ChatFile:
        """Вложение корпоративного чата: те же правила и то же хранилище, путь `chats/<чат>/<id>.<расширение>`."""
        f = await self._put(db, raw_name, data, lambda aid, ext: f"chats/{chat_id}/{aid}.{ext}", chat_id)
        row = ChatFile(chat_id=chat_id, uploader_id=uploader_id, **f)
        db.add(row)
        await db.commit()
        return row

    async def read(self, db: AsyncSession, att: ChatAttachment) -> bytes:
        if att.file_state == "archived":
            raise AttachmentError("Хранилище с этим файлом выведено из работы: файл в архиве и недоступен.", 410)
        if att.file_state == "missing":
            raise AttachmentError("Файл удалён из хранилища и больше недоступен.", 410)
        try:
            backend = await self._files.chat_backend_for(db, att.profile_id)
            return await storage_call(backend.read_bytes, att.storage_key)
        except StorageNotFound:
            await mark_missing(db, att, self.journal, "вложение чата")
            raise AttachmentError("Файл не найден в хранилище — вероятно, его удалили вне приложения. Он больше не будет предлагаться.", 410) from None
        except StorageError as exc:
            self._fail("chat_file_read_failed", exc, getattr(att, "meeting_id", None) or getattr(att, "chat_id", None), {"attachment": str(att.id)})
            raise AttachmentError("Файл сейчас недоступен: хранилище не отвечает.", 503) from None

    async def remove_files(self, db: AsyncSession, atts: list[ChatAttachment]) -> set[uuid.UUID]:
        """Удаляет файлы вложений из хранилища (сбой одного не мешает остальным и пишется в журнал). Строки удаляет вызывающий, но только для удалённых файлов:
        иначе файл на отключённом томе остался бы навсегда без записи о нём. Ответ — вложения, файлы которых удалить не удалось."""
        failed: set[uuid.UUID] = set()
        down: set[uuid.UUID | None] = set()          # хранилище не отвечает: остальные его файлы не ждут тот же тайм-аут, удаление повторит следующая очистка
        for att in atts:
            if att.file_state == "archived":         # хранилище выведено из работы («После переезда»): файл остаётся там, строка удаляется
                continue
            if att.profile_id in down:
                failed.add(att.id)
                continue
            backend = None
            try:
                backend = await self._files.chat_backend_for(db, att.profile_id)
                await storage_call(backend.delete, att.storage_key)
            except StorageError as exc:
                failed.add(att.id)
                if backend is None or await storage_down(backend):
                    down.add(att.profile_id)
                self._fail("chat_file_delete_failed", exc, getattr(att, "meeting_id", None) or getattr(att, "chat_id", None), {"attachment": str(att.id)})
        return failed

    async def delete_for_meetings(self, db: AsyncSession, meeting_ids: list[uuid.UUID]) -> int:
        atts = list((await db.execute(select(ChatAttachment).where(ChatAttachment.meeting_id.in_(meeting_ids)))).scalars().all()) if meeting_ids else []
        if not atts:
            return 0
        failed = await self.remove_files(db, atts)
        gone = [a.id for a in atts if a.id not in failed]
        if gone:
            await db.execute(delete(ChatAttachment).where(ChatAttachment.id.in_(gone)))
        return len(gone)

    async def purge_orphans(self, db: AsyncSession) -> int:
        """Загружено, но так и не отправлено (закрыли вкладку, убрали превью): удаляем файл и строку — и в чатах встреч, и в корпоративных чатах."""
        n = 0
        for model in (ChatAttachment, ChatFile):
            old = list((await db.execute(select(model).where(model.message_id.is_(None), model.created_at < utcnow() - PENDING_TTL))).scalars().all())
            if old:
                failed = await self.remove_files(db, old)
                gone = [a.id for a in old if a.id not in failed]
                if gone:
                    await db.execute(delete(model).where(model.id.in_(gone)))
                n += len(gone)
        return n


def attachment_out(a: ChatAttachment) -> dict:
    return {"id": str(a.id), "name": a.name, "mime": a.mime, "size": a.size, "kind": a.kind, "missing": a.file_state in ("missing", "archived")}

