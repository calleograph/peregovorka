from __future__ import annotations

import csv
import io
import json
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db, require_admin
from ..services.live import new_access, new_token
from ..models import AuditLog, GuestParticipant, Meeting, MeetingParticipant, Room, RoomAcl, RoomDeny, RoomGroup, RoomModerator
from ..services.livekit import list_present_identities
from ..security.passwords import hash_room_password
from ..services import audit as audit_svc
from ..services.room_icons import icon_out
from ..services import storage_encryption as se
from ..services.audit import write_audit
from ..services.rooms import slug_taken
from .schemas import AclEntryIn, RoomAdminOut, RoomCreateIn, RoomPatchIn

router = APIRouter(prefix="/admin", tags=["admin"])

_PATCHABLE = ("name", "description", "is_enabled", "max_participants", "transcription_enabled", "record_audio",
              "camera_allowed", "camera_quality", "screen_share_allowed", "text_retention_days", "audio_retention_days", "video_retention_days",
              "text_retention_custom", "audio_retention_custom", "video_retention_custom", "protocol_instructions", "history_access",
              "anonymize_mode", "llm_profile_id", "anonymize_profile", "mute_on_join", "mask_profanity", "idle_end_minutes", "welcome_message",
              "guest_access_enabled", "room_type", "auto_record", "board_allowed", "board_access", "encrypt_storage", "e2ee_mode", "group_id")


def _retention_fields(body) -> dict:
    out = {}
    for k in ("text", "audio", "video"):
        given = f"{k}_retention_days" in body.model_fields_set
        custom = getattr(body, f"{k}_retention_custom")
        custom = bool(custom) if custom is not None else given
        out[f"{k}_retention_custom"] = custom
        out[f"{k}_retention_days"] = getattr(body, f"{k}_retention_days") if custom else None
    return out


