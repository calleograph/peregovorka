"""Доступ к встрече, её стенограмме, протоколам и записям.

Правила (проверяются на backend при КАЖДОМ запросе; знание идентификатора/URL встречи доступа не даёт):
  * администратор — ко всем встречам;
  * идущая встреча — тем, кто в ней участвовал (есть запись участия);
  * завершённая встреча — только если выполнено одно из:
      1. «аренда» (lease): участник был в комнате в момент завершения и ещё не покинул страницу встречи
         (действует до явного выхода со страницы или до истечения post_meeting_access_minutes; обновление страницы её не снимает);
      2. политика комнаты history_access = 'participants' и пользователь участвовал во встрече;
      3. пользователь — организатор встречи (тот, кто её начал) и не был из неё удалён: документы и рассылка остаются за ним;
      4. явное разрешение администратора (meeting_grants).
Обычный пользователь, покинувший страницу завершённой встречи, доступа не сохраняет.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import and_, case, func, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser
from ..models import GuestParticipant, Meeting, MeetingGrant, MeetingParticipant, Room, RoomGroupMember, RoomModerator, User, utcnow


RELOAD_GRACE_S = 30      # столько живёт доступ после скрытия страницы: хватает, чтобы обновлённая страница успела вернуться


def lease_key(meeting_id: uuid.UUID | str, user_id: uuid.UUID | str) -> str:
    return f"mtgview:{meeting_id}:{user_id}"


async def grant_leases(redis: Redis, meeting_id: uuid.UUID, user_ids: list[uuid.UUID], minutes: int) -> None:
    for uid in set(user_ids):
        await redis.set(lease_key(meeting_id, uid), "1", ex=max(60, minutes * 60))


async def release_lease(redis: Redis, meeting_id: uuid.UUID, user_id: uuid.UUID) -> None:
    key = lease_key(meeting_id, user_id)
    await redis.delete(key, f"{key}:left")


async def hide_lease(redis: Redis, meeting_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Страница скрыта. Так выглядят и закрытие вкладки, и F5, а отличить их можно только по возврату: доступ живёт ещё RELOAD_GRACE_S, вернувшаяся страница получает прежний срок."""
    key = lease_key(meeting_id, user_id)
    ttl = await redis.ttl(key)
    if ttl > RELOAD_GRACE_S:
        await redis.set(f"{key}:left", ttl, ex=RELOAD_GRACE_S)
        await redis.expire(key, RELOAD_GRACE_S)


async def resume_lease(redis: Redis, meeting_id: uuid.UUID, user_id: uuid.UUID) -> None:
    key = lease_key(meeting_id, user_id)
    if ttl := await redis.get(f"{key}:left"):
        await redis.delete(f"{key}:left")
        await redis.expire(key, int(ttl))


async def can_access_meeting_actor(db: AsyncSession, redis: Redis, meeting: Meeting, actor) -> bool:
    """Доступ «актора» (сотрудника или гостя). Гость — только к ИДУЩЕЙ встрече, с которой связана его сессия;
    история завершённых встреч ему недоступна."""
    if actor.is_guest:
        return meeting.ended_at is None and str(meeting.id) == actor.guest.meeting_id and await guest_present(db, actor.id)
    return await can_access_meeting(db, redis, meeting, actor.user)


GUEST_GONE_GRACE = timedelta(minutes=2)


async def guest_present(db: AsyncSession, guest_id: uuid.UUID) -> bool:
    """Гость в звонке или только что выпал из него (обрыв сети, обновление страницы — «Переподключиться» вернёт его). Ушедший гость больше
    не читает чат, доску и события встречи: у гостя есть только сам звонок."""
    row = (await db.execute(select(GuestParticipant.left_at).where(GuestParticipant.id == guest_id))).first()
    return row is not None and (row.left_at is None or row.left_at > utcnow() - GUEST_GONE_GRACE)


async def can_access_meeting(db: AsyncSession, redis: Redis, meeting: Meeting, su: SessionUser) -> bool:
    if await has_lasting_access(db, meeting, su):
        return True
    return meeting.ended_at is not None and bool(await redis.exists(lease_key(meeting.id, su.user_id)))


