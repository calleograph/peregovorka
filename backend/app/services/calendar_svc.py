"""Календарь Outlook внутри Peregovorka: согласие сотрудника, список событий (Exchange + встречи Peregovorka), создание, перенос и отмена встречи.

Принципы (docs/OUTLOOK_CALENDAR.md):
* Сервер читает и меняет календарь сотрудника, только если администратор включил раздел, сотрудник сам подключил календарь (`calendar_links`) и состоит в разрешённой группе.
  Успешный вход в Peregovorka прав на ящик Exchange не даёт: права проверяет сам Exchange (приложение Graph, имперсонация EWS) и ошибка отказа показывается как есть.
* Событие создаётся в ящике самого сотрудника (Graph `/users/{почта}/events`, EWS с имперсонацией этого ящика), организатор — он, приглашения рассылает Exchange.
* Существующие механизмы не дублируются: комнаты и приглашённые — `outlook.ensure/set_invitees`, сверка изменений и отмен из Outlook — `outlook_sync` (идентификаторы события записываются в комнату),
  «Предстоящие встречи» — `upcoming`.
* Ключ запроса хранится в БД. При неопределённом результате проверяем событие по метке в Exchange, не отправляя его повторно.
* Недоступность Exchange не ломает раздел: показываются последние известные события со значком «данные могли устареть» и встречи Peregovorka.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from redis.exceptions import RedisError
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser
from ..models import CalendarCreateRequest, CalendarLink, Meeting, Room, User, utcnow
from ..profiles.manual import trusted_email
from . import outlook as ol
from . import recurrence as rc
from . import upcoming as up
from .audit import write_audit
from .calendar_exchange import CalEvent, CalendarCreateUncertain, CalendarError, CalendarInfo, EventDetail, EventSpec, make_calendar_client
from .rooms import RoomNotFound, get_accessible_room, slug_taken
from .temp_rooms import TempRoomError

log = logging.getLogger("app.calendar")
MAX_RANGE = timedelta(days=45)           # месяц с хвостами соседних недель
CACHE_TTL_S = 60
STALE_TTL_S = 15 * 60
LIST_LIMIT, LIST_WINDOW_S = 40, 60       # запросов списка в минуту с одного пользователя
WRITE_LIMIT = 20
MAX_ATTENDEES = 200
_SLOT = asyncio.Semaphore(4)              # одновременных обращений к Exchange в одном процессе
_LOC_MEET = re.compile(r"/m/([a-z0-9]{20,32})(?![a-z0-9])")
_LOC_ROOM = re.compile(r"/rooms/([A-Za-z0-9_.-]{2,120})")
_EMAIL = ol.EMAIL_RE


class CalendarDenied(Exception):
    def __init__(self, code: str, message: str, status: int = 403):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ------------------------------------------------------------------------------------------------ допуск
def reason_off(cfg: Any, su: SessionUser, email: str) -> tuple[str, str] | None:
    """Почему календарь этому сотруднику недоступен: (код, пояснение) или None."""
    if not (cfg.enabled and cfg.calendar_enabled):
        return "disabled", "Раздел «Календарь» не включён администратором."
    if cfg.sync_mode == "off":
        return "no_connection", "Администратор не настроил подключение к Exchange (Администрирование → Microsoft Outlook → серверная сверка)."
    wanted = {g for g in (cfg.calendar_groups or "").split(";") if g}
    if wanted and not (su.is_admin or wanted & {g.lower() for g in su.groups}):
        return "group", "Календарь доступен только сотрудникам из выбранных администратором групп."
    if not email or len(email) > 254 or not _EMAIL.fullmatch(email):
        return "no_email", "В каталоге нет адреса вашей почты (указанный в профиле самостоятельно для календаря не подходит). Обратитесь к администратору."
    return None


async def _user_email(db: AsyncSession, su: SessionUser) -> str:
    user = await db.get(User, su.user_id)
    return trusted_email(user).lower() if user is not None else ""


async def status(db: AsyncSession, su: SessionUser, cfg: Any) -> dict:
    email = await _user_email(db, su)
    off = reason_off(cfg, su, email)
    link = await db.get(CalendarLink, su.user_id)
    return {"available": off is None, "reason": off[0] if off else None, "message": off[1] if off else None, "connected": link is not None and off is None,
            "email": email or None, "can_write": bool(cfg.calendar_write and off is None and ol.allowed(cfg, su)), "mode": cfg.sync_mode,
            "guests_allowed": bool(cfg.guest_links), "last_ok_at": link.last_ok_at if link else None, "last_error": link.last_error if link else None}


# ------------------------------------------------------------------------------------------------ ограничения запросов
async def _limit(redis, key: str, limit: int, window: int) -> None:
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, window)
    if n > limit:
        raise CalendarDenied("rate", "Слишком много обращений к календарю. Подождите минуту.", 429)


def _cache_key(uid, a: datetime, b: datetime, cal: str = "primary") -> str:
    return f"cal:ev:{uid}:{re.sub(r'[^A-Za-z0-9_-]', '', cal)[-40:] or 'primary'}:{int(a.timestamp())}:{int(b.timestamp())}"


async def forget(redis, uid) -> None:
    """Сброс кэша событий сотрудника (после создания, переноса, отмены, смены согласия)."""
    for pat in (f"cal:ev:{uid}:*", f"cal:cals:{uid}"):
        async for k in redis.scan_iter(match=pat, count=100):
            await redis.delete(k)


# ------------------------------------------------------------------------------------------------ согласие
async def connect(db: AsyncSession, su: SessionUser, cfg: Any, redis, transport=None) -> dict:
    """Мастер подключения: проверяет, что Exchange отдаёт календарь именно этого ящика, и только затем записывает согласие. Пароль не запрашивается и не хранится."""
    email = await _user_email(db, su)
    off = reason_off(cfg, su, email)
    if off:
        raise CalendarDenied(off[0], off[1])
    await _limit(redis, f"cal:connect:{su.user_id}", 10, 600)
    await db.commit()                                   # соединение с базой не держится, пока Exchange отвечает (до 45 с)
    try:
        client = make_calendar_client(cfg, transport)
        now = utcnow()
        async with _SLOT:
            await client.list_events(email, now, now + timedelta(days=1))
    except CalendarError as exc:
        raise CalendarDenied("exchange", f"Не удалось получить доступ к вашему календарю: {exc}", 502) from None
    link = await db.get(CalendarLink, su.user_id)
    if link is None:
        link = CalendarLink(user_id=su.user_id, email=email, consented_at=now)
        db.add(link)
    link.email, link.last_ok_at, link.last_error = email, now, None
    await db.flush()
    await forget(redis, su.user_id)
    return await status(db, su, cfg)


async def disconnect(db: AsyncSession, su: SessionUser, redis) -> None:
    link = await db.get(CalendarLink, su.user_id)
    if link is not None:
        await db.delete(link)
        await db.flush()
    await forget(redis, su.user_id)


async def _link_for(db: AsyncSession, su: SessionUser, cfg: Any) -> CalendarLink:
    email = await _user_email(db, su)
    off = reason_off(cfg, su, email)
    if off:
        raise CalendarDenied(off[0], off[1])
    link = await db.get(CalendarLink, su.user_id)
    if link is None:
        raise CalendarDenied("not_connected", "Подключите календарь: это разрешение на показ и ведение ваших встреч из Peregovorka.", 409)
    if link.email != email:                      # адрес в каталоге изменился: согласие относилось к другому ящику
        await db.delete(link)
        await db.commit()                        # удаление должно сохраниться, хотя запрос закончится отказом
        raise CalendarDenied("not_connected", "Адрес вашей почты в каталоге изменился. Подключите календарь заново.", 409)
    return link


# ------------------------------------------------------------------------------------------------ представление события
def _tz(name: str | None) -> str:
    try:
        ZoneInfo(name or "")
        return name or "UTC"
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


async def _rooms_for(db: AsyncSession, events: list[CalEvent], base_host: str) -> tuple[dict, dict]:
    """Комнаты Peregovorka, к которым относятся события: по идентификатору события (запись надстройки или календаря) или по ссылке в поле «Место»."""
    ids = {e.id for e in events} | {e.series_id for e in events if e.series_id}
    codes, slugs = set(), set()
    for e in events:
        m = _LOC_MEET.search(e.location or "")
        if m and _host_ok(e.location, base_host):
            codes.add(ol.PREFIX + m.group(1))
        r = _LOC_ROOM.search(e.location or "")
        if r and _host_ok(e.location, base_host):
            slugs.add(r.group(1))
    by_id: dict[str, Room] = {}
    by_slug: dict[str, Room] = {}
    if ids:
        cond = or_(Room.outlook_rest_id.in_(ids), Room.outlook_ews_id.in_(ids), Room.outlook_series_id.in_(ids))
        for r in (await db.execute(select(Room).where(cond))).scalars():
            for k in (r.outlook_rest_id, r.outlook_ews_id, r.outlook_series_id):
                if k:
                    by_id[k] = r
    if codes or slugs:
        for r in (await db.execute(select(Room).where(Room.slug.in_(codes | slugs)))).scalars():
            by_slug[r.slug] = r
    return by_id, by_slug


def _host_ok(text: str, base_host: str) -> bool:
    m = re.search(r"https?://([^/\s]+)", text or "")
    return bool(m) and m.group(1).lower() == base_host


def _status(ev_cancelled: bool, start: datetime, end: datetime, now: datetime, room_state: str | None) -> str:
    if ev_cancelled or room_state == "cancelled":
        return "cancelled"
    if room_state == "live":
        return "live"
    if end < now:
        return "ended"
    return "scheduled"


def _is_organizer(e: CalEvent, own: str, attendees: list | None = None) -> bool:
    """Организатор — сотрудник; у личной записи без участников Exchange организатора может не указывать."""
    return e.organizer == own or (not e.organizer and not attendees)


def _view(e: CalEvent, rooms_by_id: dict, rooms_by_slug: dict, live: set, su: SessionUser, base: str, now: datetime, cfg: Any, own: str = "") -> dict:
    room = rooms_by_id.get(e.id) or (rooms_by_id.get(e.series_id) if e.series_id else None)
    if room is None:
        m = _LOC_MEET.search(e.location or "")
        room = rooms_by_slug.get(ol.PREFIX + m.group(1)) if m else None
    permanent = None
    if room is None:
        r = _LOC_ROOM.search(e.location or "")
        cand = rooms_by_slug.get(r.group(1)) if r else None
        if cand is not None and cand.lifetime != "temporary":
            permanent = cand
    kind = "event"
    if room is not None:
        kind = "series" if (room.recurring or e.kind != "single") else "meeting"
    elif permanent is not None:
        kind = "permanent"
    target = room or permanent
    mine = bool(room is not None and room.created_by_user_id == su.user_id)
    st = ol.state(room, now, meeting_active=room.id in live) if room is not None else None
    out = {"id": e.id, "source": "exchange", "title": e.subject or "Без темы", "start": e.start, "end": e.end, "all_day": e.all_day, "kind": kind,
           "status": _status(e.cancelled, e.start, e.end, now, st), "recurring": bool((room is not None and room.recurring) or e.kind != "single"), "location": e.location if not target else None, "etag": e.change,
           "room_id": str(room.id) if room is not None else None, "mine": mine,
           "join_url": (ol.join_link(base, room) if room is not None else (f"{base}/rooms/{permanent.slug}" if permanent is not None else None)),
           "guest_url": ol.guest_link(base, room, cfg) if (room is not None and mine) else None,
           "editable": bool(mine and room is not None and not room.recurring and room.cancelled_at is None and (room.outlook_rest_id or room.outlook_ews_id) and e.kind == "single"),
           "show_as": e.show_as, "meeting": e.meeting, "calendar_id": e.calendar_id or "primary", "organizer": e.organizer or None, "series_id": e.series_id, "event_kind": e.kind,
           "can_edit": bool(cfg.calendar_write and own and _is_organizer(e, own) and not e.cancelled and e.end > now and not (room is not None and room.cancelled_at is not None))}
    return out


def _local_view(it: dict, su: SessionUser, base: str) -> dict:
    """Встреча Peregovorka, которой нет среди событий Exchange (например, создана надстройкой без идентификатора или календарь недоступен)."""
    status_ = "cancelled" if it["cancelled"] else "live" if it["live"] else "scheduled"
    return {"id": f"pg:{it['id']}", "source": "peregovorka", "title": it["name"], "start": it["start"], "end": it["end"] or it["start"], "all_day": False,
            "kind": "series" if it["recurring"] else "meeting", "status": status_, "recurring": it["recurring"], "location": None, "etag": None, "room_id": it["id"],
            "mine": False, "join_url": f"{base}{it['url']}", "guest_url": None, "editable": False}


# ------------------------------------------------------------------------------------------------ календари ящика
async def calendars(db: AsyncSession, su: SessionUser, cfg: Any, redis, *, refresh: bool = False, transport=None) -> dict:
    """Календари ящика самого сотрудника (основной и дополнительные); чужие и общие календари не перечисляются."""
    link = await _link_for(db, su, cfg)
    key = f"cal:cals:{su.user_id}"
    cached = None if refresh else await redis.get(key)
    if cached:
        return {"calendars": json.loads(cached), "error": None}
    await _limit(redis, f"cal:list:{su.user_id}", LIST_LIMIT, LIST_WINDOW_S)
    await db.commit()
    try:
        client = make_calendar_client(cfg, transport)
        async with _SLOT:
            found = await asyncio.wait_for(client.list_calendars(link.email), 30)
    except (CalendarError, asyncio.TimeoutError) as exc:
        msg = "Exchange не ответил вовремя." if isinstance(exc, asyncio.TimeoutError) else str(exc)
        return {"calendars": [{"id": "primary", "name": "Календарь", "default": True, "can_edit": True}], "error": msg}      # раздел жив: основной календарь доступен всегда
    out = [{"id": c.id, "name": c.name, "default": c.default, "can_edit": c.can_edit} for c in found][:30]
    if not any(c["id"] == "primary" for c in out):
        out.insert(0, {"id": "primary", "name": "Календарь", "default": True, "can_edit": True})
    await redis.set(key, json.dumps(out, ensure_ascii=False), ex=300)
    return {"calendars": out, "error": None}


def _decode(blob: str) -> list[CalEvent]:
    return [CalEvent(**{**d, "start": datetime.fromisoformat(d["start"]), "end": datetime.fromisoformat(d["end"])}) for d in json.loads(blob)]


def _encode(items: list[CalEvent]) -> str:
    return json.dumps([{**e.__dict__, "start": e.start.isoformat(), "end": e.end.isoformat()} for e in items], ensure_ascii=False)


# ------------------------------------------------------------------------------------------------ список событий
async def events(db: AsyncSession, su: SessionUser, cfg: Any, redis, start: datetime, end: datetime, *, base: str, refresh: bool = False, transport=None,
                 calendar_ids: list[str] | None = None) -> dict:
    link = await _link_for(db, su, cfg)
    if end <= start or end - start > MAX_RANGE:
        raise CalendarDenied("bad_range", "Период запроса: от одного дня до 45 дней.", 422)
    cals = list(dict.fromkeys(c for c in (calendar_ids or ["primary"]) if c))[:10] or ["primary"]
    await _limit(redis, f"cal:list:{su.user_id}", LIST_LIMIT, LIST_WINDOW_S)
    now = utcnow()
    base_host = (urlsplit(base).netloc or "").lower()
    await db.commit()                                   # транзакция не живёт, пока ждём Exchange: читаем из базы только до и после
    errors: list[str] = []
    items: list[CalEvent] = []
    stale = False
    client = None
    for cal in cals:
        key = _cache_key(su.user_id, start, end, cal)
        last_key = "cal:last:" + key[len("cal:ev:"):]
        cached = None if refresh else await redis.get(key)
        if cached:
            items += _decode(cached)
            continue
        try:
            client = client or make_calendar_client(cfg, transport)
            async with _SLOT:
                got = await asyncio.wait_for(client.list_events(link.email, start, end, cal), 45)
            blob = _encode(got)
            await redis.set(key, blob, ex=CACHE_TTL_S)
            await redis.set(last_key, blob, ex=STALE_TTL_S)
            items += got
            link.last_ok_at, link.last_error = now, None
        except (CalendarError, asyncio.TimeoutError) as exc:
            msg = "Exchange не ответил вовремя." if isinstance(exc, asyncio.TimeoutError) else str(exc)
            errors.append(msg)
            link.last_error = msg[:300]
            last = await redis.get(last_key)
            if last:
                items += _decode(last)
                stale = True
    error = errors[0] if errors else None
    seen: set[tuple] = set()
    uniq: list[CalEvent] = []
    for e in items:                                   # одно событие может быть видно в двух выбранных календарях только как копия: показываем одну
        k = (e.id,)
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    items = uniq
    by_id, by_slug = await _rooms_for(db, items, base_host)
    related = list({r.id: r for r in [*by_id.values(), *by_slug.values()]}.values())
    live = set((await db.execute(select(Meeting.room_id).where(Meeting.room_id.in_([r.id for r in related]), Meeting.ended_at.is_(None)))).scalars().all()) if related else set()
    out = [_view(e, by_id, by_slug, live, su, base, now, cfg, link.email) for e in items]
    matched = {v["room_id"] for v in out if v["room_id"]}
    if "primary" in cals:
        for it in await up.upcoming(db, su, now):                      # встречи Peregovorka без события Exchange — не дублируются, если уже показаны
            if it["kind"] != "scheduled" or not it["mine"] or it["id"] in matched or not (start <= it["start"] <= end):
                continue
            out.append(_local_view(it, su, base))
    out.sort(key=lambda v: (v["start"], v["title"]))
    await db.commit()
    return {"events": out, "from": start, "to": end, "server_time": now, "stale": stale, "error": error, "mode": cfg.sync_mode, "last_ok_at": link.last_ok_at}


# ------------------------------------------------------------------------------------------------ карточка события
def _exchange_fail(exc: Exception, what: str) -> CalendarDenied:
    if isinstance(exc, asyncio.TimeoutError):
        return CalendarDenied("exchange", "Exchange не ответил вовремя. Обновите календарь и проверьте событие.", 502)
    msg = str(exc)
    if msg == "conflict":
        return CalendarDenied("conflict", "Событие в календаре уже изменено (в Outlook или кем-то ещё). Обновите календарь и повторите действие.", 409)
    if "не найден" in msg:
        return CalendarDenied("not_found", "Событие не найдено: возможно, его уже удалили. Обновите календарь.", 404)
    return CalendarDenied("exchange", f"{what}: {msg}", 502)


async def _fetch(client, mailbox: str, event_id: str) -> EventDetail:
    try:
        async with _SLOT:
            return await asyncio.wait_for(client.get_event(mailbox, event_id), 30)
    except (CalendarError, asyncio.TimeoutError) as exc:
        raise _exchange_fail(exc, "Событие не прочитано") from None


def _event_id(body_or_value: Any) -> str:
    v = str(body_or_value or "")
    if not v or len(v) > 2000 or any(ord(c) < 32 for c in v):
        raise CalendarDenied("bad_event", "Некорректный идентификатор события: обновите календарь.", 422)
    return v


async def detail(db: AsyncSession, su: SessionUser, cfg: Any, redis, event_id: str, *, base: str, transport=None) -> dict:
    link = await _link_for(db, su, cfg)
    event_id = _event_id(event_id)
    await _limit(redis, f"cal:list:{su.user_id}", LIST_LIMIT, LIST_WINDOW_S)
    await db.commit()
    d = await _fetch(make_calendar_client(cfg, transport), link.email, event_id)
    ev, now = d.event, utcnow()
    by_id, by_slug = await _rooms_for(db, [ev], (urlsplit(base).netloc or "").lower())
    related = list({r.id: r for r in [*by_id.values(), *by_slug.values()]}.values())
    live = set((await db.execute(select(Meeting.room_id).where(Meeting.room_id.in_([r.id for r in related]), Meeting.ended_at.is_(None)))).scalars().all()) if related else set()
    out = _view(ev, by_id, by_slug, live, su, base, now, cfg, link.email)
    org = _is_organizer(ev, link.email, d.attendees)
    out.update({"organizer": {"email": ev.organizer or link.email, "name": d.organizer_name or None}, "organizer_is_me": org,
                "attendees": [a for a in d.attendees if a["email"] != link.email][:MAX_ATTENDEES], "description": d.body, "private": d.sensitivity in ("private", "confidential"),
                "can_edit": bool(cfg.calendar_write and org and not ev.cancelled and ev.end > now and not (out["room_id"] and out["status"] == "cancelled")),
                "location": ev.location or None})
    out["location"] = ev.location or None
    await db.commit()
    return out


# ------------------------------------------------------------------------------------------------ изменение и отмена любого события
async def _target(client, mailbox: str, d: EventDetail, scope: str) -> tuple[str, bool, EventDetail | None]:
    """Что именно менять: «только это занятие» — само событие, «вся серия» — мастер-событие. Возвращает (идентификатор, это серия, мастер)."""
    ev = d.event
    if ev.kind not in ("occurrence", "exception"):
        return ev.id, ev.kind == "series", None
    if scope == "occurrence":
        return ev.id, False, None
    try:
        async with _SLOT:
            mid = ev.series_id or await asyncio.wait_for(client.master_id(mailbox, ev.id), 30)
    except (CalendarError, asyncio.TimeoutError) as exc:
        raise _exchange_fail(exc, "Серия не найдена") from None
    if not mid:
        raise CalendarDenied("series_not_found", "Не удалось найти серию этого занятия: измените её в Outlook.", 409)
    return mid, True, await _fetch(client, mailbox, mid)


def _scope(body: dict, ev: CalEvent) -> str:
    sc = str(body.get("scope") or "")
    if ev.kind in ("occurrence", "exception") and sc not in ("occurrence", "series"):
        raise CalendarDenied("scope_required", "Выберите, что изменить: только это занятие или всю серию.", 422)
    return sc


async def _check_edit(db: AsyncSession, su: SessionUser, cfg: Any, redis, link: CalendarLink, body: dict, transport, what: str):
    if not cfg.calendar_write:
        raise CalendarDenied("write_disabled", f"{what} из Peregovorka не включено администратором.")
    await _limit(redis, f"cal:write:{su.user_id}", WRITE_LIMIT, 60)
    client = make_calendar_client(cfg, transport)
    await db.commit()
    d = await _fetch(client, link.email, _event_id(body.get("id")))
    ev = d.event
    if ev.cancelled:
        raise CalendarDenied("cancelled", "Событие уже отменено.", 409)
    if not _is_organizer(ev, link.email, d.attendees):
        raise CalendarDenied("not_organizer", "Изменять и отменять событие может только его организатор: вы приглашены на эту встречу.")
    if ev.end <= utcnow():
        raise CalendarDenied("past", "Прошедшие события из Peregovorka не изменяются.", 409)
    return client, d, _scope(body, ev)


async def _rooms_of(db: AsyncSession, ids: list[str]) -> list[Room]:
    ids = [i for i in ids if i]
    if not ids:
        return []
    cond = or_(Room.outlook_rest_id.in_(ids), Room.outlook_ews_id.in_(ids), Room.outlook_series_id.in_(ids))
    return list((await db.execute(select(Room).where(cond))).scalars().all())


async def update_any(db: AsyncSession, su: SessionUser, cfg: Any, redis, body: dict, *, attendees: list[tuple[str, str | None, bool]] | None = None, transport=None) -> dict:
    """Изменение события своего календаря: название, время, место, участники. Для занятия серии — «только это занятие» либо «вся серия» (в серии меняется время суток и длительность,
    дата первого занятия остаётся). Организатор проверяется по самому событию в Exchange, а не по данным браузера."""
    link = await _link_for(db, su, cfg)
    client, d, scope = await _check_edit(db, su, cfg, redis, link, body, transport, "Изменение встреч")
    ev = d.event
    subject = " ".join(str(body["subject"]).split())[:200] if body.get("subject") is not None else None
    if subject is not None and not subject:
        raise CalendarDenied("bad_subject", "Название не может быть пустым.", 422)
    location = " ".join(str(body["location"]).split())[:300] if body.get("location") is not None else None
    start = end = None
    if body.get("start") is not None or body.get("end") is not None:
        try:
            start = ol.aware(datetime.fromisoformat(str(body.get("start")).replace("Z", "+00:00"))).astimezone(timezone.utc)
            end = ol.aware(datetime.fromisoformat(str(body.get("end")).replace("Z", "+00:00"))).astimezone(timezone.utc)
        except ValueError:
            raise CalendarDenied("bad_time", "Время начала и окончания — в формате ISO 8601.", 422) from None
        if end <= start:
            raise CalendarDenied("bad_time", "Окончание встречи должно быть позже начала.", 422)
        if end - start > timedelta(days=1) and ev.kind == "single" and not ev.all_day:
            raise CalendarDenied("too_long", "Встреча дольше суток: для длинных событий создайте серию.", 422)
    if subject is None and start is None and location is None and attendees is None:
        raise CalendarDenied("nothing", "Нечего менять.", 422)
    tz = _tz(str(body.get("tz") or "UTC"))
    target_id, series, master = await _target(client, link.email, d, scope)
    etag = (master.event.change if master else ev.change) or None
    if master is not None and start is not None:                         # серия: меняется время суток и длительность, дата первого занятия остаётся
        z = ZoneInfo(tz)
        ls, m0 = start.astimezone(z), master.event.start.astimezone(z)
        new_start = datetime.combine(m0.date(), ls.time(), tzinfo=z).astimezone(timezone.utc)
        start, end = new_start, new_start + (end - start)
    try:
        async with _SLOT:
            res = await asyncio.wait_for(client.update_event(link.email, target_id, etag, subject=subject, start=start, end=end, tz=tz, location=location, attendees=attendees), 60)
    except (CalendarError, asyncio.TimeoutError) as exc:
        raise _exchange_fail(exc, "Встреча не изменена") from None
    rooms = await _rooms_of(db, [ev.id, ev.series_id or "", target_id])
    for room in rooms:
        if room.created_by_user_id != su.user_id:
            continue
        if not room.recurring and not series and ev.kind == "single" and (subject or start):
            try:
                await ol.reschedule(db, room, cfg, subject=subject, start=start or room.scheduled_start, end=end or room.scheduled_end, recurring=False)
            except TempRoomError:
                pass                                                            # событие в Exchange уже изменено: комната подтянется серверной сверкой
        if attendees is not None:                                           # одно занятие серии: остальные занятия своих гостей не теряют
            await ol.set_invitees(db, room, attendees, "calendar", prune=series or ev.kind == "single")
        room.outlook_synced_at = None                                           # серия и занятия: исключения и отмены подхватит серверная сверка
    await db.commit()
    await forget(redis, su.user_id)
    return {"id": res.id or target_id, "etag": res.change, "scope": "series" if series else "occurrence" if ev.kind in ("occurrence", "exception") else "single"}


async def cancel_any(db: AsyncSession, su: SessionUser, cfg: Any, redis, body: dict, *, transport=None) -> dict:
    link = await _link_for(db, su, cfg)
    client, d, scope = await _check_edit(db, su, cfg, redis, link, body, transport, "Отмена встреч")
    ev = d.event
    target_id, series, _ = await _target(client, link.email, d, scope)
    note = " ".join(str(body.get("comment") or "").split())[:500] or "Встреча отменена организатором."
    try:
        async with _SLOT:
            await asyncio.wait_for(client.cancel_event(link.email, target_id, note), 60)
    except (CalendarError, asyncio.TimeoutError) as exc:
        raise _exchange_fail(exc, "Встреча не отменена") from None
    for room in await _rooms_of(db, [ev.id, ev.series_id or "", target_id]):
        if room.created_by_user_id != su.user_id:
            continue
        if series or ev.kind in ("single", "series"):
            await ol.cancel(db, room)                                           # вся встреча или вся серия: комната закрывается
        else:
            room.outlook_synced_at = None                                       # отменено одно занятие: серия живёт, исключение подхватит серверная сверка
    await db.commit()
    await forget(redis, su.user_id)
    return {"id": target_id, "cancelled": True, "scope": "series" if series else "occurrence" if ev.kind in ("occurrence", "exception") else "single"}


# ------------------------------------------------------------------------------------------------ создание
def _pattern(raw: Any, start: datetime, end: datetime, tz: str) -> dict | None:
    """Повторение от интерфейса → шаблон Peregovorka (recurrence.validate): ежедневное, еженедельное по дням, ежемесячное по числу."""
    if not isinstance(raw, dict) or raw.get("type") in (None, "", "none"):
        return None
    t = raw["type"]
    if t not in ("daily", "weekly", "monthly"):
        raise CalendarDenied("bad_recurrence", "Повторение: каждый день, каждую неделю или каждый месяц.", 422)
    local = start.astimezone(ZoneInfo(tz))
    p: dict[str, Any] = {"type": t, "interval": raw.get("interval") or 1, "start": local.date().isoformat(), "end": raw.get("end") or None, "count": raw.get("count") or None,
                         "time": local.strftime("%H:%M"), "minutes": max(1, int((end - start).total_seconds() // 60)), "tz": tz}
    if t == "weekly":
        p["days"] = raw.get("days") or [local.weekday()]
    if t == "monthly":
        p["day"] = raw.get("day") or local.day
    pat = rc.validate(p)
    if pat is None:
        raise CalendarDenied("bad_recurrence", "Повторение указано неверно: проверьте дни, интервал и дату окончания.", 422)
    return pat


def _attendees(raw: Any, own_email: str) -> list[tuple[str, str | None, bool]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_ATTENDEES:
        raise CalendarDenied("bad_attendees", f"Участников не больше {MAX_ATTENDEES}.", 422)
    out = ol.parse_attendees(raw) or []
    return [a for a in out if a[0] != own_email]


def _unconfirmed() -> CalendarDenied:
    return CalendarDenied("exchange_uncertain", "Exchange пока не подтвердил итог. Повторите проверку в этой же форме: новое приглашение отправлено не будет.", 502)


def _created_result(cid: str, room_id: str | None, spec: EventSpec, join: str | None, guest: str | None) -> dict:
    return {"id": cid, "room_id": room_id, "title": spec.subject, "start": spec.start.isoformat(), "end": spec.end.isoformat(),
            "recurring": spec.recurrence is not None, "join_url": join, "guest_url": guest, "duplicate": False,
            "attendee_count": len(spec.attendees), "confirmation_status": "pending"}


async def _replay(db: AsyncSession, draft: CalendarCreateRequest, cfg) -> dict:
    out = {**draft.data, "duplicate": True}
    if out["guest_url"]:
        room = await db.get(Room, uuid.UUID(out["room_id"]))
        if not (cfg.guest_links and room and room.guest_access_enabled and room.guest_token and out["guest_url"].endswith("/" + room.guest_token)):
            out["guest_url"] = None
    return out


async def _confirm_organizer(db: AsyncSession, draft: CalendarCreateRequest, cfg, mail, transport, mailbox: str, spec: EventSpec) -> dict:
    out = draft.data
    zone = ZoneInfo(spec.tz)
    when = f"{spec.start.astimezone(zone):%d.%m.%Y %H:%M} — {spec.end.astimezone(zone):%d.%m.%Y %H:%M} ({spec.tz})"
    text = f"Встреча «{spec.subject}» создана в вашем календаре.\n{when}"
    if out["join_url"]:
        text += f"\nВход для сотрудников: {out['join_url']}"
    subject = f"Встреча создана: {spec.subject}"
    try:
        if mail is None or not await asyncio.wait_for(mail(mailbox, subject, text), 30):
            client = make_calendar_client(cfg, transport)
            await asyncio.wait_for(client.send_organizer_confirmation(mailbox, subject, text), 30)
        status = "sent"
    except Exception as exc:  # отдельное письмо не отменяет подтверждённое событие, автоматического повтора нет
        log.warning("Не подтверждена доставка копии организатору", extra={"error_type": type(exc).__name__})
        status = "failed"
    draft.data = {**out, "confirmation_status": status}
    result = draft.data
    try:
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        log.warning("Не сохранён итог отдельного письма организатору", extra={"error_type": type(exc).__name__})
    return result


async def create(db: AsyncSession, su: SessionUser, cfg: Any, redis, body: dict, *, base: str, settings: Any, encrypt_storage: bool,
                 ip: str | None = None, organizer_mail=None, transport=None) -> dict:
    if not cfg.calendar_write:
        raise CalendarDenied("write_disabled", "Создание встреч из Peregovorka не включено администратором.")
    if not ol.allowed(cfg, su):
        raise CalendarDenied("forbidden", "Создавать встречи вам не разрешено.")
    mailbox = (await _link_for(db, su, cfg)).email
    await _limit(redis, f"cal:write:{su.user_id}", WRITE_LIMIT, 60)
    key = str(body.get("key") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,70}", key):
        raise CalendarDenied("bad_key", "Некорректный ключ запроса: обновите страницу.", 422)
    subject = " ".join(str(body.get("subject") or "").split())[:200]
    if not subject:
        raise CalendarDenied("bad_subject", "Укажите название встречи.", 422)
    tz = _tz(str(body.get("tz") or "UTC"))
    try:
        start, end = (ol.aware(datetime.fromisoformat(str(body.get(k)).replace("Z", "+00:00"))).astimezone(timezone.utc) for k in ("start", "end"))
    except (ValueError, OverflowError):
        raise CalendarDenied("bad_time", "Время начала и окончания — в формате ISO 8601.", 422) from None
    pattern = _pattern(body.get("recurrence"), start, end, tz)
    attendees = _attendees(body.get("attendees"), mailbox)
    place = " ".join(str(body.get("location") or "").split())[:300]
    note = "\n".join(l.rstrip() for l in str(body.get("description") or "").replace("\r", "").split("\n"))[:4000].strip()
    note_html = "".join(f"<p>{html.escape(l)}</p>" if l.strip() else "" for l in note.split("\n")) if note else ""
    conference = bool(body.get("conference", True))
    want_guest = bool(body.get("guest_link")) and conference
    selected_id = None
    if body.get("room_id"):
        try:
            selected_id = uuid.UUID(str(body["room_id"]))
        except ValueError:
            raise CalendarDenied("bad_room", "Выберите доступную постоянную переговорку.", 422) from None
        if not conference:
            raise CalendarDenied("bad_room", "Для выбора постоянной переговорки включите конференцию.", 422)
    spec = EventSpec(subject, start, end, tz, attendees, note_html, place, pattern, key)

    # Повторы формы, открытой до обновления сервера, не создают второе событие.
    prior = await redis.get(f"cal:created:{su.user_id}:{key}")
    if prior:
        if prior in ("pending", b"pending"):
            raise CalendarDenied("busy", "Встреча уже создаётся. Подождите несколько секунд.", 409)
        cached = json.loads(prior)
        return {**cached, "duplicate": True, "attendee_count": len(attendees), "confirmation_status": "pending"}

    identity = su.user_id, key
    fingerprint = hashlib.sha256(json.dumps(
        [mailbox, cfg.sync_mode, subject, start.isoformat(), end.isoformat(), tz, attendees, note, place, pattern, conference,
         str(selected_id) if selected_id else None, want_guest], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()).hexdigest()
    now = utcnow()
    draft = await db.get(CalendarCreateRequest, identity)
    first = draft is None
    if first:
        try:
            ol.validate_times(start, end, pattern is not None, now)
        except TempRoomError as exc:
            raise CalendarDenied(exc.code, exc.message, exc.status) from None
        info = {"base": base}
        if selected_id:
            try:
                selected = await get_accessible_room(db, selected_id, su)
            except RoomNotFound:
                raise CalendarDenied("room_not_found", "Переговорка не найдена или недоступна.", 404) from None
            if selected.lifetime != "permanent":
                raise CalendarDenied("room_not_found", "Переговорка не найдена или недоступна.", 404)
            info.update(room_id=str(selected.id), slug=selected.slug)
        elif conference:
            old_room = await ol.find_by_key(db, su.user_id, "pgcal" + key)
            if old_room is not None and (old_room.outlook_rest_id or old_room.outlook_ews_id):
                result = _created_result(old_room.outlook_rest_id or old_room.outlook_ews_id, str(old_room.id), spec, ol.join_link(base, old_room), ol.guest_link(base, old_room, cfg))
                return {**result, "duplicate": True}
            if old_room is not None and old_room.cancelled_at is None:
                raise _unconfirmed()
            if await ol.active_count(db, su.user_id) >= cfg.max_active_per_user:
                raise CalendarDenied("limit_user", f"У вас уже {cfg.max_active_per_user} запланированных конференций — закройте ненужные.", 409)
            for _ in range(8):
                code = ol.new_code()
                if not await slug_taken(db, ol.PREFIX + code):
                    break
            else:
                raise CalendarDenied("no_code", "Не удалось подобрать адрес комнаты, повторите.", 503)
            info.update(code=code, guest_token=secrets.token_urlsafe(24) if want_guest and cfg.guest_links else None)
        draft = CalendarCreateRequest(user_id=su.user_id, key=key, request_hash=fingerprint, state="sending", data=info, started_at=now)
        db.add(draft)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            draft = await db.get(CalendarCreateRequest, identity)
            if draft is None:
                raise
            first = False
    if draft.request_hash != fingerprint:
        raise CalendarDenied("key_conflict", "Для этого ключа уже отправлены другие данные. Проверьте прежнюю встречу в календаре.", 409)
    if draft.state == "done":
        return await _replay(db, draft, cfg)
    if not first and draft.state == "sending" and now < draft.started_at + timedelta(seconds=75):
        raise CalendarDenied("busy", "Встреча уже создаётся. Подождите несколько секунд.", 409)

    data = draft.data
    base = data["base"]
    room = None
    if data.get("code"):
        room = ol.scheduled_room(su, cfg, code=data["code"], key="pgcal2" + key, subject=subject, start=start, end=end,
                                 recurring=pattern is not None, now=draft.started_at, default_text_days=settings.default_text_retention_days,
                                 default_audio_days=settings.default_audio_retention_days, encrypt_storage=encrypt_storage,
                                 guest_token=data["guest_token"] if cfg.guest_links else None)
    elif data.get("room_id"):
        room = Room(slug=data["slug"], lifetime="permanent")
    join = ol.join_link(base, room) if room is not None else None
    guest = ol.guest_link(base, room, cfg) if data.get("code") else None
    if room is not None:
        invite, _ = ol.invite_texts(room, base, cfg, guest_url=guest)
        spec.body_html += invite
        spec.location = f"{place}; {join}" if place else join

    external_id = draft.external_id
    request_row = (CalendarCreateRequest.user_id == su.user_id, CalendarCreateRequest.key == key)
    await db.commit()                                        # не держим соединение с БД во время Exchange
    if not external_id:
        try:
            client = make_calendar_client(cfg, transport)
            async with _SLOT:
                created = await asyncio.wait_for(client.create_event(mailbox, spec) if first else client.find_created(mailbox, key), 60)
            if created is None or not created.id:
                raise CalendarCreateUncertain("Нет подтверждённого идентификатора события")
        except (CalendarError, asyncio.TimeoutError) as exc:
            if first and not isinstance(exc, (CalendarCreateUncertain, asyncio.TimeoutError)):
                # Явный отказ позволяет повторить отправку, если параллельная сверка ещё не нашла событие.
                await db.execute(delete(CalendarCreateRequest).where(*request_row, CalendarCreateRequest.state == "sending"))
                await db.commit()
                raise _exchange_fail(exc, "Встреча не создана") from None
            if first:
                await db.execute(update(CalendarCreateRequest).where(*request_row, CalendarCreateRequest.state == "sending").values(state="uncertain"))
                await db.commit()
            raise _unconfirmed() from None
        await db.execute(update(CalendarCreateRequest).where(*request_row, CalendarCreateRequest.state != "done",
                         CalendarCreateRequest.external_id.is_(None)).values(external_id=created.id, state="uncertain"))
        await db.commit()                                    # если последующая запись комнаты не пройдёт, внешний идентификатор уже сохранён

    # Владельца локальной финализации выбирает БД. Комната, ответ и аудит фиксируются одной транзакцией.
    save = await db.execute(update(CalendarCreateRequest).where(*request_row, CalendarCreateRequest.state != "done",
                            CalendarCreateRequest.external_id.is_not(None)).values(state="done").returning(CalendarCreateRequest.external_id))
    external_id = save.scalar_one_or_none()
    draft = await db.get(CalendarCreateRequest, identity, populate_existing=True)
    if draft is None or (external_id is None and draft.state != "done"):
        raise _unconfirmed()
    if external_id is None:
        return await _replay(db, draft, cfg)
    room_id = data.get("room_id")
    if data.get("code"):
        room.outlook_organizer = mailbox
        if cfg.sync_mode == "graph":
            room.outlook_rest_id = external_id
        else:
            room.outlook_ews_id = external_id
        room.outlook_tz, room.outlook_recurrence = tz, pattern
        db.add(room)
        await db.flush()
        await ol.set_invitees(db, room, attendees, "calendar")
        room_id = str(room.id)
    draft.data = _created_result(external_id, room_id, spec, join, guest)
    draft.state = "done"
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="calendar.create", target_type="room" if room_id else "user",
                      target_id=room_id or str(su.user_id), ip=ip,
                      details={"start": start.isoformat(), "end": end.isoformat(), "recurring": pattern is not None, "conference": bool(room_id), "attendees": len(attendees)})
    await db.commit()
    try:
        await forget(redis, su.user_id)
    except RedisError as exc:
        log.warning("Не удалось сбросить кеш календаря", extra={"error_type": type(exc).__name__})
    return await _confirm_organizer(db, draft, cfg, organizer_mail, transport, mailbox, spec)


# ------------------------------------------------------------------------------------------------ перенос и отмена
async def _organizer_room(db: AsyncSession, su: SessionUser, room_id: uuid.UUID) -> Room:
    room = await db.get(Room, room_id)
    if room is None or room.scheduled_start is None or room.created_by_user_id != su.user_id:
        raise CalendarDenied("not_found", "Встреча не найдена или создана не вами.", 404)
    if not (room.outlook_rest_id or room.outlook_ews_id):
        raise CalendarDenied("not_linked", "Эта встреча не связана с событием в вашем календаре: измените её в Outlook.", 409)
    return room


async def reschedule(db: AsyncSession, su: SessionUser, cfg: Any, redis, room_id: uuid.UUID, body: dict, *, transport=None) -> dict:
    if not cfg.calendar_write:
        raise CalendarDenied("write_disabled", "Изменение встреч из Peregovorka не включено администратором.")
    link = await _link_for(db, su, cfg)
    await _limit(redis, f"cal:write:{su.user_id}", WRITE_LIMIT, 60)
    room = await _organizer_room(db, su, room_id)
    if room.recurring:
        raise CalendarDenied("series", "Серию встреч меняйте в Outlook: из Peregovorka изменяются только разовые встречи.", 409)
    subject = " ".join(str(body["subject"]).split())[:200] if body.get("subject") is not None else None
    if subject is not None and not subject:
        raise CalendarDenied("bad_subject", "Название не может быть пустым.", 422)
    start = end = None
    if body.get("start") is not None or body.get("end") is not None:
        try:
            start = datetime.fromisoformat(str(body.get("start")).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(body.get("end")).replace("Z", "+00:00"))
            start, end = ol.validate_times(start, end, False, utcnow())
        except ValueError:
            raise CalendarDenied("bad_time", "Время начала и окончания — в формате ISO 8601.", 422) from None
        except TempRoomError as exc:
            raise CalendarDenied(exc.code, exc.message, exc.status) from None
    if subject is None and start is None:
        raise CalendarDenied("nothing", "Нечего менять.", 422)
    eid = room.outlook_rest_id if cfg.sync_mode == "graph" else room.outlook_ews_id
    try:
        client = make_calendar_client(cfg, transport)
        async with _SLOT:
            res = await asyncio.wait_for(client.update_event(link.email, eid or "", body.get("etag") or None, subject=subject, start=start, end=end, tz=room.outlook_tz or "UTC"), 60)
    except CalendarError as exc:
        if str(exc) == "conflict":
            raise CalendarDenied("conflict", "Событие в календаре уже изменено (в Outlook или кем-то ещё). Обновите календарь и повторите изменение.", 409) from None
        raise CalendarDenied("exchange", f"Встреча не изменена: {exc}", 502) from None
    except asyncio.TimeoutError:
        raise CalendarDenied("exchange", "Exchange не ответил вовремя. Обновите календарь и проверьте событие.", 502) from None
    cfg_rs = await ol.reschedule(db, room, cfg, subject=subject, start=start or room.scheduled_start, end=end or room.scheduled_end, recurring=False)
    if res.id and res.id != eid:
        if cfg.sync_mode == "graph":
            room.outlook_rest_id = res.id
        else:
            room.outlook_ews_id = res.id
    room.outlook_synced_at = None
    await db.commit()
    await forget(redis, su.user_id)
    return {"room_id": str(room.id), "changed": bool(cfg_rs), "etag": res.change}


async def cancel(db: AsyncSession, su: SessionUser, cfg: Any, redis, room_id: uuid.UUID, *, transport=None) -> dict:
    if not cfg.calendar_write:
        raise CalendarDenied("write_disabled", "Отмена встреч из Peregovorka не включена администратором.")
    link = await _link_for(db, su, cfg)
    await _limit(redis, f"cal:write:{su.user_id}", WRITE_LIMIT, 60)
    room = await _organizer_room(db, su, room_id)
    eid = room.outlook_rest_id if cfg.sync_mode == "graph" else room.outlook_ews_id
    try:
        client = make_calendar_client(cfg, transport)
        async with _SLOT:
            await asyncio.wait_for(client.cancel_event(link.email, eid or "", "Встреча отменена организатором."), 60)
    except CalendarError as exc:
        raise CalendarDenied("exchange", f"Встреча не отменена: {exc}", 502) from None
    except asyncio.TimeoutError:
        raise CalendarDenied("exchange", "Exchange не ответил вовремя. Обновите календарь и проверьте событие.", 502) from None
    await ol.cancel(db, room)
    await db.commit()
    await forget(redis, su.user_id)
    return {"room_id": str(room.id), "cancelled": True}