@router.get("/rooms/template")
async def room_template(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Списки выбора для формы новой комнаты (модели, телефония, видеозапись): форма создания та же, что и изменения."""
    from .room_manage import template_extra  # noqa: PLC0415

    return await template_extra(request, db)


async def _check_group(db: AsyncSession, group_id: uuid.UUID | None) -> None:
    if group_id is not None and await db.get(RoomGroup, group_id) is None:
        raise HTTPException(status_code=422, detail="Такой группы комнат нет")


def new_guest_token() -> str:
    return secrets.token_urlsafe(24)


def subject_rows(model, entries: list[AclEntryIn]) -> list:
    """Строки «группа или человек каталога» без повторов; DN групп и GUID сравниваются без учёта регистра."""
    seen: set[tuple[str, str]] = set()
    rows = []
    for e in entries:
        ref = e.subject_ref.strip().lower()
        if (e.subject_type, ref) not in seen:
            seen.add((e.subject_type, ref))
            rows.append(model(subject_type=e.subject_type, subject_ref=ref, display_name=e.display_name))
    return rows


def _acl_rows(entries: list[AclEntryIn]) -> list[RoomAcl]:
    return subject_rows(RoomAcl, entries)


def _mod_rows(entries: list[AclEntryIn]) -> list[RoomModerator]:
    return subject_rows(RoomModerator, entries)


def _deny_rows(entries: list[AclEntryIn]) -> list[RoomDeny]:
    return subject_rows(RoomDeny, entries)


def subjects_out(rows) -> list[dict]:
    return [{"subject_type": a.subject_type, "subject_ref": a.subject_ref, "display_name": a.display_name} for a in rows]


async def _out(db: AsyncSession, room: Room) -> RoomAdminOut:
    active = (await db.execute(select(Meeting.id).where(Meeting.room_id == room.id, Meeting.ended_at.is_(None)))).scalar_one_or_none()
    return RoomAdminOut(
        icon=icon_out(room), group_id=room.group_id,
        id=room.id, slug=room.slug, name=room.name, description=room.description, is_enabled=room.is_enabled,
        max_participants=room.max_participants, has_password=bool(room.password_hash),
        transcription_enabled=room.transcription_enabled, record_audio=room.record_audio,
        camera_allowed=room.camera_allowed, camera_quality=room.camera_quality, screen_share_allowed=room.screen_share_allowed,
        text_retention_days=room.text_retention_days, audio_retention_days=room.audio_retention_days, video_retention_days=room.video_retention_days,
        text_retention_custom=room.text_retention_custom, audio_retention_custom=room.audio_retention_custom, video_retention_custom=room.video_retention_custom,
        protocol_instructions=room.protocol_instructions, history_access=room.history_access,
        anonymize_mode=room.anonymize_mode, llm_profile_id=room.llm_profile_id, anonymize_profile=room.anonymize_profile,
        mute_on_join=room.mute_on_join, mask_profanity=room.mask_profanity, idle_end_minutes=room.idle_end_minutes, welcome_message=room.welcome_message,
        guest_access_enabled=room.guest_access_enabled, guest_token=room.guest_token,
        room_type=room.room_type, auto_record=room.auto_record, board_allowed=room.board_allowed, board_access=room.board_access, encrypt_storage=room.encrypt_storage, e2ee_mode=room.e2ee_mode,
        slug_history=list(room.slug_history or []), lifetime=room.lifetime, lifecycle=room.lifecycle, closed_at=room.closed_at, created_by_name=room.created_by_name,
        moderators=subjects_out(room.moderators), acl=subjects_out(room.acl), deny=subjects_out(room.deny),
        active_meeting_id=active,
    )


@router.get("/rooms", response_model=list[RoomAdminOut])
async def list_rooms(request: Request, include_closed: bool = False, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Список комнат. Закрытые временные (их сотни за год; материалы остаются в «Истории») показываются только по `include_closed`."""
    stmt = select(Room).order_by(Room.name)
    if not include_closed:
        stmt = stmt.where(Room.lifecycle != "closed")
    rooms = (await db.execute(stmt)).scalars().all()
    outs = [await _out(db, r) for r in rooms]
    for o in outs:
        if o.active_meeting_id:          # идущих встреч единицы: по одному запросу к LiveKit на каждую
            o.active_people, o.active_connections = await _presence(request, db, o.active_meeting_id)
    return outs


async def _presence(request: Request, db: AsyncSession, meeting_id: uuid.UUID) -> tuple[int, int | None]:
    """Люди во встрече (по сверке присутствия: несколько устройств одного человека — один участник) и технические подключения в LiveKit (без Egress и распознавания)."""
    people = (await db.execute(select(func.count()).select_from(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting_id, MeetingParticipant.left_at.is_(None)))).scalar_one() \
        + (await db.execute(select(func.count()).select_from(GuestParticipant).where(GuestParticipant.meeting_id == meeting_id, GuestParticipant.left_at.is_(None)))).scalar_one()
    meeting = await db.get(Meeting, meeting_id)
    present = await list_present_identities(request.app.state.settings, meeting.livekit_room) if meeting else None
    return people, (len(present) if present is not None else None)


@router.post("/rooms", response_model=RoomAdminOut, status_code=201)
async def create_room(body: RoomCreateIn, request: Request, su: SessionUser = Depends(require_admin),
                      db: AsyncSession = Depends(get_db)):
    settings = request.app.state.settings
    if await slug_taken(db, body.slug):
        raise HTTPException(status_code=409, detail="Адрес комнаты уже занят (текущим или прежним адресом другой комнаты)")
    await _check_group(db, body.group_id)
    room = Room(
        group_id=body.group_id,
        slug=body.slug, name=body.name, description=body.description, is_enabled=body.is_enabled,
        max_participants=body.max_participants,
        password_hash=hash_room_password(body.password) if body.password else None,
        transcription_enabled=body.transcription_enabled, record_audio=body.record_audio,
        camera_allowed=body.camera_allowed, camera_quality=body.camera_quality, screen_share_allowed=body.screen_share_allowed,
        # срок, переданный явно, — свой у комнаты; иначе комната наследует общий срок сервера (Администрирование → Общие → «Сроки хранения»)
        **_retention_fields(body),
        protocol_instructions=body.protocol_instructions, history_access=body.history_access,
        anonymize_mode=body.anonymize_mode, llm_profile_id=body.llm_profile_id, anonymize_profile=body.anonymize_profile or "",
        mute_on_join=body.mute_on_join, mask_profanity=body.mask_profanity, idle_end_minutes=body.idle_end_minutes, welcome_message=body.welcome_message,
        guest_access_enabled=body.guest_access_enabled, guest_token=new_guest_token() if body.guest_access_enabled else None,
        live_quality=(await request.app.state.settings_svc.get(db, "live")).default_quality,       # новая комната берёт качество эфира из настройки сервера, а не из столбца по умолчанию
        room_type=body.room_type, auto_record=body.auto_record, board_allowed=body.board_allowed, board_access=body.board_access, e2ee_mode=body.e2ee_mode,
        encrypt_storage=body.encrypt_storage or ("encrypt_storage" not in body.model_fields_set and bool((await request.app.state.settings_svc.get(db, "general")).encrypt_new_rooms)
                                                 and await se.ensure_ready(request.app)),
    )
    if room.encrypt_storage and not await se.ensure_ready(request.app):
        raise HTTPException(status_code=409, detail="Шифрование хранилища недоступно: не задан APP_MASTER_KEY или ключи не загружены.")
    if room.auto_record:
        room.record_audio = True  # автоматическая запись предполагает, что запись аудио разрешена
    if room.room_type == "presentation" and room.e2ee_mode == "off" and not room.encrypt_storage and (await request.app.state.settings_svc.get(db, "video")).enabled:
        room.video_mode = "auto"  # презентационная комната записывается автоматически, если администратор разрешил видеозапись (можно сменить в настройках комнаты)
    if room.room_type == "broadcast" and room.e2ee_mode == "off" and not room.encrypt_storage:
        room.live_enabled = True                       # трансляционная комната: трансляция включена по умолчанию (можно выключить в настройках комнаты → Трансляция)
        room.live_token, room.live_view_access, room.live_stream_access = new_token(), new_access(), new_access()
    room.acl = _acl_rows(body.acl)
    room.moderators = _mod_rows(body.moderators)
    room.deny = _deny_rows(body.deny)
    db.add(room)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Комната с таким техническим идентификатором уже существует") from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="room.create", target_type="room",
                      target_id=str(room.id), ip=client_ip(request),
                      details={"slug": room.slug, "name": room.name, "has_password": bool(body.password), "acl": len(room.acl)})
    await db.commit()
    await db.refresh(room)
    return await _out(db, room)