async def has_lasting_access(db: AsyncSession, meeting: Meeting, su: SessionUser) -> bool:
    """Всё, кроме «аренды»: этот доступ не зависит от того, открыта ли страница встречи."""
    if su.is_admin:
        return True
    from . import roles  # noqa: PLC0415 — руководитель комнаты видит встречи своей комнаты (материалы, протоколы, рассылка)

    if roles.is_room_leader(meeting.room, su):
        return True
    if "participants" in inspect(meeting).unloaded:      # частые запросы (чат, стенограмма) не грузят всех участников — во встрече их бывают сотни
        participated = (await db.execute(select(MeetingParticipant.id).where(
            MeetingParticipant.meeting_id == meeting.id, MeetingParticipant.user_id == su.user_id, MeetingParticipant.removed_at.is_(None)).limit(1))).first() is not None
    else:
        participated = any(p.user_id == su.user_id and p.removed_at is None for p in meeting.participants)
    if meeting.ended_at is None:
        return participated
    if participated and (meeting.room.history_access == "participants" or meeting.started_by_user_id == su.user_id):
        return True
    grant = (await db.execute(select(MeetingGrant.id).where(
        MeetingGrant.meeting_id == meeting.id, MeetingGrant.user_id == su.user_id))).first()
    return grant is not None


async def led_room_ids(db: AsyncSession, su: SessionUser) -> set[uuid.UUID]:
    """Комнаты, где человек — руководитель (то же правило, что rooms.leads), одним запросом вместо загрузки всех комнат."""
    def who(t):
        ref = func.lower(t.subject_ref)
        return or_(and_(t.subject_type == "group", ref.in_(sorted(su.groups))), and_(t.subject_type == "user", ref == (su.ad_guid or "").lower()))
    led = set((await db.execute(select(RoomModerator.room_id).where(who(RoomModerator)))).scalars())
    groups = select(RoomGroupMember.group_id).where(who(RoomGroupMember))           # владелец и оператор группы руководят её комнатами
    return led | set((await db.execute(select(Room.id).where(Room.group_id.in_(groups)))).scalars())


async def accessible_history(db: AsyncSession, redis: Redis, su: SessionUser, *, room_id: uuid.UUID | None = None,
                             cap: int = 400, offset: int = 0, search: str = "") -> list[uuid.UUID]:
    """Отступ и размер страницы считаем по доступным встречам. Совпадающее время начала разрешаем по id."""
    stmt = select(Meeting.id).join(Room, Room.id == Meeting.room_id).order_by(Meeting.started_at.desc(), Meeting.id.desc())
    if room_id:
        stmt = stmt.where(Meeting.room_id == room_id)
    if search:
        def matches(column):
            return func.lower(column).contains(search.lower(), autoescape=True)

        people = select(MeetingParticipant.meeting_id).join(User, User.id == MeetingParticipant.user_id).where(matches(User.display_name))
        label = case((GuestParticipant.participant_type == "phone", GuestParticipant.display_name),
                     else_=GuestParticipant.display_name + " (гость)")
        guests = select(GuestParticipant.meeting_id).where(matches(label))
        stmt = stmt.where(or_(matches(Room.name), Meeting.id.in_(people), Meeting.id.in_(guests)))
    if su.is_admin:
        return list((await db.scalars(stmt.limit(cap).offset(offset))).all())

    led = await led_room_ids(db, su)
    # Несколько подключений с разных устройств дают одно участие.
    mine = select(MeetingParticipant.meeting_id).where(
        MeetingParticipant.user_id == su.user_id, MeetingParticipant.removed_at.is_(None)).distinct().subquery()
    stmt = stmt.outerjoin(mine, mine.c.meeting_id == Meeting.id).outerjoin(
        MeetingGrant, and_(MeetingGrant.meeting_id == Meeting.id, MeetingGrant.user_id == su.user_id))
    leader = Meeting.room_id.in_(led)
    granted = and_(Meeting.ended_at.is_not(None), MeetingGrant.id.is_not(None))
    lasting = or_(leader, granted, Meeting.ended_at.is_(None), Room.history_access == "participants", Meeting.started_by_user_id == su.user_id)
    stmt = stmt.where(or_(leader, granted, mine.c.meeting_id.is_not(None))).add_columns(lasting)

    # Читаем только id и признак постоянного доступа. Для остальных проверяем аренды одной командой на порцию.
    page = []
    rows = await db.stream(stmt)
    try:
        async for batch in rows.partitions(400):
            pending = [mid for mid, allowed in batch if not allowed]
            leases = await redis.mget([lease_key(mid, su.user_id) for mid in pending]) if pending else []
            temporary = {mid for mid, value in zip(pending, leases) if value is not None}
            for mid, allowed in batch:
                if allowed or mid in temporary:
                    if offset:
                        offset -= 1
                    else:
                        page.append(mid)
                        if len(page) == cap:
                            return page
    finally:
        await rows.close()
    return page
