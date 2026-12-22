from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.devices import device_kind
from ..services.selfaddr import livekit_url
from ..services import asr_state
from ..auth.deps import SessionUser, client_ip, get_db, require_user
from ..models import Broadcast, Meeting, MeetingParticipant, Room, utcnow
from ..services import roles, temp_rooms, timings, upcoming
from ..services import captcha
from ..services.room_icons import icon_out
from ..services import e2ee as e2ee_svc
from ..services.audit import audit_now, write_audit
from ..services.journal import parse_client
from ..services.meetings import JoinError
from ..services.rooms import NO_ACCESS, accessible_room_views, acl_allows, find_by_ref
from .clientcfg import build_client_config
from .schemas import ActiveMeetingOut, E2EEOut, JoinIn, JoinOut, RoomOut

router = APIRouter(prefix="/rooms", tags=["rooms"])


async def room_out(db: AsyncSession, room: Room, active: Meeting | None = None, participants: int = 0, su: SessionUser | None = None, live: tuple[bool, int] = (False, 0)) -> RoomOut:
    manage = bool(su and roles.can_manage_room(room, su))
    return RoomOut(
        can_manage=manage, group_id=room.group_id, mute_on_join=room.mute_on_join, guest_token=room.guest_token if (manage and room.guest_access_enabled and room.guest_token) else None,
        id=room.id, slug=room.slug, name=room.name, description=room.description,
        max_participants=room.max_participants, has_password=bool(room.password_hash),
        transcription_enabled=room.transcription_enabled, record_audio=room.record_audio,
        camera_allowed=room.camera_allowed, screen_share_allowed=room.screen_share_allowed,
        board_allowed=room.board_allowed, board_access=room.board_access, room_type=room.room_type, auto_record=room.auto_record, encrypt_storage=room.encrypt_storage, e2ee_mode=room.e2ee_mode,
        lifetime=room.lifetime, lifecycle=room.lifecycle, auto_close_at=room.auto_close_at, created_by_name=room.created_by_name,
        active_meeting=ActiveMeetingOut(id=active.id, started_at=active.started_at, participants=participants) if active else None,
        icon=icon_out(room), live_enabled=room.live_enabled, live=live[0], live_viewers=live[1],
    )