@router.get("/rooms/{room_id}", response_model=RoomAdminOut)
async def get_room(room_id: uuid.UUID, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    return await _out(db, room)


@router.patch("/rooms/{room_id}", response_model=RoomAdminOut)
async def patch_room(room_id: uuid.UUID, body: RoomPatchIn, request: Request, su: SessionUser = Depends(require_admin),
                     db: AsyncSession = Depends(get_db)):
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    fields = body.model_dump(exclude_unset=True)
    await _check_group(db, fields.get("group_id"))
    if fields.get("e2ee_mode") not in (None, "off") and room.sip_mode != "off":
        raise HTTPException(status_code=409, detail="Телефонные участники (SIP) не поддерживают сквозное шифрование: отключите телефонию в этой комнате или оставьте E2EE выключенным.")
    if fields.get("encrypt_storage") and not room.encrypt_storage and not await se.ensure_ready(request.app):
        raise HTTPException(status_code=409, detail="Шифрование хранилища недоступно: не задан APP_MASTER_KEY или ключи не загружены.")
    for k in ("text", "audio", "video"):          # передан срок без признака — значит, администратор задаёт комнате свой срок
        if f"{k}_retention_days" in fields and f"{k}_retention_custom" not in fields:
            fields[f"{k}_retention_custom"] = True
    for k in [k for k, v in fields.items() if k.endswith("_retention_custom") and v is None]:
        fields.pop(k)
    changed: dict = {}
    new_slug = fields.pop("slug", None)
    if new_slug and new_slug != room.slug:
        if await slug_taken(db, new_slug, except_id=room.id):
            raise HTTPException(status_code=409, detail="Адрес комнаты уже занят (текущим или прежним адресом другой комнаты)")
        # прежний адрес сохраняется: ссылка со старым адресом откроет комнату по новому. Гостевая ссылка от адреса не зависит.
        room.slug_history = [*([s for s in (room.slug_history or []) if s != new_slug]), room.slug][-50:]
        changed["slug"] = {"from": room.slug, "to": new_slug}
        room.slug = new_slug
    for name in _PATCHABLE:
        if name in fields and getattr(room, name) != fields[name]:
            changed[name] = {"from": str(getattr(room, name)) if isinstance(getattr(room, name), uuid.UUID) else getattr(room, name),
                             "to": str(fields[name]) if isinstance(fields[name], uuid.UUID) else fields[name]}
            setattr(room, name, fields[name])
    if room.auto_record and not room.record_audio:
        room.record_audio = True   # автоматическая запись предполагает, что запись аудио разрешена
        changed["record_audio"] = {"from": False, "to": True}
    if "guest_access_enabled" in changed:
        if room.guest_access_enabled and not room.guest_token:
            room.guest_token = new_guest_token()  # ссылка выпускается при первом включении; повторное включение возвращает прежнюю
        if not room.guest_access_enabled:
            await db.flush()
            changed["guests_disconnected"] = await request.app.state.meetings.kick_guests(db, room.id)
    if "password" in fields:
        pw = fields["password"]
        room.password_hash = hash_room_password(pw) if pw else None
        changed["password"] = "set" if pw else "cleared"  # значение пароля в аудит не попадает
    if body.acl is not None:
        room.acl.clear()
        await db.flush()
        room.acl.extend(_acl_rows(body.acl))
        changed["acl"] = [{"type": a.subject_type, "ref": a.subject_ref} for a in room.acl]
    if body.moderators is not None:
        room.moderators.clear()
        await db.flush()
        room.moderators.extend(_mod_rows(body.moderators))
        changed["moderators"] = [{"type": m.subject_type, "ref": m.subject_ref} for m in room.moderators]
    if body.deny is not None:
        room.deny.clear()
        await db.flush()
        room.deny.extend(_deny_rows(body.deny))
        changed["deny"] = [{"type": a.subject_type, "ref": a.subject_ref} for a in room.deny]
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="room.update", target_type="room",
                      target_id=str(room.id), ip=client_ip(request), details=changed)
    await db.commit()
    await db.refresh(room)
    return await _out(db, room)


