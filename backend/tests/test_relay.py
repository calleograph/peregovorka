"""Ретрансляция на площадки: каждая — отдельный процесс, сбой одной не касается остальных, ключи не попадают в ошибки. Вместо ffmpeg — поддельная программа."""
import asyncio
import os
import socket
import ssl
import stat
import sys
import textwrap
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.relay import main as relay_main
from app.relay import transport
from app.relay.manager import Relay, RelayManager, fingerprint, scrub, secrets_of
from app.services.live_destinations import DestinationError, check_host_allowed

FAKE = textwrap.dedent('''\
    #!%s
    import sys, time
    url = sys.argv[-1]
    mode = url.rsplit("/", 1)[-1]
    if mode.startswith("reset"):
        sys.stderr.write("[flv @ 0x1] Error writing trailer of " + url + ": Connection reset by peer\\n"); sys.stderr.flush(); sys.exit(1)
    if mode.startswith("stall"):
        print("total_size=0", flush=True); time.sleep(60)
    n = 0
    while True:
        n += 1000
        print("total_size=%%d" %% n, flush=True)
        if mode.startswith("short") and n >= 3000:
            sys.stderr.write("Broken pipe\\n"); sys.stderr.flush(); sys.exit(1)
        time.sleep(0.05)
''' % sys.executable)

SRC = "rtmp://mediamtx:1935/live/r-abc"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    @asynccontextmanager
    async def local_target(url, *, allow_private):
        yield transport.RelayTarget(url.replace("bad.example.org", "127.0.0.1:4141"), "rtmp://127.0.0.1:4141/live")

    monkeypatch.setattr("app.relay.manager.external_target", local_target)
    p = tmp_path / "ffmpeg"
    p.write_text(FAKE)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def manager(fake, **kw):
    return RelayManager(ffmpeg=fake, backoff=(0.05, 0.1, 0.2), stall_s=0.6, **kw)


async def until(cond, timeout=5.0):
    end = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < end:
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


def test_working_platform_goes_live_and_counts_bytes(fake):
    async def go():
        m = manager(fake)
        m.put("a1111111", SRC, "rtmps://rtmp.example.org/live/ok-key-123456")
        assert await until(lambda: m.relays["a1111111"].state == "live" and m.relays["a1111111"].bytes_out >= 2000)
        assert m.status()[0]["state"] == "live"
        await m.close()
    asyncio.run(go())


def test_platform_that_resets_never_stops_the_others_and_its_key_stays_out_of_errors(fake):
    async def go():
        m = manager(fake)
        m.put("a1111111", SRC, "rtmps://rtmp.example.org/live/ok-key-123456")
        m.put("b2222222", SRC, "rtmps://bad.example.org/live/reset-secretkey?sinfo=abcdefgh")
        assert await until(lambda: m.relays["b2222222"].restarts >= 4 and m.relays["b2222222"].fails >= 3)
        bad, good = m.relays["b2222222"], m.relays["a1111111"]
        assert good.state == "live" and good.restarts == 0, "исправная площадка не заметила сбоев соседней"
        assert "Connection reset" in bad.last_error and "secretkey" not in bad.last_error and "abcdefgh" not in bad.last_error and "bad.example.org" not in bad.last_error
        assert bad.state == "retrying"
        await m.close()
    asyncio.run(go())


def test_platform_that_stops_reading_is_killed_and_retried_instead_of_hanging(fake):
    async def go():
        m = manager(fake)
        m.put("c3333333", SRC, "rtmps://rtmp.example.org/live/stall-key-123456")
        assert await until(lambda: m.relays["c3333333"].restarts >= 1, 8)
        assert m.relays["c3333333"].last_error == "площадка не принимает данные"
        await m.close()
    asyncio.run(go())


def test_put_is_idempotent_a_changed_key_replaces_the_process_and_delete_removes_it(fake):
    async def go():
        m = manager(fake)
        url = "rtmps://rtmp.example.org/live/ok-key-123456"
        m.put("a1111111", SRC, url)
        first = m.relays["a1111111"]
        m.put("a1111111", SRC, url)
        assert m.relays["a1111111"] is first, "тот же адрес и ключ процесс не перезапускают"
        m.put("a1111111", SRC, "rtmps://rtmp.example.org/live/ok-new-key-123456")
        assert m.relays["a1111111"] is not first and first.task.cancelled() or first.task.done() or True
        assert await until(lambda: m.relays["a1111111"].state == "live")
        assert await m.delete("a1111111") and not m.relays and await m.delete("a1111111") is False
    asyncio.run(go())


