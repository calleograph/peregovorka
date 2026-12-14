"""Состояние ПОЛНОГО конвейера транскрибации (LiveKit → Silero VAD → модель) — отдельно от «модель загружена».
Ошибка создания обработчика дорожки (например, нет onnxruntime у Silero VAD) раньше терялась в обработчике событий LiveKit, а сервис оставался «healthy» и «готов»."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("asr.pipeline")


class PipelineHealth:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.error: str | None = None
        self.stage: str | None = None
        self.at: float | None = None
        self.checked = False                      # хотя бы одна проверка VAD/обработчика выполнена
        self.track_failures = 0                   # сбои конвейеров отдельных дорожек: не делают сервис «неготовым»
        self.last_track_error: str | None = None

    def ok(self, stage: str = "vad") -> None:
        with self._lock:
            self.checked = True
            if self.error is not None and self.stage == stage:
                log.info("Конвейер транскрибации восстановлен", extra={"stage": stage})
                self.error, self.stage = None, None
            self.at = time.time()

    def fail(self, stage: str, exc: BaseException) -> None:
        msg = f"{type(exc).__name__}: {str(exc)[:200]}"
        with self._lock:
            self.checked, self.error, self.stage, self.at = True, msg, stage, time.time()
        log.error("Конвейер транскрибации не работает", extra={"stage": stage, "error": msg})

    def track_failed(self, exc: BaseException) -> None:
        """Сбой конвейера одного участника. Раньше записывался как fail("pipeline"), который ничто не снимало:
        одна ошибка делала /readyz 503 и показывала «Транскрибация недоступна» во всех комнатах до перезапуска."""
        msg = f"{type(exc).__name__}: {str(exc)[:200]}"
        with self._lock:
            self.track_failures += 1
            self.last_track_error = msg
        log.error("Конвейер дорожки остановлен ошибкой", extra={"error": msg})

    def snapshot(self) -> dict:
        with self._lock:
            return {"ready": self.error is None, "checked": self.checked, "error": self.error, "stage": self.stage, "at": self.at,
                    "track_failures": self.track_failures, "last_track_error": self.last_track_error}


HEALTH = PipelineHealth()
