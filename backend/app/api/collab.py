"""Чат комнаты и общая доска встречи (схемы draw.io).

И то и другое привязано к ВСТРЕЧЕ (а не к комнате: в комнате встреч много) и хранится вместе с её материалами.
Доступ — по тем же правилам, что к стенограмме (services/access.py); гость видит и пишет только в идущей встрече, к которой привязана его сессия.

Доска: редактор — draw.io (в браузере), здесь только обмен. Правки идут как diffSync-патчи draw.io: backend присваивает им сквозной номер
`seq` (Redis INCR — одинаков для всех экземпляров backend), рассылает через Redis pub/sub → WebSocket и хранит хвост патчей для опоздавших;
полный XML (чтобы схему можно было открыть и продолжить редактировать) сохраняется снимками, которые присылают участники после паузы в правках.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db
from ..auth.guests import Actor, require_actor
from ..models import MEETING_LITE, ChatAttachment, GuestParticipant, Meeting, MeetingChatMessage, MeetingChatReaction, MeetingParticipant, MeetingWhiteboard, User, utcnow
from ..services.chats import REACTIONS
from sqlalchemy.exc import IntegrityError
from ..services import events, rec_scene, roles, whiteboard as wb
from ..services.audit import audit_now, write_audit
from ..services.livekit import guest_identity, parse_guest_identity, parse_user_identity, user_identity
from ..services.meetings import JoinError
from ..services.materials import chat_files_map, render_chat
from ..services.access import can_access_meeting_actor
from ..services.chat_files import INLINE_IMAGES, REJECT_TEXT, AttachmentError, attachment_out, verify_upload

router = APIRouter(prefix="/meetings", tags=["collab"])

CHAT_MAX_CHARS = 4000
CHAT_RATE = (15, 10)            # сообщений / секунд на одного участника
PATCH_RATE = (200, 10)          # патчей доски / секунд
SNAPSHOT_RATE = (6, 10)         # снимков доски / секунд
PATCH_TAIL = 400                # сколько последних патчей хранить для опоздавших
BOARD_TTL = 12 * 3600

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")  # управляющие и «разворот текста»; \n и \t остаются


async def _meeting_for_actor(request: Request, db: AsyncSession, meeting_id: uuid.UUID, actor: Actor, *, write: bool = False) -> Meeting:
    meeting = await db.get(Meeting, meeting_id, options=MEETING_LITE)   # участники здесь не нужны: чат и события идут часто
    if meeting is None or not await can_access_meeting_actor(db, request.app.state.redis, meeting, actor):
        raise HTTPException(status_code=404, detail="Встреча не найдена или доступ закрыт")
    if write and meeting.ended_at is not None:
        raise HTTPException(status_code=409, detail="Встреча уже завершена")
    return meeting


async def _rate(request: Request, kind: str, actor: Actor, meeting_id: uuid.UUID, limit_window: tuple[int, int]) -> None:
    limit, window = limit_window
    key = f"rl:{kind}:{meeting_id}:{actor.id}"
    redis = request.app.state.redis
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, window)
    if n > limit:
        raise HTTPException(status_code=429, detail="Слишком часто. Подождите немного.", headers={"Retry-After": str(window)})


TYPING_RATE = (14, 10)        # событий «печатает» / секунд на одного участника (клиент шлёт не чаще раза в 3 с)
HAND_RATE = (12, 10)
HAND_EVENT_QUEUE_MAX = 40       # до такого размера очередь рук рассылается целиком; больше — только изменение
HAND_TTL = 3 * 24 * 3600


def _hand_key(meeting_id: uuid.UUID) -> str:
    return f"hands:{meeting_id}"


def _identity_of(actor: Actor) -> str:
    return guest_identity(actor.id) if actor.is_guest else user_identity(actor.id)


# ------------------------------------------------------------------------------------------------ «печатает…»
@router.post("/{meeting_id}/chat/typing", status_code=204)
async def chat_typing(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(default_factory=dict), actor: Actor = Depends(require_actor),
                      db: AsyncSession = Depends(get_db)):
    """Признак «участник печатает». Ничего не хранится: событие уходит подписчикам встречи и забывается (клиент гасит индикатор сам через несколько секунд)."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    await _rate(request, "typing", actor, meeting_id, TYPING_RATE)
    if roles.is_presentation(meeting.room):
        return              # в презентации «печатает…» никому не рассылается: при сотнях зрителей это шум и лишняя нагрузка на каждый клик
    await events.publish(request.app.state.redis, meeting_id, {"type": "chat_typing", "id": str(actor.id), "name": actor.label, "typing": bool(body.get("typing", True))})