@router.post("/rooms/{room_id}/guest-link/{action}", response_model=RoomAdminOut)
async def guest_link_action(room_id: uuid.UUID, action: str, request: Request, su: SessionUser = Depends(require_admin),
                            db: AsyncSession = Depends(get_db)):
    """`rotate` — выпустить новую гостевую ссылку (старая перестаёт работать); `revoke` — отозвать ссылку совсем (гостевой доступ выключается).
    В обоих случаях гости идущей встречи отключаются, сотрудники остаются."""
    if action not in ("rotate", "revoke"):
        raise HTTPException(status_code=404, detail="Неизвестное действие")
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    if action == "rotate":
        room.guest_token, room.guest_access_enabled = new_guest_token(), True
    else:
        room.guest_token, room.guest_access_enabled = None, False
    await db.flush()
    kicked = await request.app.state.meetings.kick_guests(db, room.id)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action=f"room.guest_link.{action}", target_type="room",
                      target_id=str(room.id), ip=client_ip(request), details={"room": room.slug, "guests_disconnected": kicked})
    await db.commit()
    await db.refresh(room)
    return await _out(db, room)


@router.delete("/rooms/{room_id}", status_code=204)
async def delete_room(room_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin),
                      db: AsyncSession = Depends(get_db)):
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    await remove_room(request, db, room, su)


