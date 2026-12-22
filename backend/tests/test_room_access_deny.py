"""Кто может входить и кому вход закрыт — у комнаты и у группы комнат: запрет сильнее разрешения, группа сильнее комнаты,
администратора и руководителей запрет не касается, гостевая ссылка живёт по своим правилам."""
from __future__ import annotations

from .conftest import OTHER_GROUP, STAFF_GROUP, login, make_room
from .test_collab_guests import guest_join

API = "/api/v1"
G = f"{API}/room-groups"
STAFF = {"subject_type": "group", "subject_ref": STAFF_GROUP}


def _user(directory, name):
    return {"subject_type": "user", "subject_ref": directory.users[name][1].ad_guid, "display_name": name}


def _can(client, who: str, room: dict) -> bool:
    login(client, who)
    listed = room["id"] in {r["id"] for r in client.get(f"{API}/rooms").json()}
    resolve = client.get(f"{API}/rooms/resolve/{room['slug']}")
    join = client.post(f"{API}/rooms/{room['id']}/join", json={})
    assert listed == (resolve.status_code == 200) == (join.status_code == 200), (who, listed, resolve.status_code, join.status_code)
    if not listed:   # закрытая комната существует: спокойная общая фраза, без причины
        assert resolve.status_code == 403 and resolve.json()["detail"] == "Нет доступа к этой комнате."
        assert join.status_code == 403 and join.json()["detail"]["code"] == "no_access", join.text
    return listed


def test_room_deny_beats_allow_but_not_admins_or_leaders(client, directory):
    room = make_room(client, name="Совет", acl=[STAFF], deny=[_user(directory, "bob")])
    assert [d["display_name"] for d in room["deny"]] == ["bob"]
    assert _can(client, "alice", room) and not _can(client, "bob", room) and _can(client, "root", room)

    login(client, "root")                               # запрет всей группы, но bob — руководитель: входит
    r = client.patch(f"{API}/admin/rooms/{room['id']}", json={"deny": [STAFF], "moderators": [_user(directory, "bob")]})
    assert r.status_code == 200 and r.json()["deny"][0]["subject_ref"] == STAFF_GROUP
    assert not _can(client, "alice", room) and _can(client, "bob", room)

    login(client, "bob")                                # руководитель снимает запрет в «Настройках комнаты»
    r = client.patch(f"{API}/rooms/{room['id']}/manage", json={"deny": []})
    assert r.status_code == 200 and r.json()["deny"] == []
    assert _can(client, "alice", room)


def test_unknown_room_still_looks_unknown(client):
    login(client, "alice")
    assert client.get(f"{API}/rooms/resolve/no-such-room").status_code == 404
    off = make_room(client, name="Выключена", is_enabled=False)
    login(client, "alice")
    assert client.get(f"{API}/rooms/resolve/{off['slug']}").status_code == 404, "выключенная комната не раскрывается"


def test_group_is_a_gate_for_its_rooms_and_opens_rooms_without_own_list(client, directory):
    login(client, "root")
    g = client.post(G, json={"name": "Бухгалтерия"}).json()
    own = make_room(client, name="Со своим списком", acl=[STAFF], group_id=g["id"])
    bare = make_room(client, name="Без списка", acl=[], group_id=g["id"])
    assert not _can(client, "alice", bare), "без списка группы пустой список комнаты — только администраторы"

    login(client, "root")
    r = client.put(f"{G}/{g['id']}/members", json={"allow": [_user(directory, "alice"), {**_user(directory, "carol")}]})
    assert r.status_code == 200 and sorted(a["display_name"] for a in r.json()["access"]) == ["alice", "carol"]
    assert _can(client, "alice", own) and _can(client, "alice", bare), "комната без своего списка открыта всем, кого пускает группа"
    assert not _can(client, "bob", own), "bob есть в списке комнаты, но не в списке группы: группа сильнее"
    assert not _can(client, "carol", own) and _can(client, "carol", bare), "свой список комнаты сужает круг допущенных группой"
    login(client, "bob")
    assert client.get(G).json() == [] and client.get(f"{G}/{g['id']}").status_code == 404

    login(client, "root")                               # запрет группы: alice не входит ни в одну комнату группы
    client.put(f"{G}/{g['id']}/members", json={"deny": [_user(directory, "alice")], "owners": [_user(directory, "bob")]})
    assert not _can(client, "alice", own) and not _can(client, "alice", bare)
    login(client, "alice")
    assert client.get(G).json() == []
    assert _can(client, "bob", own) and _can(client, "bob", bare), "владелец группы входит всегда"