# ------------------------------------------------------------------------------------------------ «поднять руку»
async def _hands(request: Request, meeting_id: uuid.UUID) -> list[dict]:
    raw = await request.app.state.redis.hgetall(_hand_key(meeting_id))
    out = []
    for ident, val in raw.items():
        try:
            d = json.loads(val)
            out.append({"identity": ident, "name": str(d.get("name") or ""), "at": float(d.get("at") or 0)})
        except (ValueError, TypeError):
            continue
    return sorted(out, key=lambda h: h["at"])           # очередь по времени: кто поднял раньше — выше


@router.get("/{meeting_id}/hands")
async def hands_list(meeting_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    await _meeting_for_actor(request, db, meeting_id, actor)
    return {"hands": await _hands(request, meeting_id)}


@router.post("/{meeting_id}/mic-owner", status_code=204)
async def mic_owner(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Один микрофон на человека: пользователь включил микрофон на устройстве `identity` — его ДРУГИЕ устройства в этой встрече выключат свои микрофоны
    (событие mic_owner; каждое устройство решает само). Так нет акустической петли между телефоном и компьютером рядом и двойной стенограммы. Подключение
    нескольких устройств не ограничивается; чужими устройствами управлять нельзя — identity должна принадлежать вызывающему."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    if meeting.ended_at is not None or actor.is_guest:
        raise HTTPException(status_code=409, detail="Встреча завершена или вход гостевой")
    identity = str(body.get("identity") or "")
    if parse_user_identity(identity) != actor.user.user_id:
        raise HTTPException(status_code=403, detail="Это не ваше устройство")
    await _rate(request, "mic", actor, meeting_id, HAND_RATE)
    await events.publish(request.app.state.redis, meeting_id, {"type": "mic_owner", "user_id": str(actor.user.user_id), "identity": identity})


@router.post("/{meeting_id}/hand")
async def hand_set(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Поднять/опустить руку. `raised` — состояние; `identity` (только руководитель) — опустить руку другому участнику. Состояние хранится до конца встречи."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    if meeting.ended_at is not None:
        raise HTTPException(status_code=409, detail="Встреча завершена")
    raised = body.get("raised")
    if not isinstance(raised, bool):
        raise HTTPException(status_code=422, detail="raised: true | false")
    await _rate(request, "hand", actor, meeting_id, HAND_RATE)
    redis = request.app.state.redis
    target = str(body.get("identity") or "").strip()
    by_leader = False
    if target and target != _identity_of(actor):
        if actor.is_guest or not roles.can_manage_room(meeting.room, actor.user) or raised:
            raise HTTPException(status_code=403, detail="Опустить руку другому участнику может руководитель комнаты")
        by_leader = True
        name = ""
    else:
        target, name = _identity_of(actor), actor.label
    key = _hand_key(meeting_id)
    if raised:
        if not await redis.hexists(key, target):          # повторное нажатие не сдвигает очередь
            await redis.hset(key, target, json.dumps({"name": name, "at": utcnow().timestamp()}, ensure_ascii=False))
            await redis.expire(key, HAND_TTL)
            changed = True
        else:
            changed = False
    else:
        cur = await redis.hget(key, target)
        if cur and by_leader:
            try:
                name = str(json.loads(cur).get("name") or "")
            except ValueError:
                name = ""
        changed = bool(await redis.hdel(key, target))
    queue = await _hands(request, meeting_id)
    if changed:
        # Всем подписчикам уходит событие ограниченного размера: при сотне поднятых рук полная очередь в каждом сообщении
        # (× тысячи получателей) — десятки мегабайт. Для малых очередей — как раньше (`queue`), для больших — изменение (`at`, `total`):
        # клиент применяет его к своему списку, а после обрыва связи перечитывает очередь целиком.
        event = {"type": "hand_changed", "identity": target, "name": name, "raised": raised, "by_leader": by_leader, "total": len(queue)}
        if raised:
            event["at"] = next((h["at"] for h in queue if h["identity"] == target), 0.0)
        event["queue"] = queue if len(queue) <= HAND_EVENT_QUEUE_MAX else None
        await events.publish(redis, meeting_id, event)
    return {"raised": raised, "queue": queue}


@router.post("/{meeting_id}/permissions/refresh")
async def permissions_refresh(meeting_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Заново определить МОИ права публикации в звонке по текущему состоянию встречи (после переподключения: токен зрителя презентации прав не даёт, слово
    расширяет их у подключённого участника). Права вычисляет сервер, клиент ничего не указывает."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    await _rate(request, "perm", actor, meeting_id, (12, 60))
    try:
        return await request.app.state.meetings.refresh_rights(db, meeting, _identity_of(actor), "guest" if actor.is_guest else "user")
    except JoinError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from None


# ------------------------------------------------------------------------------------------------ карточка участника
@router.get("/{meeting_id}/participants/{identity}/card")
async def participant_card(meeting_id: uuid.UUID, identity: str, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Карточка участника этой встречи. Состав полей ограничен белым списком; гостю и о госте — только имя. Чужого человека (не участника встречи) не показывает."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor)
    uid = parse_user_identity(identity)
    guest = identity.startswith("g-")
    if uid is None:
        name = ""
        if guest:
            gid = parse_guest_identity(identity)
            g = await db.get(GuestParticipant, gid) if gid else None
            if g is not None and g.meeting_id == meeting.id:
                name = g.display_name
        if not name:
            raise HTTPException(status_code=404, detail="Участник не найден")
        return {"identity": identity, "name": name, "guest": True, "card": "minimal"}
    member = (await db.execute(select(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting.id, MeetingParticipant.user_id == uid))).scalars().first()
    u = await db.get(User, uid)
    if member is None or u is None:
        raise HTTPException(status_code=404, detail="Участник не найден")
    if actor.is_guest:
        return {"identity": identity, "name": u.display_name, "guest": False, "card": "minimal"}
    cfg = await request.app.state.settings_svc.get(db, "general")
    out = {"identity": identity, "name": u.display_name, "guest": False, "card": "full", "title": u.title, "department": u.department,
           "avatar_url": f"/api/v1/users/{u.id}/avatar?v={int(u.avatar_updated_at.timestamp())}" if u.avatar_mime and u.avatar_updated_at else None,
           "email": u.email if cfg.card_show_email else None, "phone": u.phone if cfg.card_show_phone else None,    # type: ignore[attr-defined]
           "login": u.sam_account_name if actor.user and actor.user.is_admin else None}
    return out


# ------------------------------------------------------------------------------------------------ чат
def chat_out(m: MeetingChatMessage, atts: list[ChatAttachment] | None = None, reactions: list[dict] | None = None) -> dict:
    return {"id": m.id, "meeting_id": str(m.meeting_id), "created_at": m.created_at.isoformat(), "author_type": m.author_type,
            "author_id": str(m.user_id or m.guest_id) if (m.user_id or m.guest_id) else None, "author_name": m.author_name, "text": m.text,
            "attachments": [attachment_out(a) for a in (atts or [])], "reactions": reactions or []}


async def reactions_by_message(db: AsyncSession, message_ids: list[int]) -> dict[int, list[dict]]:
    """Реакции чата встречи по сообщениям: значок, число, кто поставил (до 50 участников — для подсказки). Идентификаторы — сотрудника или гостя."""
    out: dict[int, dict[str, dict]] = {}
    if message_ids:
        rows = (await db.execute(select(MeetingChatReaction).where(MeetingChatReaction.message_id.in_(message_ids)).order_by(MeetingChatReaction.id))).scalars().all()
        for r in rows:
            e = out.setdefault(r.message_id, {}).setdefault(r.emoji, {"emoji": r.emoji, "count": 0, "user_ids": [], "names": []})
            e["count"] += 1
            if len(e["user_ids"]) < 50:
                e["user_ids"].append(str(r.actor_id))
                e["names"].append(r.actor_name)
    return {mid: list(v.values()) for mid, v in out.items()}


async def attachments_by_message(db: AsyncSession, message_ids: list[int]) -> dict[int, list[ChatAttachment]]:
    out: dict[int, list[ChatAttachment]] = {}
    if message_ids:
        rows = (await db.execute(select(ChatAttachment).where(ChatAttachment.message_id.in_(message_ids))
                                 .order_by(ChatAttachment.created_at, ChatAttachment.id))).scalars().all()
        for a in rows:
            out.setdefault(a.message_id, []).append(a)  # type: ignore[arg-type]
    return out


def clean_chat_text(raw: Any) -> str:
    if not isinstance(raw, str):
        raise HTTPException(status_code=422, detail="Ожидается текст сообщения")
    text = _CTRL.sub("", raw.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not text:
        raise HTTPException(status_code=422, detail="Пустое сообщение")
    if len(text) > CHAT_MAX_CHARS:
        raise HTTPException(status_code=422, detail=f"Сообщение длиннее {CHAT_MAX_CHARS} символов")
    return text


@router.get("/{meeting_id}/chat")
async def chat_list(meeting_id: uuid.UUID, request: Request, after_id: int = Query(0, ge=0), before_id: int | None = Query(None, ge=1),
                    limit: int = Query(100, ge=1, le=500), actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Без параметров — последние `limit` сообщений; `before_id` — более ранние (прокрутка вверх); `after_id` — новые после id (после переподключения)."""
    await _meeting_for_actor(request, db, meeting_id, actor)
    stmt = select(MeetingChatMessage).where(MeetingChatMessage.meeting_id == meeting_id)
    if after_id:
        rows = (await db.execute(stmt.where(MeetingChatMessage.id > after_id).order_by(MeetingChatMessage.id).limit(limit + 1))).scalars().all()
        has_more = len(rows) > limit
        rows = rows[:limit]
    else:
        if before_id:
            stmt = stmt.where(MeetingChatMessage.id < before_id)
        rows = list((await db.execute(stmt.order_by(MeetingChatMessage.id.desc()).limit(limit + 1))).scalars().all())
        has_more = len(rows) > limit
        rows = list(reversed(rows[:limit]))
    atts = await attachments_by_message(db, [m.id for m in rows])
    reacts = await reactions_by_message(db, [m.id for m in rows])
    return JSONResponse({"messages": [chat_out(m, atts.get(m.id), reacts.get(m.id)) for m in rows], "has_more": has_more, "me": str(actor.id),
                         "reactions": list(REACTIONS)})   # уже готово к JSON: без обхода jsonable_encoder


@router.post("/{meeting_id}/chat", status_code=201)
async def chat_post(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor),
                    db: AsyncSession = Depends(get_db)):
    await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    raw_ids = body.get("attachments") or []
    if not isinstance(raw_ids, list) or not all(isinstance(i, str) for i in raw_ids):
        raise HTTPException(status_code=422, detail="attachments: список идентификаторов вложений")
    cfg = await request.app.state.chat_files.settings(db)
    if len(raw_ids) > cfg.max_files_per_message:
        raise HTTPException(status_code=422, detail=f"В одном сообщении не больше {cfg.max_files_per_message} файлов")
    if raw_ids:   # сообщение из одних файлов: текст необязателен
        text = _CTRL.sub("", str(body.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
        if len(text) > CHAT_MAX_CHARS:
            raise HTTPException(status_code=422, detail=f"Сообщение длиннее {CHAT_MAX_CHARS} символов")
    else:
        text = clean_chat_text(body.get("text"))
    atts: list[ChatAttachment] = []
    for raw in dict.fromkeys(raw_ids):
        try:
            att = await db.get(ChatAttachment, uuid.UUID(raw))
        except ValueError:
            att = None
        # прикрепить можно только своё, загруженное в ЭТУ встречу и ещё не отправленное вложение
        if att is None or att.meeting_id != meeting_id or att.message_id is not None or att.uploader_id != actor.id:
            raise HTTPException(status_code=422, detail="Вложение не найдено или уже отправлено")
        atts.append(att)
    await _rate(request, "chat", actor, meeting_id, CHAT_RATE)
    msg = MeetingChatMessage(meeting_id=meeting_id, author_type="guest" if actor.is_guest else "user",
                             user_id=None if actor.is_guest else actor.id, guest_id=actor.id if actor.is_guest else None,
                             author_name=actor.label, text=text)
    db.add(msg)
    await db.flush()
    for a in atts:
        a.message_id = msg.id
    await db.commit()                     # id и время назначены при flush, перечитывать строку не нужно
    out = chat_out(msg, atts)
    await events.publish(request.app.state.redis, meeting_id, {"type": "chat_message", "message": out})
    return out


REACT_RATE = (60, 60)


@router.post("/{meeting_id}/chat/{message_id}/reaction")
async def chat_react(meeting_id: uuid.UUID, message_id: int, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor),
                     db: AsyncSession = Depends(get_db)):
    """Реакция на сообщение чата встречи (сотрудник или гость): одна на участника — тот же значок или null снимает, другой заменяет. Видна всем сразу."""
    await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    emoji = body.get("emoji") or None
    if emoji is not None and emoji not in REACTIONS:
        raise HTTPException(status_code=422, detail="Такой реакции нет")
    msg = await db.get(MeetingChatMessage, message_id)
    if msg is None or msg.meeting_id != meeting_id or msg.author_type == "system":
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    await _rate(request, "chatreact", actor, meeting_id, REACT_RATE)
    kind = "guest" if actor.is_guest else "user"
    cur = (await db.execute(select(MeetingChatReaction).where(MeetingChatReaction.message_id == message_id, MeetingChatReaction.actor_type == kind,
                                                              MeetingChatReaction.actor_id == actor.id))).scalar_one_or_none()
    if cur is not None and (emoji is None or cur.emoji == emoji):
        await db.delete(cur)
    elif cur is not None:
        cur.emoji = emoji
    elif emoji is not None:
        db.add(MeetingChatReaction(message_id=message_id, actor_type=kind, actor_id=actor.id, actor_name=actor.label, emoji=emoji))
    try:
        await db.commit()
    except IntegrityError:                    # два устройства одновременно — остаётся записанная раньше
        await db.rollback()
    reactions = (await reactions_by_message(db, [message_id])).get(message_id, [])
    await events.publish(request.app.state.redis, meeting_id, {"type": "chat_reaction", "message_id": message_id, "reactions": reactions})
    return {"message_id": message_id, "reactions": reactions}


@router.get("/{meeting_id}/chat.txt", response_class=PlainTextResponse)
async def chat_txt(meeting_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    await _meeting_for_actor(request, db, meeting_id, actor)
    rows = (await db.execute(select(MeetingChatMessage).where(MeetingChatMessage.meeting_id == meeting_id)
                             .order_by(MeetingChatMessage.id))).scalars().all()
    tz = await request.app.state.protocols._tz(db)  # noqa: SLF001
    return PlainTextResponse(render_chat(list(rows), tz, await chat_files_map(db, list(rows))), headers={
        "Content-Disposition": f'attachment; filename="chat-{str(meeting_id)[:8]}.txt"', "Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------- вложения чата
FILE_RATE = (10, 60)            # загрузок / секунд на одного участника


async def _read_limited(request: Request, limit: int) -> bytes:
    """Тело запроса не больше limit байт: лишнее отбрасывается сразу, а не после того, как всё лежит в памяти."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail=REJECT_TEXT)
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(status_code=413, detail=REJECT_TEXT)
    return bytes(buf)


@router.post("/{meeting_id}/chat/attachments", status_code=201)
async def chat_attachment_upload(meeting_id: uuid.UUID, request: Request, name: str = Query("", max_length=300), actor: Actor = Depends(require_actor),
                                 db: AsyncSession = Depends(get_db)):
    """Загрузка файла для сообщения: тело запроса — сами байты, имя — в параметре `name`. Вложение «ожидает» отправки сообщения."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    svc = request.app.state.chat_files
    cfg = await svc.settings(db)
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="Вложения в чат отключены администратором")
    await _rate(request, "chatfile", actor, meeting_id, FILE_RATE)
    data = await _read_limited(request, cfg.max_size_mb * 1024 * 1024)
    try:
        digest = verify_upload(data, request.headers.get("x-content-sha256"), request.headers.get("content-length"))
        att = await svc.store(db, meeting, uploader_type="guest" if actor.is_guest else "user", uploader_id=actor.id, raw_name=name, data=data)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return {**attachment_out(att), "sha256": digest}


async def _attachment_for_actor(request: Request, db: AsyncSession, meeting_id: uuid.UUID, attachment_id: uuid.UUID, actor: Actor) -> ChatAttachment:
    await _meeting_for_actor(request, db, meeting_id, actor)
    att = await db.get(ChatAttachment, attachment_id)
    if att is None or att.meeting_id != meeting_id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    if att.message_id is None and att.uploader_id != actor.id:    # ещё не отправленное вложение видит только загрузивший
        raise HTTPException(status_code=404, detail="Файл не найден")
    return att


@router.get("/{meeting_id}/chat/attachments/{attachment_id}")
async def chat_attachment_get(meeting_id: uuid.UUID, attachment_id: uuid.UUID, request: Request, download: bool = Query(False),
                              actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Картинки (png/jpeg/gif/webp, проверенные по содержимому) открываются в браузере; всё остальное — только скачиванием."""
    att = await _attachment_for_actor(request, db, meeting_id, attachment_id, actor)
    try:
        data = await request.app.state.chat_files.read(db, att)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    inline = att.kind == "image" and att.mime in INLINE_IMAGES.values() and not download
    if not inline:                                                     # скачивание файла (просмотр картинки в чате в аудит не пишется)
        await audit_now(request.app, actor_user_id=None if actor.is_guest else actor.id, actor_name=actor.label, action="chat_file.download", target_type="meeting",
                        target_id=str(meeting_id), ip=client_ip(request), actor_type="guest" if actor.is_guest else "user",
                        details={"attachment_id": str(att.id), "kind": att.kind, "size": att.size_bytes if hasattr(att, "size_bytes") else None})
    from urllib.parse import quote  # noqa: PLC0415

    disposition = ("inline" if inline else "attachment") + "; filename*=UTF-8''" + quote(att.name, safe="")
    return Response(data, media_type=att.mime if inline else "application/octet-stream", headers={
        "Content-Disposition": disposition, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.delete("/{meeting_id}/chat/attachments/{attachment_id}", status_code=204)
async def chat_attachment_delete(meeting_id: uuid.UUID, attachment_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor),
                                 db: AsyncSession = Depends(get_db)):
    """Убрать ещё не отправленное вложение (превью в поле ввода). Отправленные файлы живут вместе с перепиской и удаляются по срокам хранения."""
    att = await _attachment_for_actor(request, db, meeting_id, attachment_id, actor)
    if att.message_id is not None:
        raise HTTPException(status_code=409, detail="Файл уже отправлен в чат")
    if att.uploader_id != actor.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    await request.app.state.chat_files.remove_files(db, [att])
    await db.delete(att)
    await db.commit()


# ----------------------------------------------------------------------------------------------- доска
async def _can_edit_board(request: Request, meeting: Meeting, actor: Actor) -> bool:
    """Правка доски: руководитель/администратор всегда; остальные — по политике комнаты, а в презентационной комнате ещё и со «словом»."""
    ident = guest_identity(actor.id) if actor.is_guest else user_identity(actor.id)
    floor = await request.app.state.meetings.floor_has(meeting.id, ident)
    return roles.can_edit_board(meeting.room, actor.user, guest=actor.is_guest, has_floor=floor)


async def _require_board_edit(request: Request, meeting: Meeting, actor: Actor) -> None:
    if not await _can_edit_board(request, meeting, actor):
        raise HTTPException(status_code=403, detail="Править доску может руководитель комнаты или тот, кому дали слово" if roles.is_presentation(meeting.room)
                            else "Правка общей доски в этой комнате отключена руководителем")


def _require_board_view(meeting: Meeting, actor: Actor) -> None:
    """При уровне «доска только у руководителей» остальные не видят ни схему, ни её изменений."""
    if not roles.can_view_board(meeting.room, actor.user, guest=actor.is_guest):
        raise HTTPException(status_code=403, detail="Общая доска в этой комнате доступна только руководителям")


def _seq_key(meeting_id: uuid.UUID) -> str:
    return f"wb:{meeting_id}:seq"


def _tail_key(meeting_id: uuid.UUID) -> str:
    return f"wb:{meeting_id}:patches"


def board_meta(row: MeetingWhiteboard | None) -> dict:
    return {"used": bool(row and row.shapes > 0), "shapes": row.shapes if row else 0,
            "updated_at": row.updated_at.isoformat() if row else None, "updated_by": row.updated_by if row else None}


@router.get("/{meeting_id}/whiteboard")
async def board_get(meeting_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Последний снимок схемы + патчи, пришедшие после него (чтобы опоздавший участник получил актуальное состояние)."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor)
    _require_board_view(meeting, actor)
    row = await db.get(MeetingWhiteboard, meeting_id)
    base = row.seq if row else 0
    patches: list[dict] = []
    if meeting.ended_at is None:
        for raw in await request.app.state.redis.lrange(_tail_key(meeting_id), 0, -1):
            p = json.loads(raw)
            if p["seq"] > base:
                patches.append(p)
        patches.sort(key=lambda p: p["seq"])
    return {"xml": row.xml if row else None, "seq": base, "patches": patches, "active": meeting.ended_at is None,
            "can_edit": meeting.ended_at is None and await _can_edit_board(request, meeting, actor), **board_meta(row)}


@router.post("/{meeting_id}/whiteboard/patch")
async def board_patch(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor),
                      db: AsyncSession = Depends(get_db)):
    """Правка схемы (diffSync-патч draw.io). Backend присваивает номер и рассылает всем подписанным на встречу."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    await _require_board_edit(request, meeting, actor)
    try:
        patch = wb.validate_patch(body.get("patch"))
    except wb.WhiteboardError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    checksum = body.get("checksum")
    client_id = str(body.get("client_id") or "")[:64]
    await _rate(request, "wbp", actor, meeting_id, PATCH_RATE)
    redis = request.app.state.redis
    if not await redis.exists(_seq_key(meeting_id)):
        row = await db.get(MeetingWhiteboard, meeting_id)
        await redis.set(_seq_key(meeting_id), row.seq if row else 0, nx=True, ex=BOARD_TTL)
    seq = await redis.incr(_seq_key(meeting_id))
    event = {"type": "whiteboard_patch", "seq": seq, "patch": patch, "checksum": checksum if isinstance(checksum, str) else None,
             "from": client_id, "by": actor.label}
    if roles.board_level(meeting.room) == "private":
        event["leaders_only"] = True      # WebSocket отдаёт такое событие только руководителям
    await redis.rpush(_tail_key(meeting_id), json.dumps(event, ensure_ascii=False))
    await redis.ltrim(_tail_key(meeting_id), -PATCH_TAIL, -1)
    await redis.expire(_tail_key(meeting_id), BOARD_TTL)
    await redis.expire(_seq_key(meeting_id), BOARD_TTL)
    await events.publish(redis, meeting_id, event)
    await rec_scene.mark_board_activity(redis, meeting_id)          # по этой отметке запись видео показывает доску, пока над ней работают
    return {"seq": seq}


@router.put("/{meeting_id}/whiteboard")
async def board_save(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor),
                     db: AsyncSession = Depends(get_db)):
    """Снимок схемы (полный XML draw.io), `seq` — номер последнего патча, учтённого в этом снимке. Старее сохранённого не принимается."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor, write=True)
    await _require_board_edit(request, meeting, actor)
    xml, seq = body.get("xml"), body.get("seq")
    if not isinstance(seq, int) or seq < 0:
        raise HTTPException(status_code=422, detail="seq: целое число")
    if not isinstance(xml, str) or not xml.strip() or len(xml) > wb.MAX_XML_CHARS:
        raise HTTPException(status_code=422, detail="xml: схема draw.io (не пустая, не больше 3 МБ)")
    await _rate(request, "wbs", actor, meeting_id, SNAPSHOT_RATE)  # разбор XML — самая дорогая часть, лимит стоит перед ним
    try:
        desc = wb.describe(wb.validate(xml))
    except wb.WhiteboardError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    row = await db.get(MeetingWhiteboard, meeting_id)
    # номер выше последней правки не бывает: такой снимок перекрыл бы все следующие сохранения остальных
    seq = min(seq, max(int(await request.app.state.redis.get(_seq_key(meeting_id)) or 0), row.seq if row else 0))
    if row is not None and seq < row.seq:
        return {"saved": False, "seq": row.seq, **board_meta(row)}
    if row is None:
        row = MeetingWhiteboard(meeting_id=meeting_id, created_at=utcnow())
        db.add(row)
    row.xml, row.seq, row.shapes, row.updated_at, row.updated_by = xml, seq, desc.shapes, utcnow(), actor.label
    await db.commit()
    saved = {"type": "whiteboard_saved", "seq": seq, "shapes": desc.shapes, "by": actor.label}
    if roles.board_level(meeting.room) == "private":
        saved["leaders_only"] = True
    await events.publish(request.app.state.redis, meeting_id, saved)
    return {"saved": True, "seq": seq, **board_meta(row)}


BOARD_EXPORT_FORMATS = ("png", "svg", "pdf", "drawio")


async def _audit_board(db: AsyncSession, request: Request, actor: Actor, meeting_id: uuid.UUID, action: str, details: dict) -> None:
    """Скачивание схемы — в журнал аудита: кто, когда, откуда, какой формат (содержимое схемы в журнал не попадает)."""
    await write_audit(db, actor_user_id=None if actor.is_guest else actor.id, actor_name=actor.label, action=action, target_type="meeting", target_id=str(meeting_id),
                      details=details, ip=client_ip(request), actor_type="guest" if actor.is_guest else "user")


@router.post("/{meeting_id}/whiteboard/export", status_code=204)
async def board_export_log(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """PNG, SVG и PDF формирует браузер из схемы, которую участник и так видит; здесь только запись в журнал аудита (формат и число страниц)."""
    meeting = await _meeting_for_actor(request, db, meeting_id, actor)
    _require_board_view(meeting, actor)
    fmt = body.get("format")
    pages = body.get("pages", 1)
    if fmt not in BOARD_EXPORT_FORMATS:
        raise HTTPException(status_code=422, detail="format: png | svg | pdf | drawio")
    if not isinstance(pages, int) or isinstance(pages, bool) or not 1 <= pages <= 500:
        raise HTTPException(status_code=422, detail="pages: число от 1 до 500")
    await _audit_board(db, request, actor, meeting_id, "board.export", {"format": fmt, "pages": pages, "source": "browser", "meeting_ended": meeting.ended_at is not None})
    await db.commit()
    return Response(status_code=204)


@router.get("/{meeting_id}/whiteboard.drawio")
async def board_download(meeting_id: uuid.UUID, request: Request, actor: Actor = Depends(require_actor), db: AsyncSession = Depends(get_db)):
    """Схема в формате draw.io (XML): открывается в draw.io / diagrams.net для дальнейшего редактирования."""
    from fastapi.responses import Response  # noqa: PLC0415

    meeting = await _meeting_for_actor(request, db, meeting_id, actor)
    _require_board_view(meeting, actor)
    row = await db.get(MeetingWhiteboard, meeting_id)
    if row is None or not row.xml:
        raise HTTPException(status_code=404, detail="Доска в этой встрече не использовалась")
    await _audit_board(db, request, actor, meeting_id, "board.download", {"format": "drawio", "source": "server", "meeting_ended": meeting.ended_at is not None})
    await db.commit()
    return Response(row.xml.encode("utf-8"), media_type="application/vnd.jgraph.mxfile", headers={
        "Content-Disposition": f'attachment; filename="whiteboard-{str(meeting_id)[:8]}.drawio"', "Cache-Control": "no-store"})