async def remove_room(request: Request, db: AsyncSession, room: Room, su: SessionUser) -> None:
    """Удаление комнаты с её встречами, записями и файлами чата; права проверяет вызывающий (администратор или владелец группы)."""
    active = (await db.execute(select(Meeting.id).where(Meeting.room_id == room.id, Meeting.ended_at.is_(None)))).first()
    if active:
        raise HTTPException(status_code=409, detail="В комнате идёт встреча — сначала завершите её")
    # файлы встреч комнаты удаляются до строк базы (каскад удалил бы только строки, а файлы остались бы бесхозными локально и на SMB)
    from ..models import Recording  # noqa: PLC0415
    from .meetings import delete_recordings_or_defer  # noqa: PLC0415

    mids = list((await db.execute(select(Meeting.id).where(Meeting.room_id == room.id))).scalars())
    recs = (await db.execute(select(Recording).where(Recording.room_id == room.id))).scalars().all()
    left = await delete_recordings_or_defer(request, db, recs)
    if left:
        await db.commit()
        raise HTTPException(status_code=409, detail=f"Комната не удалена: {len(left)} файл(ов) записей не удалось удалить из внешнего хранилища ({left[0].delete_error}). "
                                                    "Удаление файлов повторяется автоматически; удалите комнату снова, когда записи будут удалены.")
    if mids:
        await request.app.state.chat_files.delete_for_meetings(db, mids)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="room.delete", target_type="room",
                      target_id=str(room.id), ip=client_ip(request), details={"slug": room.slug, "name": room.name, "recordings": len(recs)})
    await db.delete(room)
    await db.commit()


AUDIT_EXPORT_LIMIT = 100_000


def _day(v: str, end: bool) -> datetime | None:
    """«2026-10-17» или «2026-10-17T10:30» (UTC) → граница периода; для даты без времени конец периода — конец суток."""
    v = v.strip()
    if not v:
        return None
    try:
        if len(v) == 10:
            d = datetime.combine(date.fromisoformat(v), time.min, tzinfo=timezone.utc)
            return d + timedelta(days=1) if end else d
        d = datetime.fromisoformat(v)
    except ValueError:
        raise HTTPException(status_code=422, detail="Дата: ГГГГ-ММ-ДД или ГГГГ-ММ-ДДTЧЧ:ММ (UTC)") from None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _audit_filter(stmt, *, q: str, actor: str, action: str, result: str, actor_type: str, object_type: str, ip: str, request_id: str, since: str, until: str):
    def like(col, v):
        esc = v.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return func.lower(col).like(f"%{esc}%", escape="\\")
    if actor.strip():
        stmt = stmt.where(like(AuditLog.actor_name, actor.strip()))
    if action.strip():
        stmt = stmt.where(like(AuditLog.action, action.strip()))
    if result in audit_svc.RESULTS:
        stmt = stmt.where(AuditLog.result == result)
    if actor_type in audit_svc.ACTOR_TYPES:
        stmt = stmt.where(AuditLog.actor_type == actor_type)
    if object_type.strip():
        stmt = stmt.where(AuditLog.target_type == object_type.strip())
    if ip.strip():
        stmt = stmt.where(like(func.coalesce(AuditLog.ip, ""), ip.strip()))
    if request_id.strip():
        stmt = stmt.where(AuditLog.request_id == request_id.strip())
    if (a := _day(since, False)) is not None:
        stmt = stmt.where(AuditLog.at >= a)
    if (b := _day(until, True)) is not None:
        stmt = stmt.where(AuditLog.at < b)
    if q.strip():
        stmt = stmt.where(or_(like(AuditLog.actor_name, q.strip()), like(AuditLog.action, q.strip()), like(AuditLog.target_id, q.strip()),
                              like(func.coalesce(AuditLog.ip, ""), q.strip()), like(func.coalesce(AuditLog.request_id, ""), q.strip())))
    return stmt


def _audit_row(r: AuditLog) -> dict:
    return {"id": r.id, "at": r.at, "actor": r.actor_name, "actor_id": str(r.actor_user_id) if r.actor_user_id else None, "actor_type": r.actor_type,
            "action": r.action, "target_type": r.target_type, "target_id": r.target_id, "details": r.details, "request_id": r.request_id, "ip": r.ip,
            "user_agent": r.user_agent, "session_id": r.session_id, "result": r.result, "signed": r.sig is not None}