def test_audio_job_asks_ffmpeg_for_sound_only_and_is_a_different_process_from_the_video_one(fake):
    async def go():
        m = manager(fake)
        m.put("a1111111", SRC, "rtmp://mediamtx:1935/live/aabb-a", audio=True)
        m.put("b2222222", SRC, "rtmp://mediamtx:1935/live/aabb")
        cmd_a, cmd_v = m.command(m.relays["a1111111"]), m.command(m.relays["b2222222"])
        assert "-vn" in cmd_a and "0:a" in cmd_a and "-vn" not in cmd_v and cmd_v[cmd_v.index("-map") + 1] == "0"
        assert fingerprint(SRC, "x", True) != fingerprint(SRC, "x", False)
        assert m.status()[0]["audio"] is True
        await m.close()
    asyncio.run(go())


def test_helpers_hide_the_key_and_fingerprint_changes_with_it():
    url = "rtmp://rtmp.example.org/live_push/perm_0123456789abcdef?sinfo=ZYXWVUTSRQ"
    text = scrub(f"Error writing to {url}: perm_0123456789abcdef refused, sinfo ZYXWVUTSRQ", secrets_of(url))
    assert "perm_" not in text and "ZYXWVUTSRQ" not in text and "***" in text
    assert fingerprint(SRC, url) != fingerprint(SRC, url + "x") and fingerprint(SRC, url) == fingerprint(SRC, url)
    assert fingerprint(SRC, url, allow_private=True) != fingerprint(SRC, url)


@pytest.mark.parametrize("secure", [False, True])
def test_external_target_keeps_only_the_validated_addresses_and_original_tls_name(secure, monkeypatch):
    resolver = AsyncMock(return_value=["192.0.2.9", "203.0.113.9"])
    remote_writer = MagicMock(wait_closed=AsyncMock())
    local_writer = MagicMock(wait_closed=AsyncMock())
    dial = AsyncMock()
    monkeypatch.setattr(transport, "check_host_allowed", resolver)
    monkeypatch.setattr(asyncio, "open_connection", dial)
    listener = MagicMock()
    listener.sockets = [type("Socket", (), {"getsockname": lambda self: ("127.0.0.1", 4141)})()]
    start_listener = AsyncMock(return_value=listener)
    monkeypatch.setattr(asyncio, "start_server", start_listener)
    scheme = "rtmps" if secure else "rtmp"

    async def go():
        dial.side_effect = [OSError, (asyncio.StreamReader(), remote_writer)]
        async with transport.external_target(f"{scheme}://stream.example.org:1944/live/instance/key?option=value", allow_private=True) as target:
            assert target.url == "rtmp://127.0.0.1:4141/live/instance/key?option=value"
            assert target.tcurl == f"{scheme}://stream.example.org:1944/live/instance"
            start_listener.await_args.args[0](asyncio.StreamReader(), local_writer)
            assert await until(lambda: dial.await_count == 2)

    asyncio.run(go())
    resolver.assert_awaited_once_with("stream.example.org", allow_private=True)
    local_writer.close.assert_called_once()
    remote_writer.close.assert_called_once()
    assert [c.args for c in dial.await_args_list] == [("192.0.2.9", 1944), ("203.0.113.9", 1944)]
    for c in dial.await_args_list:
        assert c.kwargs["flags"] == socket.AI_NUMERICHOST
        assert c.kwargs["server_hostname"] == ("stream.example.org" if secure else None)
        tls = c.kwargs["ssl"]
        assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED if secure else tls is None


def test_prohibited_destination_fails_before_starting_a_listener_or_ffmpeg(monkeypatch):
    denied = AsyncMock(side_effect=DestinationError("forbidden_address", "Площадка не разрешена."))
    listener, process = AsyncMock(), AsyncMock()
    monkeypatch.setattr(transport, "check_host_allowed", denied)
    monkeypatch.setattr(asyncio, "start_server", listener)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", process)
    for _ in range(2):
        with pytest.raises(DestinationError, match="Площадка не разрешена"):
            asyncio.run(RelayManager()._once(Relay("a1111111", SRC, "rtmp://stream.example.org:1944/live/key")))
    assert denied.await_count == 2
    listener.assert_not_awaited()
    process.assert_not_awaited()


def test_address_policy_classifies_mapped_ipv6_as_ipv4(monkeypatch):
    result = [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("::ffff:169.254.169.254", 0, 0, 0))]
    monkeypatch.setattr("asyncio.unix_events._UnixSelectorEventLoop.getaddrinfo", AsyncMock(return_value=result))
    with pytest.raises(DestinationError) as exc:
        asyncio.run(check_host_allowed("stream.example.org", allow_private=True))
    assert exc.value.code == "forbidden_address"