@router.get("", response_model=list[RoomOut])
async def list_rooms(request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    rooms = await accessible_room_views(db, su)
    if not rooms:
        return []
    active = {m.room_id: m for m in (await db.execute(       # только нужные поля: объект встречи тянул бы всех её участников
        select(Meeting.id, Meeting.room_id, Meeting.started_at).where(Meeting.room_id.in_([r.id for r in rooms]), Meeting.ended_at.is_(None)))).all()}
    counts: dict[uuid.UUID, int] = {}
    if active:
        rows = await db.execute(
            select(MeetingParticipant.meeting_id, func.count(func.distinct(MeetingParticipant.user_id)))
            .where(MeetingParticipant.meeting_id.in_([m.id for m in active.values()]), MeetingParticipant.left_at.is_(None))
            .group_by(MeetingParticipant.meeting_id))
        counts = {mid: n for mid, n in rows}
    live_ids = {rid for (rid,) in (await db.execute(select(Broadcast.room_id).where(Broadcast.room_id.in_([r.id for r in rooms]), Broadcast.status.in_(("starting", "live"))))).all()} if any(r.live_enabled for r in rooms) else set()
    lv = request.app.state.live
    return [await room_out(db, r, active.get(r.id), counts.get(active[r.id].id, 0) if r.id in active else 0, su,
                           (r.id in live_ids, await lv.viewers(r.id) if r.id in live_ids else 0)) for r in rooms]


@router.get("/upcoming")
async def upcoming_meetings(request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """«Предстоящие встречи»: запланированные конференции из календаря и временные комнаты, о которых человеку можно знать (services.upcoming).
    Время сервера — для обратного отсчёта в браузере без частых запросов."""
    now = utcnow()
    s = request.app.state.settings_svc
    ol_cfg = await s.get(db, "outlook")
    temp_guests = bool((await s.get(db, "general")).temp_room_allow_guest_link)
    return {"server_time": now, "items": await upcoming.upcoming(db, su, now, outlook_guests=bool(ol_cfg.enabled and ol_cfg.guest_links), temp_guests=temp_guests)}


@router.get("/{room_id}/invitees")
async def meeting_invitees(room_id: uuid.UUID, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Полный список приглашённых встречи: организатору, руководителям, администратору и приглашённым; адреса почты — только первым трём."""
    try:
        items = await upcoming.invitees(db, su, room_id)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Список приглашённых видят организатор, руководители встречи и сами приглашённые") from None
    if items is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена или недоступна")
    return {"items": items}


@router.get("/resolve/{ref}")
async def resolve_room(ref: str, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Комната по ссылке из адресной строки: технический идентификатор (адрес), прежний адрес или UUID из старых ссылок. `canonical=false` —
    клиент заменяет адрес в строке браузера на нынешний. Несуществующая и выключенная комнаты неразличимы; закрытой для человека — 403 с общей фразой."""
    room, canonical = await find_by_ref(db, ref)
    if room is None or not room.is_enabled:
        raise HTTPException(status_code=404, detail="Комната не найдена или недоступна")
    if not acl_allows(room, su):
        raise HTTPException(status_code=403, detail=NO_ACCESS)
    active = (await db.execute(select(Meeting.id, Meeting.started_at).where(Meeting.room_id == room.id, Meeting.ended_at.is_(None)))).first()
    people = 0
    if active is not None:
        people = (await db.execute(select(func.count(func.distinct(MeetingParticipant.user_id))).where(
            MeetingParticipant.meeting_id == active.id, MeetingParticipant.left_at.is_(None)))).scalar_one()
    info = (await room_out(db, room, active, people, su)).model_dump(mode="json")      # для страницы «перед входом»: описание, возможности, кто уже в комнате
    # страница зрителя для сотрудника, открывшего трансляционную комнату («Зритель»): тот же адрес, что у внешних зрителей, пароль зрителя действует и для него
    watch = f"/live/{room.live_token}" if room.live_enabled and room.live_own_hls and room.live_token else None
    return {"id": str(room.id), "slug": room.slug, "name": room.name, "canonical": canonical, "lifetime": room.lifetime, "lifecycle": room.lifecycle, "room": info, "live_watch": watch}


@router.get("/temporary/policy")
async def temporary_policy(request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Можно ли пользователю создать временную переговорку и сколько у него осталось (для кнопки в списке комнат)."""
    cfg = await request.app.state.settings_svc.get(db, "general")
    return await temp_rooms.policy(db, cfg, su)


@router.post("/temporary", response_model=RoomOut, status_code=201)
async def create_temporary_room(request: Request, body: dict = Body(...), su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """«Временная переговорка»: только обычный авторизованный пользователь (гость по ссылке сюда не попадает — у него нет сессии).
    Создатель становится руководителем; остальные параметры — значения по умолчанию. Комната живёт, пока идёт встреча, и закрывается сама."""
    await captcha.guard(request, "temp_room")
    cfg = await request.app.state.settings_svc.get(db, "general")
    try:
        room = await temp_rooms.create(db, su, str(body.get("name") or ""), cfg, default_text_days=request.app.state.settings.default_text_retention_days,
                                       default_audio_days=request.app.state.settings.default_audio_retention_days)
    except temp_rooms.TempRoomError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="room.create_temporary", target_type="room",
                      target_id=str(room.id), ip=client_ip(request), details={"slug": room.slug, "name": room.name})
    await db.commit()
    request.app.state.journal.emit("room", "temporary_created", user=su.sam_account_name, room=room.name, ip=client_ip(request),
                                   client=parse_client(request.headers.get("user-agent")), data={"slug": room.slug})
    return await room_out(db, room)


async def _e2ee_out(request: Request, meeting_id):
    info = await e2ee_svc.get(request.app.state.redis, meeting_id)
    return E2EEOut(key=info["key"], mode=info["mode"]) if info else None


@router.post("/{room_id}/join", response_model=JoinOut)
async def join_room(room_id: uuid.UUID, body: JoinIn, request: Request,
                    su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    started = time.monotonic()
    try:
        result = await request.app.state.meetings.join(db, room_id, su, body.password, client_id=request.headers.get("x-client-id", ""),
                                                       device_kind=device_kind(request.headers.get("user-agent")), expected_meeting_id=body.expected_meeting_id)
    except JoinError as exc:
        await audit_now(request.app, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.join_denied", target_type="room", target_id=str(room_id),
                        ip=client_ip(request), result="denied", details={"code": exc.code})
        request.app.state.journal.emit("room", "join_denied", level="warn", user=su.sam_account_name, ip=client_ip(request),
                                       client=parse_client(request.headers.get("user-agent")), message=exc.message, data={"code": exc.code})
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}, headers=headers) from None
    settings = request.app.state.settings
    screen = await request.app.state.settings_svc.get(db, "screen")
    asr_ready = False
    try:  # готовность ASR только сообщается клиенту; вход в комнату её не ждёт
        hb = await request.app.state.bridge.heartbeat()
        asr_ready = asr_state.transcription_ready(hb)
        await timings.record(request.app.state.redis, "join_backend_ms", (time.monotonic() - started) * 1000)
    except Exception:  # noqa: BLE001
        pass
    await audit_now(request.app, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.join", target_type="meeting", target_id=str(result.meeting.id),
                    ip=client_ip(request), details={"room": result.room.name, "privileged": bool(result.privileged)})
    request.app.state.journal.emit("room", "join", user=su.sam_account_name, room=result.room.name, meeting_id=str(result.meeting.id),
                                   ip=client_ip(request), client=parse_client(request.headers.get("user-agent")),
                                   data={"api_ms": int((time.monotonic() - started) * 1000), "asr_ready": asr_ready})
    return JoinOut(
        meeting_id=result.meeting.id, room=await room_out(db, result.room, result.meeting, 0),
        livekit_url=livekit_url(settings, request.headers), livekit_room=result.meeting.livekit_room,
        token=result.token, identity=result.identity, recording=result.meeting.record_audio, transcription=result.meeting.transcription_enabled,
        asr_ready=asr_ready, client=build_client_config(result.room, screen, result, su=su, idle_end=(await request.app.state.settings_svc.get(db, "general")).idle_end_mode),
        e2ee=await _e2ee_out(request, result.meeting.id), started_at=result.meeting.started_at,
    )