@router.get("/audit")
async def audit_log(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), q: str = Query("", max_length=100),
                    actor: str = Query("", max_length=100), action: str = Query("", max_length=80), result: str = Query("", max_length=12),
                    actor_type: str = Query("", max_length=12), object_type: str = Query("", max_length=40), ip: str = Query("", max_length=64),
                    request_id: str = Query("", max_length=64), since: str = Query("", max_length=32), until: str = Query("", max_length=32),
                    su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Журнал аудита: от новых к старым; фильтры по исполнителю, действию, результату, типу исполнителя и объекта, IP, запросу, периоду и тексту."""
    stmt = _audit_filter(select(AuditLog), q=q, actor=actor, action=action, result=result, actor_type=actor_type, object_type=object_type, ip=ip,
                         request_id=request_id, since=since, until=until).order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    return [_audit_row(r) for r in (await db.execute(stmt)).scalars().all()]


_CSV_COLUMNS = ("timestamp", "event_type", "actor_id", "actor_type", "actor_name", "source_ip", "user_agent", "session_id", "object_type", "object_id", "result", "request_id", "details")


def _csv_cell(v) -> str:
    t = "" if v is None else str(v)
    return "'" + t if t[:1] in ("=", "+", "-", "@", "\t", "\r") else t        # ячейка не должна исполняться как формула в Excel


@router.get("/audit/export")
async def audit_export(request: Request, format: str = Query("csv", pattern="^(csv|json)$"), q: str = Query("", max_length=100), actor: str = Query("", max_length=100),
                       action: str = Query("", max_length=80), result: str = Query("", max_length=12), actor_type: str = Query("", max_length=12),
                       object_type: str = Query("", max_length=40), ip: str = Query("", max_length=64), request_id: str = Query("", max_length=64),
                       since: str = Query("", max_length=32), until: str = Query("", max_length=32),
                       su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Выгрузка журнала (CSV или JSON) по тем же фильтрам, не более 100 000 записей, время в UTC. Сама выгрузка записывается в аудит."""
    stmt = _audit_filter(select(AuditLog), q=q, actor=actor, action=action, result=result, actor_type=actor_type, object_type=object_type, ip=ip,
                         request_id=request_id, since=since, until=until).order_by(AuditLog.id.desc()).limit(AUDIT_EXPORT_LIMIT)
    rows = (await db.execute(stmt)).scalars().all()
    flt = {k: v for k, v in dict(q=q, actor=actor, action=action, result=result, actor_type=actor_type, object_type=object_type, ip=ip, request_id=request_id,
                                  since=since, until=until).items() if v}
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="audit.export", target_type="audit", target_id="log",
                      ip=client_ip(request), details={"format": format, "rows": len(rows), "filters": flt, "truncated": len(rows) >= AUDIT_EXPORT_LIMIT})
    await db.commit()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    if format == "json":
        body = json.dumps([{**_audit_row(r), "at": r.at.isoformat()} for r in rows], ensure_ascii=False, indent=1, default=str)
        return Response(body.encode("utf-8"), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="audit-{stamp}.json"', "Cache-Control": "no-store"})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_CSV_COLUMNS)
    for r in rows:
        w.writerow([_csv_cell(x) for x in (r.at.isoformat(), r.action, r.actor_user_id, r.actor_type, r.actor_name, r.ip, r.user_agent, r.session_id, r.target_type,
                                           r.target_id, r.result, r.request_id, json.dumps(r.details or {}, ensure_ascii=False, sort_keys=True))])
    return Response(("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="audit-{stamp}.csv"', "Cache-Control": "no-store"})


@router.get("/audit/verify")
async def audit_verify(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Контроль целостности журнала: подпись каждой записи и непрерывность нумерации. Запуск проверки записывается в аудит."""
    out = await audit_svc.verify(db)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="audit.verify", target_type="audit", target_id="log", ip=client_ip(request),
                      result="success" if out.get("intact", False) or not out["signed"] else "failure",
                      details={"checked": out["checked"], "bad": len(out["bad"]), "gaps": len(out["gaps"]), "unsigned": out.get("unsigned", 0)})
    await db.commit()
    return out