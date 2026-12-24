# Контракт backend ⇄ ASR (Redis)

Backend не импортирует код ASR, ASR не обращается к PostgreSQL. Управление моделями backend выполняет по HTTP, порт 8090 (`api/admin_asr.py`: `models`, `active`, `test`, `compare`). Обмен стенограммой — только
через Redis (пароль из `REDIS_PASSWORD`, сеть проекта).

## Управление: backend → ASR

- Hash `asr:sessions` — активные сессии: поле = `meeting_id`, значение = JSON
  `{"meeting_id","room_name","room_id","transcribe":true,"record_audio":false,"started_at"}`.
  Backend пишет при старте встречи и удаляет при завершении; раз в 10 с ведущий процесс сверяет сессии с базой (потерянные start, stop и смена флагов, `MeetingService.sync_asr`).
  Необязательное поле `e2ee_key` (строка) backend добавляет только для комнат со сквозным шифрованием в режиме «доверенный компонент»: ASR входит в комнату с общим ключом
  (`rtc.E2EEOptions`, PBKDF2) и расшифровывает звук у себя; в режиме «полное E2EE» backend сессию с `transcribe=false, record_audio=false` и без ключа. Ключ живёт одну встречу,
  в логи не пишется (`SessionInfo.e2ee_key` скрыт из repr). См. docs/ENCRYPTION.md.
- Stream `asr:control` — команды (идемпотентны):
  `type=start|stop|config`, `meeting_id`, `room_name`, `payload` (JSON как выше). `config` меняет флаги
  идущей сессии (`transcribe`, `record_audio`) — кнопки «начать/остановить запись».
- ASR при запуске обрабатывает весь hash `asr:sessions` (восстановление после
  рестарта), затем читает `asr:control` (XREAD с запомненной позицией; позиция берётся ДО чтения hash, команды не теряются).

## Результаты: ASR → backend

Stream `asr:segments`, consumer group `backend`. Поля сообщения:

| Поле | Описание |
| --- | --- |
| `segment_uid` | UUID сегмента; уникален, backend дедуплицирует по нему |
| `meeting_id` | идентификатор встречи (из `room_name` = `m-<uuid>`) |
| `identity` | LiveKit identity трека (`u-<uuid>`); по ней backend определяет пользователя |
| `started_at`, `ended_at` | UTC ISO-8601 с миллисекундами |
| `text` | распознанный текст |
| `language` | `ru` и т.п. |
| `model` | JSON `{"provider","name","device","version"}` |
| `duration_ms`, `infer_ms`, `queue_ms` | технические метрики |

Идентичности, начинающиеся с `asr-`, никогда не публикуются как реплики.
Backend подтверждает (`XACK`) сообщение только после записи в БД.

## Heartbeat

ASR раз в 10 с пишет ключ `asr:heartbeat` (JSON: `model_loaded`, `queue_depth`,
`active_meetings`, `version`) с TTL 30 с. Readiness backend учитывает этот ключ.

Счётчики надёжности (с 2026-12-14): `pipeline.track_failures` и `pipeline.last_track_error` — сбои конвейеров отдельных дорожек
(на готовность службы не влияют, дорожка перезапускается до трёх раз); `publish_backlog` — распознанные реплики, ждущие записи
в `asr:segments`, пока Redis недоступен; `publish_lost` — вытесненные из этого буфера (больше 5000). После окончания встречи
backend ждёт до 90 с, пока `queue_depth`, `inference_busy` и `publish_backlog` не станут нулевыми, и только потом выгружает стенограмму.

## Запись аудио (общий том)

При `record_audio=true` ASR дописывает сырой PCM (int16, 16 кГц, моно, без заголовка) в
`$RECORDINGS_DIR/<room_name>/<identity>.pcm`. Backend (тот же uid 10001) по завершении встречи превращает файлы в WAV,
раскладывает по структуре комната/дата/время и удаляет PCM. Файлы короче 1 с отбрасываются.

## Диктовка (сообщения чата)

Звук диктовки идёт **не через LiveKit**, а через Redis (backend — `app/api/dictation.py`, ASR — `app/dictation.py`):

- Stream `asr:dictation:control` — команды `type=start`, `sid` (32 шестнадцатеричных знака), `max_seconds`. ASR читает поток с конца (`$`):
  диктовки, начатые до перезапуска ASR, не возобновляются — backend сообщает пользователю об истечении ожидания.
- Stream `asr:dict:<sid>:in` — звук: поле `pcm` (base64 от PCM int16, 16 кГц, моно; кусками ~100 мс) или `eof=1` (конец). TTL ключа — 10 мин,
  после завершения удаляется.
- Stream `asr:dict:<sid>:out` — результаты: `type=final, seq, text` (фрагмент по паузе; `seq` — номер фрагмента, клиент отбрасывает повтор),
  `type=busy, seq` (очередь заполнена больше чем наполовину — фрагмент не распознаётся, встречи важнее), `type=done, segments, busy, timeout`,
  `type=error, code, message` (`busy` — превышено число одновременных диктовок).
- Нарезка — тот же VAD и `SpeechSegmenter`, распознавание — общая `InferenceQueue`; звук на диск не пишется, текст в журнал не попадает
  (только тайминги, `meeting_id=dictation`). Сведения в heartbeat: `dictation: {active, sessions, rejected, segments, busy}`.