def test_only_admin_and_owner_edit_group_access(client, directory):
    login(client, "root")
    g = client.post(G, json={"name": "Проект"}).json()
    client.put(f"{G}/{g['id']}/members", json={"owners": [_user(directory, "bob")], "operators": [_user(directory, "alice")]})
    login(client, "alice")
    assert client.put(f"{G}/{g['id']}/members", json={"deny": [STAFF]}).status_code == 404, "оператор не меняет вход в группу"
    login(client, "bob")
    r = client.put(f"{G}/{g['id']}/members", json={"deny": [{"subject_type": "group", "subject_ref": OTHER_GROUP}]})
    assert r.status_code == 200 and [(a["effect"], a["subject_ref"]) for a in r.json()["access"]] == [("deny", OTHER_GROUP)]
    assert [m["role"] for m in r.json()["members"]] == ["owner", "operator"], "люди группы не теряются при правке входа"
    r = client.put(f"{G}/{g['id']}/members", json={"operators": []})
    assert [a["effect"] for a in r.json()["access"]] == ["deny"], "вход не теряется при правке людей"


def test_guest_link_ignores_employee_lists(client, directory):
    room = make_room(client, guest_access_enabled=True, acl=[STAFF], deny=[STAFF])
    login(client, "alice")
    client.post(f"{API}/rooms/{room['id']}/join", json={})          # встречу начинает руководитель/админ — здесь админ ниже
    login(client, "root")
    assert client.post(f"{API}/rooms/{room['id']}/join", json={}).status_code == 200
    g = guest_join(client, room["guest_token"])
    assert g.status_code == 200, g.text


def test_ldap_check_recognizes_a_read_only_domain_controller():
    """Подсказка при входе «старый пароль работает, новый — нет»: Переговорка паролей не хранит, их копии держит RODC."""
    from app.auth.directory import is_rodc

    class Conn:
        def __init__(self, ntds_attrs):
            self.ntds_attrs, self.response = ntds_attrs, []

        def search(self, base, flt, search_scope=None, attributes=()):
            attr = attributes[0]
            vals = {"dsServiceName": ["CN=NTDS Settings,CN=DC2,CN=Servers,CN=Site,CN=Sites,CN=Configuration,DC=corp,DC=test"]} if base == "" else self.ntds_attrs
            self.response = [{"attributes": {attr: vals.get(attr, [])}}]
            return True

    assert is_rodc(Conn({"msDS-isRODC": ["TRUE"]})) is True
    assert is_rodc(Conn({"msDS-isRODC": [True]})) is True
    assert is_rodc(Conn({"msDS-isRODC": ["FALSE"]})) is False
    assert is_rodc(Conn({})) is False


def test_upcoming_list_applies_the_group_lists_too(client, directory):
    from .test_upcoming import _item, _schedule
    j, _h, _b = _schedule(client)
    assert _item(client, "bob", j["id"])["can_join"]
    login(client, "root")
    g = client.post(G, json={"name": "Совещания"}).json()
    assert client.patch(f"{API}/admin/rooms/{j['id']}", json={"group_id": g["id"]}).status_code == 200
    client.put(f"{G}/{g['id']}/members", json={"deny": [_user(directory, "bob")]})
    it = _item(client, "bob", j["id"])
    assert it is None or not it["can_join"], "кнопка «Войти» в «Ближайших» не обещает вход, который сервер отклонит"
