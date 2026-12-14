"""Регрессии аудита безопасности 14 декабря 2026 года: отзыв входа надстройки Outlook, ограничение сессии до настройки 2FA,
схема доски по ссылке рекордера после окончания встречи."""
import uuid

from app.services import rec_scene

from .conftest import STAFF_GROUP, login, make_room
from .test_outlook import O, _anon, _body, _enable, _token

XML = ('<mxfile><diagram id="a" name="p"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
       '<mxCell id="2" value="SECRET-PLAN" vertex="1" parent="1"><mxGeometry x="1" y="1" width="10" height="10" as="geometry"/></mxCell>'
       '</root></mxGraphModel></diagram></mxfile>')


def test_outlook_token_is_revoked_by_end_others_and_loses_dropped_admin(client, directory):
    _enable(client, guest_links=True)
    ha = _token(client, "alice")
    _anon(client)
    room_id = client.post(f"{O}/meetings", json=_body(), headers=ha).json()["id"]

    # «выйти на других устройствах» завершает и вход надстройки
    hr = _token(client, "root")
    login(client, "root")
    assert client.post("/api/v1/auth/sessions/end-others").status_code == 200
    _anon(client)
    assert client.post(f"{O}/token/refresh", headers=hr).status_code == 401

    # права администратора сняты в каталоге и учтены при следующем входе: старый токен их больше не даёт
    hr = _token(client, "root")
    directory.add("root", "root-pass", groups=(STAFF_GROUP,), name="Root Admin", guid=directory.users["root"][1].ad_guid)
    login(client, "root")
    _anon(client)
    assert client.post(f"{O}/meetings/{room_id}/guest-link", json={"action": "rotate"}, headers=hr).status_code == 404
    assert client.delete(f"{O}/meetings/{room_id}", headers=hr).status_code == 404


def test_session_before_totp_enrollment_cannot_use_meeting_chat(client):
    room = make_room(client)
    login(client, "alice")
    mid = client.post(f"/api/v1/rooms/{room['id']}/join", json={}).json()["meeting_id"]
    login(client, "root")
    assert client.put("/api/v1/admin/settings/auth_security", json={"totp_policy": "all"}).status_code == 200
    client.post("/api/v1/auth/logout")
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    r = client.post("/api/v1/auth/login", json={"login": "alice", "password": "alice-pass"})
    assert r.json()["must_enroll_totp"] is True
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert client.get(f"/api/v1/meetings/{mid}/chat").status_code == 403
    assert client.post(f"/api/v1/meetings/{mid}/chat", json={"text": "x", "client_id": "x1"}).status_code == 403
    assert client.get(f"/api/v1/meetings/{mid}/hands").status_code == 403


def test_recorder_link_does_not_return_board_after_meeting_end(client):
    room = make_room(client)
    login(client, "root")
    mid = client.post(f"/api/v1/rooms/{room['id']}/join", json={}).json()["meeting_id"]
    assert client.put(f"/api/v1/meetings/{mid}/whiteboard", json={"xml": XML, "seq": 0}).status_code in (200, 204)
    rt = rec_scene.make_token(client.app_obj.state.settings, uuid.UUID(mid))
    live = client.get("/api/v1/rec/state", params={"rt": rt})
    assert live.status_code == 200 and "SECRET-PLAN" in live.text        # идущая встреча: рекордер видит доску
    assert client.post(f"/api/v1/meetings/{mid}/end").status_code in (200, 204)
    client.cookies.clear()
    r = client.get("/api/v1/rec/state", params={"rt": rt})
    assert r.status_code == 200 and r.json()["ended"] is True and "SECRET-PLAN" not in r.text
