"""«После переезда»: архив ссылок на материалы хранилища, выведенного из работы навсегда.

Старое хранилище (обычно сетевая папка) отключили, а в базе остались ссылки на выгруженные туда записи, документы и вложения: каждая сверка пытается
до них достучаться и отчитывается «не удалось проверить». Администратор выбирает хранилище, которое больше не используется ни одной функцией, смотрит,
что именно будет отсоединено, и подтверждает. Ссылки переходят в состояние `archived` (не путать с `missing` — «файла нет, проверено»): сверка их не
проверяет, страницы не обращаются к хранилищу, ссылки на скачивание не выдаются. Встречи, тексты стенограмм и протоколов в базе, файлы, профили и аудит
не удаляются. Партию можно вернуть целиком: каждому объекту возвращается прежнее состояние, если с ним ничего не случилось после архивации.

Сетевых обращений нет нигде, кроме одной пробы доступности в предварительной проверке. Применение и возврат — под рекомендательной блокировкой
PostgreSQL и только когда не идут сверка, перенос и копирование между хранилищами.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections import Counter

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatAttachment, Meeting, Protocol, Recording, StorageMaterialArchive, StorageMigration, StorageSyncRun, StorageTransfer, utcnow
from .storage import storage_call

A = StorageMaterialArchive
LOCK_ID = 472910671
CHUNK = 500
PROBE_TIMEOUT_S = 20
MIGRATION_BUSY = ("scanning", "copying", "verifying", "switching", "cleaning", "waiting")
KIND_TITLE = {"recording": "записи", "protocol": "стенограммы, протоколы и резюме", "protocol_extra": "переписка и доски", "attachment": "вложения чата"}


class ArchiveError(Exception):
    pass


def kind_of(o) -> str:
    return o.model if o.model != "protocol_extra" else "extra:" + o.name


def identity(o) -> list[str]:
    return [o.backend_key, o.dir, o.name]


def state_of(o) -> str:
    if o.model == "protocol_extra":
        return ((o.row.meta or {}).get("export_files") or {}).get(o.name) or "ok"
    return o.row.file_state


def set_state(row, kind: str, value: str) -> None:
    if not kind.startswith("extra:"):
        row.file_state = value
        return
    meta = dict(row.meta or {})
    files = dict(meta.get("export_files") or {})
    files[kind.partition(":")[2]] = value
    meta["export_files"] = files
    row.meta = meta


def owned(key: str, pid: str) -> bool:
    """Объект лежит в профиле pid, который ни одна функция сейчас не использует (ключи сверки — reconcile.Obj.backend_key)."""
    return key in (f"profile:{pid}:audio", f"profile:{pid}:video", f"chat:{pid}") or key.startswith(f"docsp:{pid}:")


async def recording_archived(db: AsyncSession, rec_id) -> bool:
    """Запись из действующей партии «После переезда» (при удалении её состояние уже «deleting», поэтому смотрим партии)."""
    return (await db.execute(select(A.object_id).where(A.kind == "recording", A.object_id == rec_id, A.undone_at.is_(None)).limit(1))).first() is not None


def archived_filter(objs: list) -> list:
    """Сверка не проверяет отсоединённые объекты. Признак — состояние самого объекта, а не адрес: удаление или правка профиля их не «оживляет».
    Новая выгрузка документа возвращает ему «ok» (protocols._export_doc), и он снова проверяется."""
    return [o for o in objs if state_of(o) != "archived"]


async def _profiles(db: AsyncSession, files, settings_svc) -> list[dict]:
    out = await files.list(db)
    backup = getattr(await settings_svc.get(db, "auto_backup"), "profile_id", "")
    for p in out:
        if p["id"] == backup:
            p["used_by"] = [*p["used_by"], "Копии настроек"]
    return out


async def _guard(db: AsyncSession) -> None:
    """Одна операция с архивом за раз (повторное нажатие ждёт и затем видит, что партия уже создана) и не во время сверки или переноса."""
    if (await db.connection()).dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_ID})
    from .reconcile import close_stale_runs      # reconcile импортирует этот модуль
    await close_stale_runs(db)
    for model, cond, what in ((StorageSyncRun, StorageSyncRun.status == "running", "сверка хранилищ"),
                              (StorageTransfer, StorageTransfer.state.in_(("queued", "running")), "копирование между хранилищами"),
                              (StorageMigration, StorageMigration.state.in_(MIGRATION_BUSY), "перенос хранилища")):
        if (await db.execute(select(model.id).where(cond).limit(1))).first():
            raise ArchiveError(f"Сейчас идёт {what}. Дождитесь окончания и повторите.")


async def _plan(db: AsyncSession, files, settings_svc, rec_path: str, pid: str) -> tuple[dict, list]:
    from .reconcile import Reconciler      # reconcile импортирует этот модуль

    prof = next((p for p in await _profiles(db, files, settings_svc) if p["id"] == pid), None)
    if prof is None:
        raise ArchiveError("Хранилище не найдено.")
    if prof["used_by"]:
        raise ArchiveError(f"Хранилище используется: {', '.join(prof['used_by'])}. Сначала переключите эти функции на другое хранилище.")
    rec = Reconciler(None, files, rec_path)
    items: list[tuple[object, str]] = []
    kinds: Counter = Counter()
    states: Counter = Counter()
    skipped: Counter = Counter()
    first = last = None
    after = None
    while True:
        stmt = select(Meeting.id, Meeting.started_at).where(Meeting.ended_at.is_not(None)).order_by(Meeting.id).limit(200)
        if after is not None:
            stmt = stmt.where(Meeting.id > after)
        batch = (await db.execute(stmt)).all()
        if not batch:
            break
        after = batch[-1][0]
        started = dict(batch)
        for o in await rec._collect(db, [i for i, _ in batch]):
            if not owned(o.backend_key, pid):
                continue
            st = state_of(o)
            if st == "deleting":
                skipped["удаляется"] += 1
                continue
            if o.model == "recording" and o.local_ok:
                skipped["есть копия на диске сервера — доступна"] += 1
                continue
            items.append((o, st))
            kinds[KIND_TITLE[o.model]] += 1
            states[st] += 1
            when = started.get(o.row.meeting_id)
            if when is not None:
                first = when if first is None or when < first else first
                last = when if last is None or when > last else last
    archived = (await db.execute(select(func.count()).select_from(A).where(A.undone_at.is_(None), A.info["profile"].as_string() == pid))).scalar_one()
    manifest = sorted((kind_of(o), str(o.row.id), identity(o), st) for o, st in items)
    token = hashlib.sha256(json.dumps([pid, manifest], ensure_ascii=False).encode()).hexdigest()
    summary = {"profile": {k: prof[k] for k in ("id", "name", "kind", "address")}, "count": len(items), "by_kind": dict(kinds), "states": dict(states),
               "skipped": dict(skipped), "archived": archived, "period": {"from": first.isoformat() if first else None, "to": last.isoformat() if last else None},
               "token": token}
    return summary, items


async def overview(db: AsyncSession, files, settings_svc) -> dict:
    by_profile = dict((await db.execute(select(A.info["profile"].as_string(), func.count()).where(A.undone_at.is_(None))
                                        .group_by(A.info["profile"].as_string()))).all())
    profiles = await _profiles(db, files, settings_svc)
    names = {p["id"]: p["name"] for p in profiles}
    retired = [{k: p[k] for k in ("id", "name", "kind", "address")} | {"archived": by_profile.get(p["id"], 0)} for p in profiles if not p["used_by"]]
    rows = (await db.execute(select(A.batch_id, func.min(A.created_at), func.max(A.actor), func.count(), func.max(A.undone_at), func.max(A.undone_by),
                                    func.max(A.info["profile"].as_string()))
                             .group_by(A.batch_id).order_by(func.min(A.created_at).desc()).limit(20))).all()
    batches = [{"id": str(b), "created_at": c.isoformat() if c else None, "actor": a, "count": n, "undone_at": u.isoformat() if u else None, "undone_by": ub,
                "profile": names.get(p or "", "хранилище удалено из настроек" if p else "—")} for b, c, a, n, u, ub, p in rows]
    return {"archived": sum(by_profile.values()), "retired": retired, "batches": batches}


async def preview(db: AsyncSession, files, settings_svc, rec_path: str, pid: str) -> dict:
    summary, _ = await _plan(db, files, settings_svc, rec_path, pid)
    row = await files.row(db, pid)
    try:      # и создание хранилища — в потоке: Path.resolve() на отвалившемся CIFS-томе может зависнуть
        await asyncio.wait_for(storage_call(lambda: files.build(row).probe()), PROBE_TIMEOUT_S)
        summary["reachable"], summary["error"] = True, None
    except asyncio.TimeoutError:
        summary["reachable"], summary["error"] = False, f"нет ответа за {PROBE_TIMEOUT_S} с"
    except Exception as exc:  # noqa: BLE001 — недоступность и есть повод для архивации; причина показывается администратору
        summary["reachable"], summary["error"] = False, str(exc)[:200]
    return summary


async def apply(db: AsyncSession, files, settings_svc, rec_path: str, pid: str, token: str, actor: str) -> dict:
    """Вызывающий фиксирует транзакцию (вместе с записью аудита)."""
    await _guard(db)
    summary, items = await _plan(db, files, settings_svc, rec_path, pid)
    if not items:
        raise ArchiveError("Ссылок для архивации нет: всё уже отсоединено или доступно на диске сервера.")
    if not token or token != summary["token"]:
        raise ArchiveError("Состав материалов изменился после проверки. Откройте проверку ещё раз.")
    # строки блокируются и перечитываются: удаление, начатое после проверки, не должно затереться «archived»
    for model, oid in {(type(o.row), o.row.id) for o, _ in items}:
        if await db.get(model, oid, with_for_update=True, populate_existing=True) is None:
            raise ArchiveError("Состав материалов изменился после проверки. Откройте проверку ещё раз.")
    if any(state_of(o) != st for o, st in items):
        raise ArchiveError("Состав материалов изменился после проверки. Откройте проверку ещё раз.")
    batch, now = uuid.uuid4(), utcnow()
    rows = []
    for o, st in items:
        kind = kind_of(o)
        rows.append({"kind": kind, "object_id": o.row.id, "batch_id": batch, "meeting_id": o.row.meeting_id, "run_id": batch, "actor": actor, "created_at": now,
                     "info": {"identity": identity(o), "previous": st, "profile": pid}})
        set_state(o.row, kind, "archived")
    for i in range(0, len(rows), CHUNK):
        await db.execute(insert(A), rows[i:i + CHUNK])
    await db.flush()
    return {"batch_id": str(batch), "count": len(rows), "profile": summary["profile"]["name"], "by_kind": summary["by_kind"]}


async def undo(db: AsyncSession, batch_id: str, actor: str) -> dict:
    """Вернуть партию. Объект пропускается с причиной, если его удалили или его состояние с тех пор изменилось; остальным возвращается прежнее
    состояние, и следующая сверка проверяет их заново (в том числе перенесённые)."""
    await _guard(db)
    try:
        bid = uuid.UUID(str(batch_id))
    except ValueError:
        raise ArchiveError("Партия не найдена.") from None
    rows = (await db.execute(select(A).where(A.batch_id == bid, A.undone_at.is_(None)))).scalars().all()
    if not rows:
        raise ArchiveError("Партия не найдена или уже возвращена.")
    returned, skipped = 0, Counter()
    for r in rows:
        model = {"recording": Recording, "attachment": ChatAttachment}.get(r.kind, Protocol)
        obj = await db.get(model, r.object_id, with_for_update=True, populate_existing=True)
        info = r.info or {}
        if obj is None or obj.meeting_id != r.meeting_id:
            skipped["материал удалён"] += 1
            continue
        cur = ((obj.meta or {}).get("export_files") or {}).get(r.kind.partition(":")[2]) if r.kind.startswith("extra:") else obj.file_state
        if cur not in ("archived", "missing"):              # «missing» — партии временного исправления 0.91.0
            skipped["состояние изменилось после архивации"] += 1
            continue
        set_state(obj, r.kind, info.get("previous") if info.get("previous") in ("ok", "missing") else "missing")
        returned += 1
    await db.execute(update(A).where(A.batch_id == bid, A.undone_at.is_(None)).values(undone_at=utcnow(), undone_by=actor))
    await db.flush()
    return {"batch_id": str(bid), "returned": returned, "skipped": dict(skipped)}