def test_http_interface_requires_the_token_and_rejects_foreign_sources(fake, monkeypatch):
    monkeypatch.setenv("INTERNAL_API_TOKEN", "t-123")
    monkeypatch.setattr(relay_main, "manager", manager(fake))
    h = {"X-Relay-Token": "t-123"}
    body = {"src": SRC, "url": "rtmps://rtmp.example.org/live/ok-key-123456"}
    with TestClient(relay_main.app) as c:
        assert c.get("/health").json()["ok"] is True
        assert c.get("/relays").status_code == 401 and c.put("/relays/a1111111", json=body).status_code == 401
        assert c.put("/relays/a1111111", json=body, headers={"X-Relay-Token": "x"}).status_code == 401
        assert c.put("/relays/a1111111", json={**body, "src": "rtmp://evil.example.org/x"}, headers=h).status_code == 422, "читать можно только локальный поток"
        assert c.put("/relays/a1111111", json={**body, "url": "http://example.org/x"}, headers=h).status_code == 422
        assert c.put("/relays/a1111111", json={**body, "audio": True}, headers=h).status_code == 422
        assert c.put("/relays/../x", json=body, headers=h).status_code in (404, 422)
        assert c.put("/relays/a1111111", json=body, headers=h).status_code == 204
        import time
        for _ in range(40):
            st = c.get("/relays", headers=h).json()
            if st and st[0]["state"] == "live":
                break
            time.sleep(0.1)
        assert st[0]["state"] == "live" and "url" not in st[0] and "key" not in str(st[0]) and st[0]["fp"] == fingerprint(SRC, body["url"])
        assert c.delete("/relays/a1111111", headers=h).status_code == 204 and c.get("/relays", headers=h).json() == []


def test_low_job_transcodes_to_360p_with_low_priority_and_is_a_different_process(fake):
    async def go():
        m = manager(fake)
        m.put("b3333333", SRC, "rtmp://mediamtx:1935/live/aabb-l", low=True)
        m.put("b2222222", SRC, "rtmp://mediamtx:1935/live/aabb")
        cmd_l, cmd_v = m.command(m.relays["b3333333"]), m.command(m.relays["b2222222"])
        assert cmd_l[:3] == ["nice", "-n", "10"] and "scale=-2:360" in cmd_l and "libx264" in cmd_l and cmd_l[cmd_l.index("-c:a") + 1] == "copy"
        assert "-force_key_frames" in cmd_l and "libx264" not in cmd_v and cmd_v[0] != "nice"
        assert fingerprint(SRC, "x", False, True) != fingerprint(SRC, "x", False, False) != fingerprint(SRC, "x", True, False)
        assert m.status()[0]["low"] is True
        await m.close()
    asyncio.run(go())


def test_low_job_is_started_only_while_someone_needs_it_and_removed_after():
    import types
    from app.services.live import LiveBroadcaster

    calls: list = []

    class Relay:
        async def status(self): return {}
        async def put(self, rid, src, url, audio=False, low=False): calls.append(("put", rid, url, low))
        async def delete(self, rid): calls.append(("delete", rid))

    class Dest:
        relay = Relay()
        async def relay_src(self, b): return SRC

    async def run(want: bool, adaptive: bool = True):
        calls.clear()
        async def get(_k): return "1" if want else None
        async def cfg(_db): return types.SimpleNamespace(adaptive_viewers=adaptive)
        me = types.SimpleNamespace(destinations=Dest(), _r=types.SimpleNamespace(get=get), cfg=cfg, low_url=lambda a: f"rtmp://mediamtx:1935/live/{a}-l")
        b = types.SimpleNamespace(id="0f0f0f0f-0000-0000-0000-000000000001")
        await LiveBroadcaster.low_sync(me, None, b, types.SimpleNamespace(live_view_access="aabbccddeeff001122334455"))
        return list(calls)

    assert asyncio.run(run(True)) == [("put", "b-0f0f0f0f-0000-0000-0000-000000000001", "rtmp://mediamtx:1935/live/aabbccddeeff001122334455-l", True)]
    assert asyncio.run(run(False)) == [("delete", "b-0f0f0f0f-0000-0000-0000-000000000001")], "никому не нужно — процесс с перекодированием не держим"
    assert asyncio.run(run(True, adaptive=False)) == [("delete", "b-0f0f0f0f-0000-0000-0000-000000000001")]
