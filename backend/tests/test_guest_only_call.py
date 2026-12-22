"""У гостя — только звонок: отозванная ссылка отключает и выпавших из звонка, ушедший гость не читает чат и события,
канала данных (управление чужим экраном) у гостя нет, отозванного гостя сервер звонков не принимает."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import update

from app.models import MEETING_LITE, GuestParticipant, Meeting, utcnow

from .conftest import login
from .test_collab_guests import ghead, guest_join, guest_room, started
from .test_rooms_and_tokens import _claims
from .test_transcripts import _signed_webhook


def _run(client, fn):
    app = client.app_obj

    async def go():
        async with app.state.session_maker() as db:
            return await fn(app, db)
    return client.portal.call(go)


def _drop(client, meeting_id: str, guest_id: str, *, minutes_ago: int = 0) -> None:
    """Обрыв сети: сервер звонков сообщил, что гость вышел; гостевая сессия в браузере жива."""
    async def fn(app, db):
        await app.state.meetings.on_guest_left(db, uuid.UUID(meeting_id), uuid.UUID(guest_id))
        await db.execute(update(GuestParticipant).where(GuestParticipant.id == uuid.UUID(guest_id)).values(left_at=utcnow() - timedelta(minutes=minutes_ago)))
        await db.commit()
    _run(client, fn)


def _as_guest(client):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)


def test_rotating_the_link_cuts_off_a_guest_who_dropped_out_of_the_call(client):
    room = guest_room(client)
    a = started(client, room)
    g = guest_join(client, room["guest_token"]).json()
    _drop(client, a["meeting_id"], g["guest_id"])
    login(client, "root")
    assert client.post(f"/api/v1/admin/rooms/{room['id']}/guest-link/rotate").status_code == 200
    _as_guest(client)
    assert client.post("/api/v1/guest/session/rejoin", headers=ghead(g)).status_code == 401, "выпавший гость не возвращается по старой ссылке"

    async def connect(app, db):                       # уже выданный токен звонка ещё действует — сервер звонков сообщает о входе
        await app.state.meetings.on_guest_joined(db, uuid.UUID(a["meeting_id"]), uuid.UUID(g["guest_id"]))
        return (await db.get(GuestParticipant, uuid.UUID(g["guest_id"]))).connected_at
    assert _run(client, connect) is None, "отозванного гостя не считают подключившимся"


def test_a_guest_who_left_no_longer_reads_the_meeting_but_can_rejoin_while_it_runs(client):
    room = guest_room(client)
    a = started(client, room)
    g = guest_join(client, room["guest_token"]).json()
    chat = f"/api/v1/meetings/{a['meeting_id']}/chat"
    _as_guest(client)
    assert client.get(chat, headers=ghead(g)).status_code == 200
    _drop(client, a["meeting_id"], g["guest_id"])
    assert client.get(chat, headers=ghead(g)).status_code == 200, "короткий обрыв: чат остаётся"
    _drop(client, a["meeting_id"], g["guest_id"], minutes_ago=3)
    assert client.get(chat, headers=ghead(g)).status_code in (403, 404), "ушёл — больше не читает"
    assert client.get(f"{chat}.txt", headers=ghead(g)).status_code in (403, 404)
    assert client.post("/api/v1/guest/session/rejoin", headers=ghead(g)).status_code == 200
    assert client.get(chat, headers=ghead(g)).status_code == 200, "вернулся в звонок — чат снова доступен"


def test_guest_call_token_has_no_data_channel(client, settings):
    room = guest_room(client)
    a = started(client, room)
    assert _claims(settings, a["token"]).video.can_publish_data, "сотрудник: канал данных для управления экраном"
    g = guest_join(client, room["guest_token"]).json()
    claims = _claims(settings, g["token"]).video
    assert claims.can_publish and not claims.can_publish_data, "гость говорит, но не шлёт данные (запрос управления чужим экраном)"


def test_a_guest_the_call_reconnected_by_itself_keeps_the_chat(client, settings, monkeypatch):
    """Долгий обрыв: сервер звонков сообщил «вышел», затем SDK переподключился сам, без /rejoin; новое подключение вытеснило старое."""
    monkeypatch.setattr("app.api.internal.LEFT_GRACE_S", 0)
    room = guest_room(client)
    a = started(client, room)
    g = guest_join(client, room["guest_token"]).json()
    chat = f"/api/v1/meetings/{a['meeting_id']}/chat"
    _drop(client, a["meeting_id"], g["guest_id"], minutes_ago=3)

    def hook(event: str, reason: int = 0) -> None:
        body, token = _signed_webhook(settings, {"event": event, "room": {"name": a["livekit_room"]},
                                                 "participant": {"identity": g["identity"], "name": "Гость", "disconnect_reason": reason}})
        assert client.post("/internal/v1/livekit/webhook", content=body, headers={"Authorization": token}).status_code == 200

    hook("participant_joined")
    hook("participant_left", 2)                       # DUPLICATE_IDENTITY: ушло старое подключение, гость на месте

    async def left_at(app, db):
        return (await db.get(GuestParticipant, uuid.UUID(g["guest_id"]))).left_at
    assert _run(client, left_at) is None
    _as_guest(client)
    assert client.get(chat, headers=ghead(g)).status_code == 200


def test_guest_call_time_adds_up_over_reconnects_and_a_removed_guest_loses_materials(client):
    room = guest_room(client)
    a = started(client, room)
    g = guest_join(client, room["guest_token"], email="anna@example.org", materials_consent=True).json()
    mid, gid = uuid.UUID(a["meeting_id"]), uuid.UUID(g["guest_id"])

    async def session(app, db, minutes):              # подключился, пробыл N минут, связь пропала
        await app.state.meetings.on_guest_joined(db, mid, gid)
        if minutes:
            await db.execute(update(GuestParticipant).where(GuestParticipant.id == gid).values(connected_at=utcnow() - timedelta(minutes=minutes)))
            await db.commit()
        await app.state.meetings.leave_guest(db, mid, gid)
        return (await db.get(GuestParticipant, gid, populate_existing=True)).present_seconds
    assert 179 <= _run(client, lambda app, db: session(app, db, 3)) <= 181
    assert 179 <= _run(client, lambda app, db: session(app, db, 0)) <= 182, "короткое повторное подключение не засчитывает прошлое ещё раз"
    assert 419 <= _run(client, lambda app, db: session(app, db, 4)) <= 423, "второе подключение прибавилось к первому"

    async def remove(app, db):
        await app.state.meetings.on_guest_joined(db, mid, gid)
        m = await db.get(Meeting, mid, options=MEETING_LITE)
        await app.state.meetings.kick_participant(db, m, g["identity"])
        return (await db.get(GuestParticipant, gid, populate_existing=True)).materials_consent
    assert _run(client, remove) is False, "удалённому руководителем гостю материалы не уходят"
