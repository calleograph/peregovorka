"""Админка: настройки (хранилище, обезличивание, LLM, протокол, экран, общие), пользователи,
встречи, каталог AD, состояние системы. Все эндпоинты — только для администратора; изменения — в аудит."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..services import asr_state
from ..auth.deps import SessionUser, client_ip, get_db, require_admin
from ..auth.directory import DirectoryError
from ..integrations.llm import LlmClient
from ..models import Meeting, MeetingGrant, MeetingParticipant, Protocol, Recording, Room, TranscriptSegment, User
from ..services import diagnostics, timings
from ..services.audit import write_audit
from ..services.settings import CHAT_TYPES, FORBIDDEN_EXTENSIONS, GROUPS, SettingsError
from ..services.storage import SmbError, StorageError, build_storage, storage_call
from .meetings import meeting_counts, meeting_guests, meeting_out
from .schemas import MeetingOut
from ..auth.directory import ldap_call

router = APIRouter(prefix="/admin", tags=["admin"])


# ----------------------------------------------------------------------------- настройки
@router.get("/settings")
async def all_settings(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    svc = request.app.state.settings_svc
    return {g: await svc.public(db, g) for g in GROUPS}


@router.get("/settings/{group}")
async def get_settings(group: str, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if group not in GROUPS:
        raise HTTPException(status_code=404, detail="Неизвестная группа настроек")
    return await request.app.state.settings_svc.public(db, group)


@router.put("/settings/{group}")
async def put_settings(group: str, request: Request, body: dict[str, Any] = Body(...),
                       su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Частичное обновление группы. Секреты: поле отсутствует/null — не менять; "" — очистить; строка — задать."""
    if group not in GROUPS:
        raise HTTPException(status_code=404, detail="Неизвестная группа настроек")
    svc = request.app.state.settings_svc
    before_acl = None
    if group == "access":    # для аудита: какие группы добавлены и убраны (только DN групп — не секреты)
        _a = await svc.get(db, "access")
        before_acl = {"admin_groups": list(_a.admin_groups), "user_groups": list(_a.user_groups)}   # type: ignore[attr-defined]
    if group == "chat_files":                # сохранённые значения прежних версий модель настроек очищает молча, а новый ввод должен получить ответ
        names = [e.lstrip(".") for e in re.split(r"[,\s;]+", str(body.get("allowed_extensions") or "").lower())]
        unknown = [e for e in names if e and e not in CHAT_TYPES and e not in FORBIDDEN_EXTENSIONS]         # запрещённые типы отклоняет сама модель настроек
        if unknown:
            raise HTTPException(status_code=422, detail="В чате нельзя разрешить эти типы файлов: " + ", ".join(unknown) + ". Допустимы: " + ", ".join(CHAT_TYPES) + ".")
    try:
        if group in ("storage", "audio_storage", "journal", "chat_files"):  # ошибки каталога видны сразу, а не при первой выгрузке
            new = await svc.preview(db, group, body)
            try:
                if getattr(new, "profile_id", ""):
                    await request.app.state.files.row(db, new.profile_id)   # type: ignore[attr-defined]
                elif group != "chat_files":
                    build_storage(new, request.app.state.settings.data_dir)  # type: ignore[arg-type]
            except StorageError as exc:
                raise SettingsError(str(exc)) from None
        if group == "video":                     # видеозаписи: выбранное хранилище должно существовать
            new = await svc.preview(db, group, body)
            if new.storage == "profile":  # type: ignore[attr-defined]
                if not new.profile_id:  # type: ignore[attr-defined]
                    raise SettingsError("Выберите файловое хранилище для видеозаписей или вариант «Как аудиозаписи».")
                await request.app.state.files.row(db, new.profile_id)   # type: ignore[attr-defined]
        if group == "multifactor" and (why := (await svc.preview(db, group, body)).problem()):  # type: ignore[attr-defined]
            raise SettingsError(why)
        changed = await svc.update(db, group, body, actor=su.display_name)
        if group == "api":
            request.app.state.api_cfg_cache = None      # публичный API читает настройки с коротким кэшем; изменение действует сразу
        if group == "net_trust":
            await request.app.state.netcfg.refresh(svc, request.app.state.session_maker)     # определение адреса клиента меняется сразу в этом процессе (в остальных — не позже 10 с)
    except SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    secrets = set(GROUPS[group].SECRETS)
    details: dict[str, Any] = {"changed": changed, "protected_changed": [c for c in changed if c in secrets]}
    if before_acl is not None:
        _n = await svc.get(db, "access")
        for key, label in (("user_groups", "login"), ("admin_groups", "admin")):
            old = {g.lower(): g for g in before_acl[key]}
            new = {g.lower(): g for g in getattr(_n, key)}
            added = [new[k] for k in new if k not in old]
            removed = [old[k] for k in old if k not in new]
            if added or removed:
                details[f"{label}_groups_added"], details[f"{label}_groups_removed"] = added, removed
                request.app.state.journal.emit("auth", f"acl_{label}_changed", level="warn", user=su.display_name, ip=client_ip(request),
                                               message=f"{'группы допуска' if label == 'login' else 'группы администраторов'}: добавлено {len(added)}, убрано {len(removed)}",
                                               data={"added": added, "removed": removed})
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action=f"settings.{group}.update",
                      target_type="settings", target_id=group, ip=client_ip(request), details=details)
    await db.commit()
    if group in ("captcha", "login_protection", "net_trust", "auth_security", "anonymizer") and changed:       # значимые изменения правил безопасности — и в журнал безопасности
        await request.app.state.secevents.emit("security_settings_changed", ip=client_ip(request), account=su.display_name, result="ok", reason=f"изменены настройки «{group}»: {', '.join(changed)[:200]}",
                                               component="admin")
    return await svc.public(db, group)


