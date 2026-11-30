from __future__ import annotations

import asyncio
import json
import time
import uuid

from app.models import Meeting, utcnow
from app.services import room_calls

from .conftest import make_room
from .test_collab_guests import ghead, guest_join
from .test_sessions import as_device, sign_in

API = "/api/v1"


def _actor(client, who):
    out, cookie = sign_in(client, who)
    assert out.status_code == 200, out.text
    data = out.json()
    return cookie, data["csrf_token"], data["user"]["id"]


def _use(client, actor):
    as_device(client, actor[0])
    client.headers["X-CSRF-Token"] = actor[1]


def _fixture(client, **room_options):
    room = make_room(client, **room_options)
    assert client.put(f"{API}/admin/settings/chats", json={"enabled": False}).status_code == 200
    a, b, c = (_actor(client, who) for who in ("alice", "bob", "carol"))
    _use(client, a)
    payload = {"password": room_options["password"]} if "password" in room_options else {}
    r = client.post(f"{API}/rooms/{room['id']}/join", json=payload)
    assert r.status_code == 200, r.text
    return room, r.json()["meeting_id"], a, b, c


def _connected(client, mid, actor):
    async def add():
        s = client.app_obj.state
        async with s.session_maker() as db:
            await s.meetings.on_participant_joined(db, uuid.UUID(mid), uuid.UUID(actor[2]))
    client.portal.call(add)


def _start(client, mid, actor):
    return client.post(f"{API}/meetings/{mid}/calls", json={"id": actor[2]})


def test_calls_use_private_websocket_and_keep_the_normal_room_password(client):
    room, mid, a, b, c = _fixture(client, password="test-room-pass")
    assert _start(client, mid, b).status_code == 403, "одной выдачи токена недостаточно, нужно подключиться к LiveKit"
    _connected(client, mid, a)
    assert client.get(f"{API}/chats/people", params={"q": "bob"}).status_code == 403
    people = client.get(f"{API}/meetings/{mid}/calls/people", params={"q": "bob"}).json()
    assert people["groups"] == [] and any(u["id"] == b[2] for u in people["users"])
    assert _start(client, mid, c).json()["detail"]["code"] == "room_forbidden"
    _use(client, b)
    with client.websocket_connect(f"{API}/ws") as bob1, client.websocket_connect(f"{API}/ws") as bob2:
        for ws in (bob1, bob2):
            ws.send_json({"type": "subscribe_user"})
            assert ws.receive_json()["type"] == "subscribed_user"
        _use(client, a)
        with client.websocket_connect(f"{API}/ws") as alice:
            alice.send_json({"type": "subscribe_user"})
            assert alice.receive_json()["type"] == "subscribed_user"
            r = _start(client, mid, b)
            assert r.status_code == 201, r.text
            call = r.json()
            cid = call["id"]
            assert uuid.UUID(cid) and call["status"] == "pending" and call["meeting_id"] == mid
            assert call["caller_id"] == a[2] and call["recipient_id"] == b[2] and call["room_name"] == room["name"]
            assert _start(client, mid, b).json()["id"] == cid
            for ws in (bob1, bob2):
                assert ws.receive_json() == {"type": "room_call", "call": call}
            assert client.post(f"{API}/calls/{cid}/accept").status_code == 404
            _use(client, c)
            assert client.get(f"{API}/calls/{cid}").status_code == 404
            assert client.get(f"{API}/calls").json()["items"] == []
            _use(client, b)
            assert client.get(f"{API}/calls").json()["items"] == [call]
            accepted = client.post(f"{API}/calls/{cid}/accept")
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["join_url"] == "/rooms/" + room["slug"] and "token" not in accepted.json()
            assert client.post(f"{API}/calls/{cid}/accept").json() == accepted.json()
            assert client.post(f"{API}/calls/{cid}/decline").json()["detail"]["code"] == "call_closed"
            update = {"type": "room_call_update", "call": {**call, "status": "accepted"}}
            assert all(ws.receive_json() == update for ws in (bob1, bob2, alice))
            assert client.get(f"{API}/calls").json()["items"] == []
    j = client.post(f"{API}/rooms/{room['id']}/join", json={"expected_meeting_id": mid})
    assert j.json()["detail"]["code"] == "room_password_required"
    j = client.post(f"{API}/rooms/{room['id']}/join", json={"expected_meeting_id": mid, "password": "test-room-pass"})
    assert j.status_code == 200 and j.json()["meeting_id"] == mid


