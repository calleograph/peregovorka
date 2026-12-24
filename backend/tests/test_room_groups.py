"""Группы комнат на главной: видимость, роли (владелец, оператор), комнаты группы, значок, удаление группы."""
from __future__ import annotations

import uuid

from .conftest import OTHER_GROUP, STAFF_GROUP, login, make_room

API = "/api/v1"
G = f"{API}/room-groups"


def _user(directory, name):
    return {"subject_type": "user", "subject_ref": directory.users[name][1].ad_guid, "display_name": name}


def _group(client, **over):
    login(client, "root")
    r = client.post(G, json={"name": "Отдел продаж", "description": "Комнаты отдела", **over})
    assert r.status_code == 201, r.text
    return r.json()


def test_visibility_follows_rooms_and_people(client, directory):
    g = _group(client)
    hidden = make_room(client, name="Только carol", acl=[{"subject_type": "group", "subject_ref": OTHER_GROUP}])
    assert client.patch(f"{API}/admin/rooms/{hidden['id']}", json={"group_id": g["id"]}).json()["group_id"] == g["id"]
    login(client, "alice")
    assert client.get(G).json() == [], "комнаты группы alice не видны — и группы не видно"
    assert client.get(f"{G}/{g['id']}").status_code == 404
    login(client, "carol")
    mine = client.get(G).json()
    assert [x["id"] for x in mine] == [g["id"]] and mine[0]["role"] is None and not mine[0]["can_edit"] and not mine[0]["can_create"]
    assert "members" not in client.get(f"{G}/{g['id']}").json(), "состав группы видят только владельцы и администратор"
    assert [r["group_id"] for r in client.get(f"{API}/rooms").json()] == [g["id"]]
    login(client, "root")
    assert client.patch(f"{API}/admin/rooms/{hidden['id']}", json={"group_id": "00000000-0000-0000-0000-000000000000"}).status_code == 422
    assert client.patch(f"{API}/admin/rooms/{hidden['id']}", json={"group_id": None}).json()["group_id"] is None


def test_owner_and_operator_manage_rooms_of_their_group_only(client, directory):
    g = _group(client)
    outside = make_room(client, name="Чужая")
    assert client.put(f"{G}/{g['id']}/members", json={"owners": [_user(directory, "bob")]}).status_code == 200

    login(client, "bob")                                       # владелец: видит пустую группу, создаёт комнаты, назначает операторов
    me = client.get(G).json()[0]
    assert me["role"] == "owner" and me["can_edit"] and me["can_create"] and not me["can_owners"]
    room = client.post(f"{G}/{g['id']}/rooms", json={"name": "Планёрка продаж"})
    assert room.status_code == 201 and room.json()["slug"] == "planerka-prodazh", room.text
    rid = room.json()["id"]
    assert client.get(f"{API}/rooms/{rid}/manage").status_code == 200, "владелец группы руководит её комнатой"
    assert client.patch(f"{API}/rooms/{rid}/manage", json={"description": "Каждый понедельник"}).status_code == 200
    assert client.get(f"{API}/rooms/{outside['id']}/manage").status_code in (403, 404), "чужой комнатой не управляет"
    assert client.put(f"{G}/{g['id']}/members", json={"owners": [_user(directory, "bob"), _user(directory, "alice")]}).status_code == 403
    r = client.put(f"{G}/{g['id']}/members", json={"operators": [_user(directory, "carol"), _user(directory, "bob")]})
    assert r.status_code == 200 and [(m["role"], m["display_name"]) for m in r.json()["members"]] == [("owner", "bob"), ("operator", "carol")], "владелец не дублируется оператором"
    assert client.patch(f"{G}/{g['id']}", json={"name": "Продажи", "description": None}).json()["name"] == "Продажи"
    assert client.patch(f"{G}/{g['id']}", json={"sort_order": 5}).status_code == 403
    assert client.get(f"{G}/{g['id']}/directory?kind=user&q=car").status_code in (200, 503)
    assert client.put(f"{G}/{g['id']}/icon/library", json={"key": "handshake"}).json()["icon"]["key"] == "handshake"
    assert client.put(f"{G}/{g['id']}/icon/color", json={"hue": 145}).json()["icon"]["hue"] == 145

    login(client, "carol")                                     # оператор: создаёт и настраивает, но не меняет группу и не удаляет
    me = client.get(G).json()[0]
    assert me["role"] == "operator" and me["can_create"] and not me["can_edit"]
    second = client.post(f"{G}/{g['id']}/rooms", json={"name": "Планёрка продаж"}).json()
    assert second["slug"].startswith("planerka-prodazh-") and client.get(f"{API}/rooms/{second['id']}/manage").status_code == 200
    assert client.patch(f"{G}/{g['id']}", json={"name": "x"}).status_code == 404
    assert client.put(f"{G}/{g['id']}/members", json={"operators": []}).status_code == 404
    assert client.delete(f"{G}/{g['id']}/rooms/{rid}").status_code == 404
    assert client.put(f"{G}/{g['id']}/icon/library", json={"key": "star"}).status_code == 404
    assert client.get(f"{G}/{g['id']}/directory?kind=user&q=ali").status_code == 404, "оператор не ищет в каталоге через группу"
    assert {r["id"] for r in client.get(f"{API}/rooms").json()} >= {rid, second["id"]}, "оператор видит все комнаты группы"

    login(client, "alice")                                     # посторонний: ничего не может и не видит
    assert client.post(f"{G}/{g['id']}/rooms", json={"name": "x"}).status_code == 404
    assert client.post(G, json={"name": "своя"}).status_code == 403

    login(client, "bob")
    assert client.delete(f"{G}/{g['id']}/rooms/{outside['id']}").status_code == 404, "комнату вне группы владелец не удаляет"
    assert client.delete(f"{G}/{g['id']}/rooms/{second['id']}").status_code == 204

    login(client, "root")                                      # удаление группы: комнаты остаются, права людей группы пропадают
    assert client.delete(f"{G}/{g['id']}").status_code == 204
    assert client.get(f"{API}/admin/rooms/{rid}").json()["group_id"] is None
    login(client, "bob")
    assert client.get(G).json() == [] and client.get(f"{API}/rooms/{rid}/manage").status_code in (403, 404)