async def probe_storage(app, db: AsyncSession, group: str, cfg) -> dict:
    """Пробная запись в хранилище функции (документы встреч, аудио, журнал, вложения чата) — кнопка «Проверить подключение» и центр уведомлений «Обзора»."""
    files = app.state.files
    try:
        if group == "chat_files":
            backend = (await files.chat_backend(db))[0]
        elif getattr(cfg, "profile_id", ""):
            backend = await files.backend(db, group, "") if cfg.enabled else None   # type: ignore[attr-defined]
        else:
            backend = build_storage(cfg, app.state.settings.data_dir)  # type: ignore[arg-type]
    except StorageError as exc:
        return {"ok": False, "message": str(exc), "ms": 0}
    if backend is None:
        return {"ok": False, "message": "Выгрузка выключена (включите и сохраните).", "ms": 0}
    started = asyncio.get_running_loop().time()
    try:
        msg = await storage_call(backend.test)
        ok = True
    except StorageError as exc:
        msg, ok = str(exc), False
    return {"ok": ok, "message": msg, "ms": int((asyncio.get_running_loop().time() - started) * 1000)}


@router.post("/settings/{group}/test")
async def test_settings(group: str, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Проверка СОХРАНЁННЫХ настроек: хранилище (пробная запись), обезличивание, LLM."""
    svc = request.app.state.settings_svc
    app_s = request.app.state.settings
    tr = getattr(request.app.state, "test_transports", {}) or {}
    try:
        cfg = await svc.get(db, group)
    except SettingsError as exc:
        return {"ok": False, "message": str(exc), "ms": 0}
    if group in ("storage", "audio_storage", "journal", "chat_files"):
        return await probe_storage(request.app, db, group, cfg)
    if group == "llm":
        ext = cfg.model_copy(update={"provider": "external", "enabled": True})   # type: ignore[attr-defined]
        ok, msg, ms = await request.app.state.llm.client(ext, ca_file=app_s.ldap_ca_file or None, transport=tr.get("llm")).test()  # type: ignore[arg-type]
        return {"ok": ok, "message": msg, "ms": ms}
    if group == "bitrix24":
        ok, msg, ms = await request.app.state.enrichment.check()
        return {"ok": ok, "message": msg, "ms": ms}
    raise HTTPException(status_code=404, detail="Для этой группы проверки нет")


# --------------------------------------------------------------------------- пользователи
@router.get("/users")
async def list_users(q: str = Query("", max_length=100), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                     su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    stmt = select(User).order_by(User.display_name).limit(limit).offset(offset)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(func.lower(User.display_name).like(like) | func.lower(User.sam_account_name).like(like))
    rows = (await db.execute(stmt)).scalars().all()
    return [{"id": str(u.id), "sam_account_name": u.sam_account_name, "display_name": u.display_name, "email": u.email,
             "is_active": u.is_active, "is_admin": u.last_is_admin, "last_login_at": u.last_login_at, "ad_guid": u.ad_guid, "totp_enabled": u.totp_enabled}
            for u in rows]


@router.patch("/users/{user_id}")
async def patch_user(user_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...),
                     su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if "is_active" not in body or not isinstance(body["is_active"], bool):
        raise HTTPException(status_code=422, detail="Ожидается is_active: true|false")
    if user.id == su.user_id and not body["is_active"]:
        raise HTTPException(status_code=409, detail="Нельзя отключить самого себя")
    user.is_active = body["is_active"]
    redis = request.app.state.redis
    key = f"user:inactive:{user.id}"
    if user.is_active:
        await redis.delete(key)
    else:  # действующие сессии прекращаются при ближайшем запросе — и сразу удаляются (на всех устройствах)
        await redis.set(key, "1", ex=request.app.state.settings.session_absolute_timeout_seconds)
        await request.app.state.sessions.destroy_user(str(user.id))
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="user.activate" if user.is_active else "user.deactivate",
                      target_type="user", target_id=str(user.id), ip=client_ip(request), details={"sam": user.sam_account_name})
    await db.commit()
    return {"id": str(user.id), "is_active": user.is_active}


@router.get("/users/{user_id}/sessions")
async def user_sessions(user_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin)):
    """Активные сессии пользователя (администратору: устройство, адрес, последняя активность)."""
    items = [{k: v for k, v in x.items() if k not in ("_key", "current")} for x in await request.app.state.sessions.list_user(str(user_id))]
    return {"items": items}


@router.delete("/users/{user_id}/sessions", status_code=200)
async def end_user_sessions(user_id: uuid.UUID, request: Request, pub: str | None = Query(default=None, max_length=40), su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Принудительно завершить одну (`?pub=`) или все сессии пользователя."""
    store = request.app.state.sessions
    if pub:
        ended = 1 if await store.destroy_pub(str(user_id), pub) else 0
    else:
        ended = await store.destroy_user(str(user_id))
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="auth.session_ended", target_type="user", target_id=str(user_id), ip=client_ip(request),
                      details={"by": "admin", "count": ended, "session": pub})
    await db.commit()
    return {"ended": ended}


