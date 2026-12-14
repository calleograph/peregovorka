"""Воркер одной LiveKit-комнаты (= встречи): скрытый служебный участник.

 * входит в комнату с identity asr-<meeting> и грантом hidden (в списке участников невидим);
 * auto_subscribe выключен: подписка вручную ТОЛЬКО на микрофонные аудиотреки пользователей;
 * на каждый трек — отдельный rtc.AudioStream и отдельный ParticipantPipeline
   (поэтому «кто говорит» = identity трека, диаризация микса не нужна).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import numpy as np

from .audio.vad import VadFactory
from .config import AsrSettings
from .inference import InferenceQueue
from .runtime_config import segmenter_config
from .pipeline_health import HEALTH
from .pipeline import Flags, ParticipantPipeline, is_user_microphone_track
from .publisher import SegmentPublisher

log = logging.getLogger("asr.worker")
TRACK_RESTARTS = 3                                 # перезапусков конвейера одной дорожки после ошибки


@dataclass(frozen=True)
class SessionInfo:
    meeting_id: str
    room_name: str
    room_id: str = ""
    transcribe: bool = True
    record_audio: bool = False
    started_at: float = 0.0  # unix-время команды start от backend (для метрики asr_join_ms)
    e2ee_key: str = field(default="", repr=False)   # ключ сквозного шифрования встречи (режим «доверенный компонент»): без него звук зашифрованной встречи не расшифровать


class RoomWorker:
    def __init__(self, settings: AsrSettings, info: SessionInfo, queue: InferenceQueue,
                 publisher: SegmentPublisher, vad_factory: VadFactory):
        self._s = settings
        self.info = info
        self._queue = queue
        self._publisher = publisher
        self._vad_factory = vad_factory
        self.flags = Flags(transcribe=info.transcribe, record_audio=info.record_audio)
        self._room = None
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._streams: dict[str, asyncio.Task] = {}  # track sid -> задача конвейера
        self._sid_of: dict[str, str] = {}             # identity -> sid его текущего микрофонного трека: один конвейер на участника
        self._closing: set[asyncio.Task] = set()  # отменённые, но ещё не завершённые конвейеры
        self._restarts: dict[str, int] = {}        # sid -> число перезапусков после сбоя конвейера
        self._joined_once = False
        self.connected = False

    def set_flags(self, transcribe: bool, record_audio: bool) -> None:
        """Пауза/возобновление записи без переподключения; при включении — подписка на уже опубликованные микрофоны."""
        self.flags.transcribe, self.flags.record_audio = transcribe, record_audio
        room = self._room
        if room is not None and self.flags.any and self.connected:
            from livekit import rtc  # noqa: PLC0415

            for p in room.remote_participants.values():
                for pub in p.track_publications.values():
                    self._maybe_subscribe(rtc, pub, p)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"room-{self.info.room_name}")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- подключение
    def _room_options(self, rtc):  # noqa: ANN001, ANN202
        """Параметры подключения: подписка вручную; если встреча зашифрована сквозным ключом и backend выдал его доверенному компоненту — E2EE с общим ключом
        (из строки-пароля ключ выводится так же, как в браузере: PBKDF2, поэтому звук расшифровывается одинаково)."""
        opts = {"auto_subscribe": False}
        if self.info.e2ee_key:
            opts["e2ee"] = rtc.E2EEOptions(key_provider_options=rtc.KeyProviderOptions(shared_key=self.info.e2ee_key.encode("utf-8")))
        return rtc.RoomOptions(**opts)

    def _token(self) -> str:
        from livekit import api  # noqa: PLC0415

        return (
            api.AccessToken(self._s.livekit_api_key, self._s.livekit_api_secret)
            .with_identity(f"asr-{self.info.room_name}"[:60])
            .with_name("ASR")
            .with_grants(api.VideoGrants(room_join=True, room=self.info.room_name, can_subscribe=True,
                                         can_publish=False, can_publish_data=False, hidden=True))
            .to_jwt()
        )

    async def _run(self) -> None:
        from livekit import rtc  # noqa: PLC0415

        backoff = 2.0
        while not self._stop.is_set():
            room = rtc.Room()
            self._room = room
            disconnected = asyncio.Event()

            @room.on("track_published")
            def _on_published(publication, participant):  # noqa: ANN001
                self._maybe_subscribe(rtc, publication, participant)

            @room.on("track_subscribed")
            def _on_subscribed(track, publication, participant):  # noqa: ANN001
                if is_user_microphone_track(publication.kind, publication.source, participant.identity,
                                            audio_kind=rtc.TrackKind.KIND_AUDIO, mic_source=rtc.TrackSource.SOURCE_MICROPHONE):
                    self._start_stream(rtc, track, publication.sid, participant.identity)

            @room.on("track_unsubscribed")
            def _on_unsubscribed(track, publication, participant):  # noqa: ANN001
                self._stop_stream(publication.sid)

            @room.on("participant_disconnected")
            def _on_pd(participant):  # noqa: ANN001
                for pub in list(participant.track_publications.values()):
                    self._stop_stream(pub.sid)

            @room.on("disconnected")
            def _on_disc(reason=None):  # noqa: ANN001
                disconnected.set()

            try:
                await room.connect(self._s.livekit_internal_url, self._token(), options=self._room_options(rtc))
                self.connected = True
                backoff = 2.0
                join_ms = (time.time() - self.info.started_at) * 1000 if self.info.started_at else None
                log.info("ASR-воркер вошёл в комнату", extra={"room": self.info.room_name,
                                                              "asr_join_ms": round(join_ms) if join_ms is not None else None})
                if not self._joined_once:
                    self._joined_once = True
                    self._publisher.expect_first_segment(self.info.meeting_id)
                    if join_ms is not None:
                        await self._publisher.record_timing("asr_join_ms", join_ms)
                for p in room.remote_participants.values():  # кто уже в комнате
                    for pub in p.track_publications.values():
                        self._maybe_subscribe(rtc, pub, p)
                await disconnected.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Ошибка комнаты LiveKit, повтор", extra={"room": self.info.room_name, "error": type(exc).__name__})
            finally:
                self.connected = False
                # Порядок важен для нативных (FFI) ресурсов LiveKit: сначала ДОЖИДАЕМСЯ закрытия всех аудиопотоков и
                # конвейеров, и только потом освобождаем комнату; уже отключённую комнату повторно не отключаем.
                await self._drain_streams()
                try:
                    if not disconnected.is_set() and (not hasattr(room, "isconnected") or room.isconnected()):
                        await room.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            if self._stop.is_set():
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    # ----------------------------------------------------------------- подписки
    def _maybe_subscribe(self, rtc, publication, participant) -> None:  # noqa: ANN001
        if self.flags.any and is_user_microphone_track(
                publication.kind, publication.source, participant.identity,
                audio_kind=rtc.TrackKind.KIND_AUDIO, mic_source=rtc.TrackSource.SOURCE_MICROPHONE):
            publication.set_subscribed(True)

    def _start_stream(self, rtc, track, sid: str, identity: str) -> None:  # noqa: ANN001
        if sid in self._streams:
            return
        old = self._sid_of.get(identity)
        if old and old != sid:
            # участник переопубликовал микрофон (новый трек), а отписка от старого ещё не пришла: два конвейера одного голоса дали бы двойную стенограмму
            log.info("Новый трек микрофона участника: прежний конвейер остановлен", extra={"room": self.info.room_name, "identity": identity})
            self._stop_stream(old)
        self._sid_of[identity] = sid
        try:
            pipeline = ParticipantPipeline(
                meeting_id=self.info.meeting_id, room_name=self.info.room_name, identity=identity,
                vad_factory=self._vad_factory, seg_cfg=segmenter_config(self._s), queue=self._queue, publisher=self._publisher,
                flags=self.flags, recordings_dir=self._s.recordings_dir)
        except Exception as exc:  # noqa: BLE001 — иначе ошибка тонет в обработчике событий LiveKit, а сервис остаётся «готовым»
            HEALTH.fail("vad", exc)
            return
        HEALTH.ok("vad")

        async def frames() -> AsyncIterator[tuple[np.ndarray, float]]:
            stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1)
            try:
                async for ev in stream:
                    yield np.frombuffer(ev.frame.data, dtype=np.int16).copy(), time.time()
            finally:
                await stream.aclose()

        task = asyncio.create_task(pipeline.run(frames()), name=f"track-{sid}")
        task.add_done_callback(lambda t: self._track_done(t, rtc, track, sid, identity))
        self._streams[sid] = task
        log.info("Начата транскрибация трека", extra={"room": self.info.room_name, "identity": identity})

    def _track_done(self, task: asyncio.Task, rtc, track, sid: str, identity: str) -> None:  # noqa: ANN001
        """Завершившийся сам конвейер убирается из учёта: иначе _start_stream для этого sid молча выходит и участник
        остаётся без стенограммы до переподключения. После ошибки конвейер перезапускается с паузой, не более TRACK_RESTARTS раз."""
        if self._streams.get(sid) is not task:
            return                                   # остановлен штатно (_stop_stream) или уже заменён
        del self._streams[sid]
        if self._sid_of.get(identity) == sid:
            del self._sid_of[identity]
        if task.cancelled() or task.exception() is None:
            return
        HEALTH.track_failed(task.exception())
        n = self._restarts.get(sid, 0)
        if n >= TRACK_RESTARTS or self._stop.is_set():
            log.error("Транскрибация трека остановлена после повторных сбоев",
                      extra={"room": self.info.room_name, "identity": identity, "restarts": n})
            return
        self._restarts[sid] = n + 1

        def restart() -> None:
            if not self._stop.is_set() and self.connected and identity not in self._sid_of:
                self._start_stream(rtc, track, sid, identity)
        asyncio.get_running_loop().call_later(2.0 * (n + 1), restart)

    def _stop_stream(self, sid: str) -> None:
        for ident, cur in list(self._sid_of.items()):
            if cur == sid:
                del self._sid_of[ident]
        task = self._streams.pop(sid, None)
        if task:
            task.cancel()
            self._closing.add(task)
            task.add_done_callback(self._closing.discard)

    async def _drain_streams(self) -> None:
        """Отменить все конвейеры и дождаться их завершения (aclose аудиопотоков выполняется внутри них)."""
        for sid in list(self._streams):
            self._stop_stream(sid)
        pending = list(self._closing)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