def test_end_between_accept_and_join_never_starts_another_meeting(client):
    room, mid, a, b, _ = _fixture(client)
    _connected(client, mid, a)
    cid = _start(client, mid, b).json()["id"]
    _use(client, b)
    assert client.post(f"{API}/calls/{cid}/accept").status_code == 200

    async def end():
        async with client.app_obj.state.session_maker() as db:
            (await db.get(Meeting, uuid.UUID(mid))).ended_at = utcnow()
            await db.commit()

    client.portal.call(end)
    assert client.post(f"{API}/calls/{cid}/accept").json()["detail"]["code"] == "meeting_ended"
    stale = client.post(f"{API}/rooms/{room['id']}/join", json={"expected_meeting_id": mid})
    assert stale.status_code == 410 and stale.json()["detail"]["code"] == "meeting_ended"
    ordinary = client.post(f"{API}/rooms/{room['id']}/join", json={})
    assert ordinary.status_code == 200 and ordinary.json()["meeting_id"] != mid
    stale_in_new = client.post(f"{API}/rooms/{room['id']}/join", json={"expected_meeting_id": mid})
    assert stale_in_new.status_code == 410


def test_duplicate_pending_accept_decline_are_atomic_and_expiration_is_visible(client):
    _, mid, a, b, _ = _fixture(client)
    _connected(client, mid, a)
    cid = _start(client, mid, b).json()["id"]
    redis = client.app_obj.state.redis

    async def race():
        return await asyncio.gather(room_calls.finish(redis, cid, b[2], "accepted"),
                                    room_calls.finish(redis, cid, b[2], "declined"), return_exceptions=True)

    one, two = client.portal.call(race)
    winner, loser = (one, two) if isinstance(one, dict) else (two, one)
    assert winner["status"] in ("accepted", "declined") and loser.code == "call_closed"
    r = _start(client, mid, b)
    assert r.status_code == 201 and r.json()["id"] != cid
    cid = r.json()["id"]

    async def expire():
        key = f"room_call:state:{cid}"
        raw = json.loads(await redis.get(key))
        raw["expires_at"] = time.time() - 1
        await redis.set(key, json.dumps(raw), ex=60)

    client.portal.call(expire)
    _use(client, b)
    assert client.get(f"{API}/calls").json()["items"] == []
    assert client.get(f"{API}/calls/{cid}").json()["status"] == "expired"
    r = client.post(f"{API}/calls/{cid}/accept")
    assert r.status_code == 410 and r.json()["detail"]["code"] == "call_expired"


def test_cancel_rate_limit_and_caller_presence_are_enforced(client):
    _, mid, a, b, _ = _fixture(client)
    _connected(client, mid, a)
    cid = _start(client, mid, b).json()["id"]
    _use(client, b)
    assert client.post(f"{API}/calls/{cid}/cancel").status_code == 404
    _use(client, a)
    assert client.post(f"{API}/calls/{cid}/cancel").json()["status"] == "cancelled"
    for _ in range(4):
        cid = _start(client, mid, b).json()["id"]
        assert client.post(f"{API}/calls/{cid}/cancel").status_code == 200
    assert _start(client, mid, b).status_code == 429
    assert client.post(f"{API}/meetings/{mid}/leave").status_code == 204
    assert _start(client, mid, b).json()["detail"]["code"] == "not_present"


def test_target_with_no_permitted_session_or_already_in_another_meeting(client):
    _, mid, a, b, _ = _fixture(client)
    _connected(client, mid, a)
    _use(client, b)
    assert client.post(f"{API}/auth/logout").status_code == 204
    _use(client, a)
    assert _start(client, mid, b).json()["detail"]["code"] == "recipient_unavailable"
    as_device(client, None)
    other = make_room(client)
    b = _actor(client, "bob")
    _use(client, b)
    j = client.post(f"{API}/rooms/{other['id']}/join", json={})
    assert j.status_code == 200
    _connected(client, j.json()["meeting_id"], b)
    _use(client, a)
    assert _start(client, mid, b).json()["detail"]["code"] == "recipient_busy"


def test_guest_credentials_do_not_allow_employee_calls(client):
    room, mid, a, b, _ = _fixture(client, guest_access_enabled=True)
    _connected(client, mid, a)
    cid = _start(client, mid, b).json()["id"]
    g = guest_join(client, room["guest_token"])
    assert g.status_code == 200, g.text
    headers = ghead(g.json())
    assert client.get(f"{API}/calls", headers=headers).status_code == 401
    assert client.post(f"{API}/calls/{cid}/accept", headers=headers).status_code == 401
    assert client.post(f"{API}/meetings/{mid}/calls", json={"id": b[2]}, headers=headers).status_code == 401
