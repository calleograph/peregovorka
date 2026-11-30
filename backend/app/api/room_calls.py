"""Звонок сотруднику из активной встречи и ответы на личном канале."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, get_db, require_user
from ..auth.throttle import within_limit
from ..models import MEETING_LITE, Meeting, MeetingParticipant, User
from ..services import outlook, room_calls as calls
from ..services.rooms import acl_allows
from .chats import _people, _resolve_user

router = APIRouter(tags=["room-calls"])


def _fail(exc: calls.CallError) -> None:
    raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from None


async def _limit(request: Request, name: str, uid, limit: int) -> None:
    if not await within_limit(request.app.state.redis, f"rl:room-call:{name}:{uid}", limit, 60):
        raise calls.CallError("rate", "Слишком много запросов. Повторите через минуту.", 429)


async def _present_in(db: AsyncSession, uid, mid: uuid.UUID | None = None) -> set[uuid.UUID]:
    stmt = select(MeetingParticipant.meeting_id).join(Meeting, Meeting.id == MeetingParticipant.meeting_id).where(
        MeetingParticipant.user_id == uid, Meeting.ended_at.is_(None), MeetingParticipant.connected_at.is_not(None),
        MeetingParticipant.left_at.is_(None), MeetingParticipant.removed_at.is_(None),
    )
    if mid is not None:
        stmt = stmt.where(MeetingParticipant.meeting_id == mid)
    return set(await db.scalars(stmt))


async def _active(db: AsyncSession, mid: uuid.UUID, caller: SessionUser | None = None) -> Meeting:
    meeting = await db.get(Meeting, mid, options=MEETING_LITE)
    if meeting is None or (caller is not None and not _room_allows(meeting, caller)):
        raise calls.CallError("meeting_not_found", "Встреча не найдена или недоступна.", 404)
    if meeting.ended_at is not None:
        raise calls.CallError("meeting_ended", "Встреча уже завершена.", 410)
    return meeting


def _room_allows(meeting: Meeting, su: SessionUser) -> bool:
    room = meeting.room
    return room.is_enabled and room.lifecycle != "closed" and not outlook.is_too_early(room) and acl_allows(room, su)


async def _caller_meeting(db: AsyncSession, mid: uuid.UUID, su: SessionUser) -> Meeting:
    meeting = await _active(db, mid, caller=su)
    if not await _present_in(db, su.user_id, mid):
        raise calls.CallError("not_present", "Сначала подключитесь к этой встрече.", 403)
    return meeting


async def _can_enter(request: Request, db: AsyncSession, meeting: Meeting, user_id: uuid.UUID) -> None:
    service = request.app.state.meetings
    if await service.kicked(meeting.room_id, user_id) or await service.was_removed(db, meeting.id, user_id):
        raise calls.CallError("room_forbidden", "У сотрудника нет доступа к этой встрече.", 403)


async def _require_free(db: AsyncSession, uid: uuid.UUID, mid: uuid.UUID) -> None:
    active = await _present_in(db, uid)
    if mid in active:
        raise calls.CallError("already_in_meeting", "Сотрудник уже в этой встрече.")
    if active:
        raise calls.CallError("recipient_busy", "Сотрудник сейчас в другой встрече.")


@router.get("/meetings/{mid}/calls/people")
async def people(mid: uuid.UUID, request: Request, q: str = Query("", max_length=100),
                 su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    try:
        await _limit(request, "search", su.user_id, 30)
        await _caller_meeting(db, mid, su)
        return await _people(request, db, su, q, include_groups=False)
    except calls.CallError as exc:
        _fail(exc)


@router.post("/meetings/{mid}/calls", status_code=201)
async def start(mid: uuid.UUID, request: Request, body: dict = Body(...),
                su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    try:
        await _limit(request, "start", su.user_id, 8)
        meeting = await _caller_meeting(db, mid, su)
        uid = await _resolve_user(request, db, body)
        recipient = await db.get(User, uid)
        if uid == su.user_id:
            raise calls.CallError("self_call", "Нельзя позвонить самому себе.", 422)
        if recipient is None or not recipient.is_active:
            raise calls.CallError("recipient_unavailable", "Сотрудник сейчас недоступен.")
        sessions = await request.app.state.sessions.active_for_user(str(uid))
        actors = [SessionUser.from_session("", s) for s in sessions if not (s.must_change or s.must_totp)]
        if not actors:
            raise calls.CallError("recipient_unavailable", "Сотрудник сейчас недоступен.")
        if not any(_room_allows(meeting, actor) for actor in actors):
            raise calls.CallError("room_forbidden", "У сотрудника нет доступа к этой встрече.", 403)
        await _can_enter(request, db, meeting, uid)
        await _require_free(db, uid, mid)
        await _limit(request, "recipient", uid, 5)
        return calls.view(await calls.start(request.app.state.redis, meeting_id=mid, room_name=meeting.room.name, caller_id=su.user_id,
                                            caller_name=su.display_name, recipient_id=uid, recipient_name=recipient.display_name))
    except calls.CallError as exc:
        _fail(exc)


@router.get("/calls")
async def incoming(request: Request, su: SessionUser = Depends(require_user)):
    return {"items": [calls.view(c) for c in await calls.incoming(request.app.state.redis, su.user_id)]}


@router.get("/calls/{call_id}")
async def status(call_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user)):
    try:
        return calls.view(await calls.get(request.app.state.redis, call_id, su.user_id))
    except calls.CallError as exc:
        _fail(exc)


@router.post("/calls/{call_id}/accept")
async def accept(call_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    redis = request.app.state.redis
    try:
        call = await calls.get(redis, call_id, su.user_id)
        if call["recipient_id"] != str(su.user_id):
            raise calls.CallError("call_not_found", "Звонок не найден.", 404)
        if call["status"] == "expired":
            raise calls.CallError("call_expired", "Время ответа на звонок истекло.", 410)
        if call["status"] not in ("pending", "accepted"):
            raise calls.CallError("call_closed", "Звонок уже завершён.")
        meeting = await _active(db, uuid.UUID(call["meeting_id"]))
        if not _room_allows(meeting, su):
            raise calls.CallError("room_forbidden", "У вас нет доступа к этой встрече.", 403)
        await _can_enter(request, db, meeting, su.user_id)
        if call["status"] == "pending":
            if not await _present_in(db, uuid.UUID(call["caller_id"]), meeting.id):
                raise calls.CallError("caller_left", "Звонивший уже вышел из встречи.", 410)
            await _require_free(db, su.user_id, meeting.id)
        call = await calls.finish(redis, call_id, su.user_id, "accepted")
        return {**calls.view(call), "join_url": f"/rooms/{meeting.room.slug}"}
    except calls.CallError as exc:
        _fail(exc)


@router.post("/calls/{call_id}/decline")
async def decline(call_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user)):
    try:
        return calls.view(await calls.finish(request.app.state.redis, call_id, su.user_id, "declined"))
    except calls.CallError as exc:
        _fail(exc)


@router.post("/calls/{call_id}/cancel")
async def cancel(call_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user)):
    try:
        return calls.view(await calls.finish(request.app.state.redis, call_id, su.user_id, "cancelled"))
    except calls.CallError as exc:
        _fail(exc)
