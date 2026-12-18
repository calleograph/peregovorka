"""Смена адреса сервера: вход по новому имени через HTTPS, адрес LiveKit по имени страницы, адрес для ссылок при пропаже имени из DNS."""
from __future__ import annotations

import asyncio

import pytest
from fakeredis import FakeAsyncRedis

from app.config import Settings, origin_allowed, same_origin_https
from app.services.selfaddr import SelfAddress, livekit_url

OLD = "https://meet.example.org"
NEW = "https://p.example.net"


@pytest.mark.parametrize(("origin", "host", "ok"), [
    (NEW, "p.example.net", True),
    ("https://P.Example.net", "p.example.net:443", True),
    ("https://p.example.net:8443", "p.example.net:8443", True),
    ("https://p.example.net:8443", "p.example.net", False),
    ("http://p.example.net", "p.example.net", False),          # по HTTP имя не подтверждено сертификатом
    (NEW, "evil.example", False),
    (NEW, "p.example.net/x", False),
    (NEW, "user@p.example.net", False),
    (NEW, None, False),
    ("null", "p.example.net", False),
])
def test_same_origin_https(origin, host, ok):
    assert same_origin_https(origin, host) is ok


def test_new_name_accepted_unless_strict():
    s = Settings(app_public_url=OLD)
    assert origin_allowed(NEW, s, "p.example.net")
    assert not origin_allowed(NEW, s, "meet.example.org")       # чужая страница, запрос на наш адрес — межсайтовый
    assert not origin_allowed(NEW, s)
    assert not origin_allowed(NEW, Settings(app_public_url=OLD, strict_origins=True), "p.example.net")


def test_login_by_new_name_works_and_is_remembered(client):
    r = client.post("/api/v1/auth/login", json={"login": "alice", "password": "alice-pass"}, headers={"Origin": NEW, "Host": "p.example.net"})
    assert r.status_code == 200
    seen = asyncio.run(_seen(client.app.state.selfaddr))
    assert [x["origin"] for x in seen] == [NEW]
    bad = client.post("/api/v1/auth/login", json={"login": "alice", "password": "alice-pass"}, headers={"Origin": NEW, "Host": "testserver"})
    assert bad.status_code == 403


async def _seen(sa):
    return await sa.seen()


class _H(dict):
    def get(self, k, d=None):
        return super().get(k.lower(), d)


def test_livekit_url_follows_page_name_only_on_same_address():
    s = Settings(app_public_url=OLD, livekit_public_url=OLD.replace("https", "wss") + "/livekit")
    assert livekit_url(s, _H(origin=NEW, host="p.example.net")) == "wss://p.example.net/livekit"
    assert livekit_url(s, _H(origin=OLD, host="meet.example.org")) == "wss://meet.example.org/livekit"
    assert livekit_url(s, _H(host="p.example.net")) == s.livekit_public_url                 # не браузер — как в настройках
    assert livekit_url(s, _H(origin=NEW, host="evil.example")) == s.livekit_public_url
    other = Settings(app_public_url=OLD, livekit_public_url="wss://rtc.example.org/livekit")
    assert livekit_url(other, _H(origin=NEW, host="p.example.net")) == other.livekit_public_url


def test_links_move_to_last_login_address_when_main_name_disappears():
    async def run():
        sa = SelfAddress(Settings(app_public_url=OLD), FakeAsyncRedis(decode_responses=True))
        await sa.note(NEW, "p.example.net")
        await sa.note(OLD, "meet.example.org")                    # основной адрес не запоминается
        answers = {"meet.example.org": False, "p.example.net": True}

        async def resolves(host):
            return answers[host]
        sa._resolves = resolves  # noqa: SLF001
        await sa.check()
        assert sa.base == OLD and sa.misses == 1                 # одного ответа мало
        await sa.check()
        assert sa.state == "gone" and sa.base == NEW and sa.origin == NEW
        answers["meet.example.org"] = None                        # сбой DNS ничего не меняет
        await sa.check()
        assert sa.base == NEW
        answers["meet.example.org"] = True
        await sa.check()
        assert sa.state == "ok" and sa.base == OLD
        assert [x["origin"] for x in (await sa.view())["seen"]] == [NEW]
    asyncio.run(run())
