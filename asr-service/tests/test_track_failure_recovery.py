"""Сбой конвейера одной дорожки и недоступность Redis не должны оставлять встречу без стенограммы (аудит 2026-12-14)."""
import asyncio

import pytest

import app.worker as wk
from app.config import AsrSettings
from app.pipeline_health import HEALTH, PipelineHealth
from app.publisher import SegmentPublisher
from app.worker import RoomWorker, SessionInfo


def test_track_failure_does_not_make_service_unready():
    h = PipelineHealth()
    h.ok("vad")
    h.track_failed(RuntimeError("onnx boom"))
    s = h.snapshot()
    assert s["ready"] is True and s["track_failures"] == 1 and "onnx boom" in s["last_track_error"]


async def test_failed_pipeline_is_forgotten_and_restarted(monkeypatch):
    runs: list[str] = []

    class FlakyPipeline:
        def __init__(self, **kw):
            self.identity = kw["identity"]

        async def run(self, frames):
            runs.append(self.identity)
            if len(runs) == 1:
                raise RuntimeError("vad crashed")
            await asyncio.sleep(30)

    monkeypatch.setattr(wk, "ParticipantPipeline", FlakyPipeline)
    monkeypatch.setattr(wk, "segmenter_config", lambda s: None)
    real_call_later = asyncio.get_running_loop().call_later
    monkeypatch.setattr(asyncio.get_running_loop(), "call_later", lambda d, cb: real_call_later(0, cb))
    before = HEALTH.snapshot()
    w = RoomWorker(AsrSettings(), SessionInfo(meeting_id="mid", room_name="m-abc"), None, None, None)  # type: ignore[arg-type]
    w.connected = True
    w._start_stream(None, object(), "sid1", "u-aaa")  # noqa: SLF001
    for _ in range(5):
        await asyncio.sleep(0)
    assert runs == ["u-aaa", "u-aaa"]                         # перезапущен после сбоя
    assert set(w._streams) == {"sid1"} and w._sid_of == {"u-aaa": "sid1"}  # noqa: SLF001
    after = HEALTH.snapshot()
    assert after["track_failures"] == before["track_failures"] + 1
    assert after["ready"] == before["ready"]                  # одна дорожка не переводит службу в «не готова»
    await w._drain_streams()  # noqa: SLF001


async def test_restarts_are_limited(monkeypatch):
    class Broken:
        def __init__(self, **kw):
            pass

        async def run(self, frames):
            raise RuntimeError("always")

    monkeypatch.setattr(wk, "ParticipantPipeline", Broken)
    monkeypatch.setattr(wk, "segmenter_config", lambda s: None)
    real_call_later = asyncio.get_running_loop().call_later
    monkeypatch.setattr(asyncio.get_running_loop(), "call_later", lambda d, cb: real_call_later(0, cb))
    w = RoomWorker(AsrSettings(), SessionInfo(meeting_id="mid", room_name="m-abc"), None, None, None)  # type: ignore[arg-type]
    w.connected = True
    w._start_stream(None, object(), "sid1", "u-aaa")  # noqa: SLF001
    for _ in range(20):
        await asyncio.sleep(0)
    assert w._restarts["sid1"] == wk.TRACK_RESTARTS and not w._streams  # noqa: SLF001


class FlakyRedis:
    def __init__(self):
        self.down = True
        self.rows: list[dict] = []

    async def xadd(self, stream, fields, **kw):
        if self.down:
            raise ConnectionError("redis restarting")
        self.rows.append(fields)


@pytest.mark.parametrize("n", [3])
async def test_segments_wait_for_redis_in_order(n):
    r = FlakyRedis()
    pub = SegmentPublisher(r, lambda: None)  # type: ignore[arg-type]
    for i in range(n):
        pub._backlog.append({"text": str(i)})  # noqa: SLF001
        await pub.flush()
    assert pub.backlog == n and not r.rows               # Redis лежит: текст не потерян
    r.down = False
    await pub.flush()
    assert [x["text"] for x in r.rows] == ["0", "1", "2"] and pub.backlog == 0
