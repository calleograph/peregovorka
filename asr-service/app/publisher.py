"""Публикация результатов в Redis (контракт: docs/ASR_CONTRACT.md)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone

from redis.asyncio import Redis

from .inference import JobResult
from .providers.base import ModelInfo

log = logging.getLogger("asr.publisher")

SEGMENTS_STREAM = "asr:segments"
HEARTBEAT_KEY = "asr:heartbeat"
BACKLOG_MAX = 5000      # реплик в памяти, пока Redis недоступен (~1 МБ); сверх — теряются самые старые, счётчик lost


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds")


class SegmentPublisher:
    def __init__(self, redis: Redis, model_info: Callable[[], ModelInfo]):
        self._r = redis
        self._model_info = model_info
        self._awaiting_first: set[str] = set()  # встречи, где ещё не было ни одной реплики
        # Распознанный текст, который не удалось записать в Redis: раньше терялся при перезапуске Redis
        self._backlog: deque[dict] = deque()
        self._flush_lock = asyncio.Lock()       # публикация и пульс не дописывают одну реплику дважды
        self.lost = 0

    async def record_timing(self, name: str, ms: float) -> None:
        """Метрика времени для админки (Redis-список timings:<имя>, те же правила, что у backend/services/timings.py)."""
        try:
            if not (0 <= ms <= 600_000):
                return
            k = f"timings:{name}"
            await self._r.lpush(k, f"{ms:.0f}")
            await self._r.ltrim(k, 0, 199)
            await self._r.expire(k, 86400)
        except Exception:  # noqa: BLE001 — метрики не должны ломать распознавание
            log.debug("timing не записан", extra={"name": name})

    def expect_first_segment(self, meeting_id: str) -> None:
        self._awaiting_first.add(meeting_id)

    async def publish(self, jr: JobResult) -> None:
        job, seg = jr.job, jr.job.segment
        if job.meeting_id in self._awaiting_first:  # задержка холодного пути: конец реплики → она опубликована
            self._awaiting_first.discard(job.meeting_id)
            await self.record_timing("asr_first_segment_ms", (time.time() - seg.ended_at) * 1000)
        fields = {
            "segment_uid": str(uuid.uuid4()),
            "meeting_id": job.room_name,  # m-<uuid hex>; backend разбирает оба формата
            "identity": job.identity,
            "started_at": _iso(seg.started_at),
            "ended_at": _iso(seg.ended_at),
            "text": jr.result.text,
            "language": jr.result.language or "",
            "model": json.dumps(self._model_info().as_dict()),
            "duration_ms": str(int(seg.duration_s * 1000)),
            "infer_ms": str(jr.infer_ms),
            "queue_ms": str(jr.queue_ms),
        }
        if len(self._backlog) >= BACKLOG_MAX:
            self._backlog.popleft()
            self.lost += 1
        self._backlog.append(fields)
        await self.flush()

    @property
    def backlog(self) -> int:
        return len(self._backlog)

    async def flush(self) -> None:
        """Дописать отложенные реплики по порядку; при ошибке Redis оставить их до следующей попытки (публикация или пульс)."""
        async with self._flush_lock:
            while self._backlog:
                try:
                    await self._r.xadd(SEGMENTS_STREAM, self._backlog[0], maxlen=100_000, approximate=True)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.warning("Redis недоступен: реплики ждут записи", extra={"backlog": len(self._backlog), "lost": self.lost, "error": type(exc).__name__})
                    return
                self._backlog.popleft()


async def heartbeat_loop(redis: Redis, snapshot: Callable[[], dict], interval: float = 10.0, ttl: int = 30,
                         publisher: SegmentPublisher | None = None) -> None:
    while True:
        try:
            if publisher is not None and publisher.backlog:
                await publisher.flush()
            await redis.set(HEARTBEAT_KEY, json.dumps(snapshot()), ex=ttl)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.warning("Не удалось записать heartbeat")
        await asyncio.sleep(interval)