# --------------------------------------------------------------------------- каталог AD
@router.get("/directory/search")
async def directory_search(request: Request, kind: str = Query(pattern="^(group|user)$"), q: str = Query(min_length=2, max_length=100),
                           su: SessionUser = Depends(require_admin)):
    try:
        return await ldap_call(request.app.state.directory.search, kind, q, 20)
    except DirectoryError as exc:
        raise HTTPException(status_code=503, detail="Каталог не подключён. Администратор добавляет подключение в разделе «Каталог: подключения LDAP/AD»." if exc.code == "not_configured"
                            else f"Каталог недоступен ({exc.code})") from None


# ------------------------------------------------------------------------------- встречи
@router.get("/meetings", response_model=list[MeetingOut])
async def admin_meetings(active: bool | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                         su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    stmt = select(Meeting).order_by(Meeting.started_at.desc()).limit(limit).offset(offset)
    if active is True:
        stmt = stmt.where(Meeting.ended_at.is_(None))
    elif active is False:
        stmt = stmt.where(Meeting.ended_at.is_not(None))
    meetings = list((await db.execute(stmt)).scalars().unique())
    counts, guests = await meeting_counts(db, [m.id for m in meetings]), await meeting_guests(db, [m.id for m in meetings])
    return [meeting_out(m, counts.get(m.id), guests.get(m.id), contacts=True) for m in meetings]


@router.get("/meetings/{meeting_id}/grants")
async def list_grants(meeting_id: uuid.UUID, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Явные разрешения на просмотр завершённой встречи (помимо участников и политики комнаты)."""
    rows = (await db.execute(select(MeetingGrant).where(MeetingGrant.meeting_id == meeting_id))).scalars().unique().all()
    return [{"user_id": str(g.user_id), "display_name": g.user.display_name, "sam_account_name": g.user.sam_account_name,
             "granted_by": g.granted_by, "created_at": g.created_at} for g in rows]


@router.post("/meetings/{meeting_id}/grants", status_code=201)
async def add_grant(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...),
                    su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    try:
        uid = uuid.UUID(str(body.get("user_id")))
    except ValueError:
        raise HTTPException(status_code=422, detail="user_id: UUID пользователя") from None
    user = await db.get(User, uid)
    if user is None or await db.get(Meeting, meeting_id) is None:
        raise HTTPException(status_code=404, detail="Пользователь или встреча не найдены")
    exists = (await db.execute(select(MeetingGrant.id).where(MeetingGrant.meeting_id == meeting_id, MeetingGrant.user_id == uid))).first()
    if not exists:
        db.add(MeetingGrant(meeting_id=meeting_id, user_id=uid, granted_by=su.display_name))
        await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.grant", target_type="meeting",
                          target_id=str(meeting_id), ip=client_ip(request), details={"user": user.sam_account_name})
        await db.commit()
    return {"ok": True}


@router.delete("/meetings/{meeting_id}/grants/{user_id}", status_code=204)
async def remove_grant(meeting_id: uuid.UUID, user_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin),
                       db: AsyncSession = Depends(get_db)):
    await db.execute(delete(MeetingGrant).where(MeetingGrant.meeting_id == meeting_id, MeetingGrant.user_id == user_id))
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.revoke", target_type="meeting",
                      target_id=str(meeting_id), ip=client_ip(request), details={"user_id": str(user_id)})
    await db.commit()


@router.post("/meetings/{meeting_id}/end", status_code=204)
async def admin_end_meeting(meeting_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin),
                            db: AsyncSession = Depends(get_db)):
    meeting = await db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена")
    if await request.app.state.meetings.end(db, meeting, "admin", kick=True):
        await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.force_end",
                          target_type="meeting", target_id=str(meeting_id), ip=client_ip(request), details={"room": meeting.room.slug})
        await db.commit()


@router.get("/recordings")
async def list_recordings(room_id: uuid.UUID | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                          su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    stmt = (select(Recording, Room.name).join(Room, Room.id == Recording.room_id).order_by(Recording.created_at.desc(), Recording.id)
            .limit(limit).offset(offset))
    if room_id:
        stmt = stmt.where(Recording.room_id == room_id)
    return [{"id": str(r.id), "meeting_id": str(r.meeting_id), "room": name, "identity": r.participant_identity, "kind": r.kind, "path": r.path,
             "size_bytes": r.size_bytes, "duration_s": r.duration_s, "created_at": r.created_at,
             "export_status": r.export_status, "export_location": r.export_location, "export_error": r.export_error, "file_state": r.file_state,
             "delete_error": r.delete_error, "delete_next_at": r.delete_next_at}
            for r, name in (await db.execute(stmt)).all()]


@router.get("/diagnostics/report")
async def diagnostics_report(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Диагностический отчёт для скачивания (JSON): версии, ядро, WebSocket, RTC, зависимости. Секреты замаскированы."""
    rep = await diagnostics.build_report(request.app)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="diagnostics.report", target_type="system",
                      target_id="diagnostics", ip=client_ip(request), details={"problems": len(rep.get("verdict", []))})
    await db.commit()
    return rep


@router.post("/recordings/retry-exports")
async def retry_exports(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Повторить выгрузку записей, которые не удалось сохранить во внешнее хранилище."""
    n = await request.app.state.protocols.retry_pending_exports(db)
    failed = (await db.execute(select(func.count()).select_from(Recording).where(Recording.export_status.in_(("pending", "failed"))))).scalar_one()
    return {"exported": n, "still_failed": failed}


@router.post("/retention/run")
async def run_retention_now(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Запустить очистку по срокам хранения немедленно (иначе — раз в час)."""
    from ..workers.retention import run_retention_once

    stats = await run_retention_once(request.app.state.session_maker, request.app.state.protocols)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="retention.run", target_type="system",
                      target_id="retention", ip=client_ip(request), details=stats)
    await db.commit()
    return stats


@router.get("/client-diagnostics")
async def client_diagnostics(request: Request, su: SessionUser = Depends(require_admin)):
    """Последние события и метрики качества, присланные браузерами участников."""
    import json as _json

    r = request.app.state.redis
    ev = [_json.loads(x) for x in await r.lrange("clientdiag:events", 0, 99)]
    mt = [_json.loads(x) for x in await r.lrange("clientdiag:metrics", 0, 99)]
    lc = [_json.loads(x) for x in await r.lrange("clientdiag:lifecycle", 0, 199)]
    return {"events": ev, "metrics": mt, "lifecycle": lc}


# События микрофона, которые сравниваются по клиентам (браузер или приложение): микрофон занят, не открылся, пропал во время встречи, вернулся сам,
# не вернулся, «тишина» от системы. Знаменатель — попытки входа (join_attempt). Так различие «Edge против приложения для Windows» видно по реальной
# работе пользователей, без ручной сравнительной проверки на одном компьютере.
MIC_EVENTS = ("mic_busy", "mic_failed", "mic_permission_denied", "mic_lost", "mic_recovered", "mic_recovery_failed", "mic_silent", "join_without_mic",
              "mic_retry_recovered", "mic_retry_failed")


def client_family(client: str | None) -> str:
    """«Edge 148 · Windows 10/11» → «Edge · Windows 10/11»: номер версии браузера не дробит строки, версия приложения Windows сохраняется."""
    if not client:
        return "неизвестно"
    parts = [p.strip() for p in client.split("·")]
    br = parts[0]
    if not br.startswith("Peregovorka"):
        br = re.sub(r"\s+\d+(?:\.\d+)*$", "", br)
    return " · ".join([br, *parts[1:]])


@router.get("/client-diagnostics/microphone")
async def microphone_by_client(days: int = Query(30, ge=1, le=365), su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Сбои микрофона по видам клиентов за `days` дней из журнала событий (хранится по настройке «Хранение журнала», по умолчанию 30 дней)."""
    from datetime import timedelta

    from ..models import EventLog
    from ..models.base import utcnow

    since = utcnow() - timedelta(days=days)
    q = (select(EventLog.client, EventLog.event, func.count(), func.count(func.distinct(EventLog.user_name)))
         .where(EventLog.at >= since, EventLog.event.in_(("join_attempt", *MIC_EVENTS))).group_by(EventLog.client, EventLog.event))
    rows: dict[str, dict[str, Any]] = {}
    for client, event, n, users in (await db.execute(q)).all():
        r = rows.setdefault(client_family(client), {"client": client_family(client), "joins": 0, "users": 0, **{e: 0 for e in MIC_EVENTS}})
        if event == "join_attempt":
            r["joins"] += n
            r["users"] = max(r["users"], users)
        else:
            r[event] += n
    out = []
    for r in rows.values():
        problems = r["mic_busy"] + r["mic_failed"] + r["mic_lost"] + r["mic_silent"]
        r["problems_per_100_joins"] = round(100 * problems / r["joins"], 1) if r["joins"] else None
        out.append(r)
    out.sort(key=lambda r: -r["joins"])
    return {"days": days, "events": list(MIC_EVENTS), "rows": out}


@router.get("/meetings/{meeting_id}/diagnostics")
async def meeting_diagnostics(meeting_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Диагностика одной встречи (текущей или завершённой): события, фазы подключения и замеры качества, присланные браузерами именно этой встречи.
    Источник — те же списки, что у «Диагностики клиентов» (последние события, хранятся сутки): для давно завершённой встречи данных может не остаться — это видно в ответе."""
    import json as _json

    meeting = await db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена")
    mid = str(meeting.id)
    r = request.app.state.redis

    async def pick(key: str, count: int) -> list[dict]:
        out = []
        for raw in await r.lrange(key, 0, count - 1):
            try:
                item = _json.loads(raw)
            except ValueError:
                continue
            if item.get("meeting_id") == mid:
                out.append(item)
        return out

    events, metrics, lifecycle = await pick("clientdiag:events", 400), await pick("clientdiag:metrics", 400), await pick("clientdiag:lifecycle", 800)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.diagnostics_view", target_type="meeting", target_id=mid, ip=client_ip(request), details={})
    await db.commit()
    return {"meeting": {"id": mid, "room": meeting.livekit_room, "started_at": meeting.started_at, "ended_at": meeting.ended_at, "end_reason": meeting.end_reason},
            "events": events, "metrics": metrics, "lifecycle": lifecycle, "retention_note": "События и замеры хранятся сутки, до 200–800 последних записей на все встречи сразу."}


_host_stats = diagnostics.host_stats


# -------------------------------------------------------------------------------- система
@router.get("/attention")
async def attention_list(request: Request, refresh: bool = False, su: SessionUser = Depends(require_admin)):
    """Центр внимания «Обзора»: состояния всех модулей, требующие действия администратора (services/attention.py)."""
    from ..services import attention  # noqa: PLC0415

    return await attention.collect(request.app, request.app.state.session_maker, refresh=refresh)


@router.get("/system")
async def system_status(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    app = request.app
    s = app.state.settings
    out: dict[str, Any] = {"version": s.app_version, "commit": s.app_git_commit, "built_at": s.app_built_at, "public_url": s.app_public_url, "checks": {}}

    out["checks"]["postgres"] = {"ok": True}
    try:
        await app.state.redis.ping()
        out["checks"]["redis"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        out["checks"]["redis"] = {"ok": False, "error": type(exc).__name__}
    try:
        async with httpx.AsyncClient(timeout=2.0) as c:
            out["checks"]["livekit"] = {"ok": (await c.get(s.livekit_http_url + "/")).status_code == 200}
    except Exception as exc:  # noqa: BLE001
        out["checks"]["livekit"] = {"ok": False, "error": type(exc).__name__}
    hb = await app.state.bridge.heartbeat()
    out["checks"]["asr"] = {**asr_state.state(hb), **({k: hb.get(k) for k in ("queue_depth", "dropped", "errors", "active_meetings", "processed", "avg_infer_ms", "avg_queue_ms", "rtf", "provider", "torch_threads", "torch_interop_threads", "active_model", "loading_model", "model_error")} if hb else {})}
    try:
        await ldap_call(app.state.directory.check_service_account)
        out["checks"]["ldap"] = {"ok": True}
    except DirectoryError as exc:
        out["checks"]["ldap"] = {"ok": True, "configured": False} if exc.code == "not_configured" else {"ok": False, "error": exc.code}
    except Exception as exc:  # noqa: BLE001
        out["checks"]["ldap"] = {"ok": False, "error": type(exc).__name__}

    out["host"] = _host_stats()
    out["kernel"] = diagnostics.kernel_report()
    out["timings"] = await timings.averages(app.state.redis)
    out["versions"] = {"livekit_server": s.livekit_server_version or "unknown", "livekit_python_sdk_asr": (hb or {}).get("livekit_sdk")}
    online = (await db.execute(select(func.count(func.distinct(MeetingParticipant.user_id))).join(Meeting, Meeting.id == MeetingParticipant.meeting_id)
                               .where(Meeting.ended_at.is_(None), MeetingParticipant.left_at.is_(None)))).scalar_one()
    out["live"] = {"users_online": online}
    counters = {k: int(v) for k, v in (await app.state.redis.hgetall("counters:realtime")).items()}
    cm = [json.loads(x) for x in await app.state.redis.lrange("clientdiag:metrics", 0, 99)]

    def avg(key: str):
        vals = [m[key] for m in cm if isinstance(m.get(key), (int, float))]
        return round(sum(vals) / len(vals), 1) if vals else None

    joins = max(counters.get("room_create", 0), 1)
    out["realtime"] = {
        "active_meetings": (await db.execute(select(func.count()).select_from(Meeting).where(Meeting.ended_at.is_(None)))).scalar_one(),
        "users_online": online, "counters": counters, "rooms_per_join": round((counters.get("room_create", 0) + counters.get("room_create_rejoin", 0)) / joins, 2),
        "client": {"samples": len(cm), "rtt_ms": avg("rtt_ms"), "packet_loss_pct": avg("packet_loss_pct"),
                   "bitrate_out_kbps": avg("bitrate_out_kbps"), "bitrate_in_kbps": avg("bitrate_in_kbps")},
        "recording": {k: (hb or {}).get(k) for k in ("recorder_queue", "recorder_dropped", "recorder_written_mb")},
    }
    out["recording_export"] = {
        "failed": (await db.execute(select(func.count()).select_from(Recording).where(Recording.export_status.in_(("pending", "failed"))))).scalar_one()}
    out["counts"] = {
        "users": (await db.execute(select(func.count()).select_from(User))).scalar_one(),
        "rooms": (await db.execute(select(func.count()).select_from(Room))).scalar_one(),
        "meetings": (await db.execute(select(func.count()).select_from(Meeting))).scalar_one(),
        "active_meetings": (await db.execute(select(func.count()).select_from(Meeting).where(Meeting.ended_at.is_(None)))).scalar_one(),
        "segments": (await db.execute(select(func.count()).select_from(TranscriptSegment))).scalar_one(),
        "recordings": (await db.execute(select(func.count()).select_from(Recording))).scalar_one(),
        "recordings_bytes": (await db.execute(select(func.coalesce(func.sum(Recording.size_bytes), 0)))).scalar_one(),
        "protocols": (await db.execute(select(func.count()).select_from(Protocol))).scalar_one(),
    }
    try:
        free = shutil.disk_usage(s.data_dir).free
        out["disk_free_bytes"] = free
    except OSError:
        out["disk_free_bytes"] = None
    out["master_key_ok"] = app.state.settings_svc._box is not None  # noqa: SLF001 — только флаг для UI
    return out


# ------------------------------------------------------------------------ хранилища (профили)
@router.get("/storages")
async def storages_list(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Хранилища создаются один раз; функции (записи, протоколы, вложения чата, журнал) лишь выбирают одно из них."""
    from ..services.filestore import FOLDERS  # noqa: PLC0415

    return {"items": await request.app.state.files.list(db), "folders": list(FOLDERS)}


@router.post("/storages", status_code=201)
async def storages_create(request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    try:
        out = await request.app.state.files.create(db, str(body.get("name", "")), str(body.get("kind", "")), body.get("config") or {}, str(body.get("secret") or ""))
    except (SettingsError, StorageError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="storage.create", target_type="storage", target_id=out["id"],
                      ip=client_ip(request), details={"name": out["name"], "kind": out["kind"], "address": out["address"]})
    await db.commit()
    return out


@router.patch("/storages/{profile_id}")
async def storages_update(profile_id: str, request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_admin),
                          db: AsyncSession = Depends(get_db)):
    try:
        out = await request.app.state.files.update(db, profile_id, body)
    except (SettingsError, StorageError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="storage.update", target_type="storage", target_id=profile_id,
                      ip=client_ip(request), details={"name": out["name"], "changed": sorted(k for k in body if k in ("name", "config", "secret")),
                                                       "secret_changed": body.get("secret") is not None})
    await db.commit()
    return out


@router.delete("/storages/{profile_id}", status_code=204)
async def storages_delete(profile_id: str, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    try:
        await request.app.state.files.delete(db, profile_id)
    except SettingsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="storage.delete", target_type="storage", target_id=profile_id,
                      ip=client_ip(request))
    await db.commit()


@router.post("/storages/{profile_id}/test")
async def storages_test(profile_id: str, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Пробная запись и создание подпапок (Audio, Transcripts, Protocols, Chat, Boards, Logs)."""
    started = asyncio.get_running_loop().time()
    files = request.app.state.files
    diagnostic = {}
    profile_name = None
    try:
        profile = await files.row(db, profile_id)
        profile_name = profile.name
        msg, ok = await files.test_profile(db, profile_id), True
    except (SettingsError, StorageError) as exc:
        msg, ok = str(exc), False
        if isinstance(exc, SmbError):
            diagnostic = exc.diagnostic()
    ms = int((asyncio.get_running_loop().time() - started) * 1000)
    status = "Проверка пройдена." if ok else "Проверка не пройдена."
    message = f"Хранилище «{profile_name}». {status} {msg}" if profile_name else f"{status} {msg}"
    request.app.state.journal.emit("storage", "storage_test", level="info" if ok else "warn", user=su.display_name, ip=client_ip(request),
                                   message=message, data={"profile": profile_id, "profile_name": profile_name, "ok": ok, "ms": ms, **diagnostic})
    result = {"ok": ok, "message": msg, "ms": ms}
    if diagnostic:
        result["diagnostic"] = diagnostic
    return result