def test_group_members_lead_meetings_and_see_history_of_group_rooms(client, directory):
    from app.auth.deps import SessionUser  # noqa: PLC0415
    from app.services import access  # noqa: PLC0415

    g = _group(client)
    room = make_room(client, name="Комната группы", group_id=g["id"])
    assert room["group_id"] == g["id"]
    client.put(f"{G}/{g['id']}/members", json={"operators": [{"subject_type": "group", "subject_ref": OTHER_GROUP.upper()}]})
    carol = directory.users["carol"][1]
    su = SessionUser("s", uuid.uuid4(), carol.ad_guid, "carol", "Carol", False, frozenset(carol.groups), "")

    async def led():
        async with client.app_obj.state.session_maker() as db:
            return await access.led_room_ids(db, su)
    assert client.portal.call(led) == {uuid.UUID(room["id"])}, "оператор по группе каталога руководит комнатами группы и видит их историю"


def _group_room(client, directory, **over):
    """Комната группы без своих руководителей: владелец группы — bob, входят все сотрудники."""
    g = _group(client)
    assert client.put(f"{G}/{g['id']}/members", json={"owners": [_user(directory, "bob")]}).status_code == 200
    login(client, "bob")
    rid = client.post(f"{G}/{g['id']}/rooms", json={"name": "Планёрка", **over}).json()["id"]
    assert client.patch(f"{API}/rooms/{rid}/manage", json={"acl": [{"subject_type": "group", "subject_ref": STAFF_GROUP}]}).status_code == 200
    return g["id"], rid


def test_participant_does_not_control_meeting_of_a_group_room(client, directory):
    """Руководителей в самой комнате нет, но ею руководит владелец группы: рядовой участник встречей не управляет."""
    _, rid = _group_room(client, directory)
    login(client, "alice")
    a = client.post(f"{API}/rooms/{rid}/join", json={}).json()
    mid = a["meeting_id"]
    assert a["client"]["can_control"] is False
    for path, body in (("transcription", {"enabled": False}), ("recording", {"enabled": True}), ("video-recording", {"enabled": True}), ("live", {"enabled": True}), ("end", {})):
        assert client.post(f"{API}/meetings/{mid}/{path}", json=body).status_code == 403, path
    login(client, "bob")
    assert client.post(f"{API}/rooms/{rid}/join", json={}).json()["client"]["can_control"] is True
    assert client.post(f"{API}/meetings/{mid}/transcription", json={"enabled": False}).status_code == 200
    assert client.post(f"{API}/meetings/{mid}/end").status_code == 204


def test_group_owner_saves_room_without_own_leaders_and_gets_its_materials(client, directory):
    """Редактор комнаты всегда присылает список руководителей; в комнате группы он пуст, а «руководители» в рассылке — люди группы."""
    _, rid = _group_room(client, directory)
    r = client.patch(f"{API}/rooms/{rid}/manage", json={"name": "Планёрка отдела", "moderators": []})
    assert r.status_code == 200 and r.json()["name"] == "Планёрка отдела", r.text
    pv = client.post(f"{API}/rooms/{rid}/manage/delivery-preview", json={"mail_delivery": {"enabled": True, "materials": ["protocol"], "recipients": {"leaders": True}}})
    assert [x["email"] for x in pv.json()["recipients"]] == ["bob@corp.test"], pv.text
    room = make_room(client, name="Вне группы", moderators=[_user(directory, "bob")])
    login(client, "bob")
    assert client.patch(f"{API}/rooms/{room['id']}/manage", json={"moderators": []}).status_code == 422, "без группы последнего руководителя убрать нельзя"
