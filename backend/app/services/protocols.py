"""Протоколы встреч: стенограмма, выгрузка в хранилище, краткий протокол через LLM.

Порядок: материалы встречи → обезличивание (если включено для комнаты или обязательно у администратора) → языковая модель по API.
Обезличивание выполняет встроенная подсистема (app/privacy) на этом сервере; замены согласованы в пределах встречи и нигде не сохраняются.
Выключено — текст уходит в модель без замены имён (это отражается в метаданных `anonymized=false`); пароли, токены и ключи маскируются
всегда (LlmClient.complete). Включено — сбой обработки не останавливает документ: запасной разбор по правилам, предупреждение; исходный текст в модель не уходит.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import profanity
from ..config import Settings
from ..integrations.llm import LlmClient, LlmError, discover_window
from . import llm_stats
from .llm_choice import limit_report, parse_once, resolve_llm
from .extraction import structured_pipeline
from .fact_engine import FactsCache, load_facts
from .job_budget import MAX_S, Budget, JobTimeout
from .llm_gateway import LlmGateway
from ..privacy.engine import Anonymizer, PrivacyError, RulesAnonymizer
from ..privacy.names import NlpUnavailable
from ..privacy.policy import PROFILE_TITLES, build_policy, document_privacy, room_privacy
from ..db import release
from ..models import ConversationMap, GuestParticipant, Meeting, MeetingWhiteboard, Protocol, Recording, TranscriptSegment, User, utcnow
from .api_profiles import ProfileService
from .filestore import AUDIO, BOARDS, CHAT, PROTOCOLS, TRANSCRIPTS, VIDEO, FileStore
from .materials import SOURCES_PROMPT, build_materials, chat_files_map, chat_messages, render_chat
from . import mixdown
from .reconcile import doc_owner, doc_owners
from .recordings import delete_recording_file, drop_pcm, finalize_pcm_files
from .segments import author_name
from .settings import SettingsError, SettingsService
from .manifest import FILENAME as MANIFEST_FILE, classify
from .storage import StorageBackend, StorageError, WEEKDAYS_RU, meeting_relpath, storage_call, storage_down, unique_meeting_dir

DELETE_BACKOFF_S = (60, 300, 900, 3600, 6 * 3600)        # пауза перед повтором удаления файла записи (по номеру попытки; дальше — раз в 6 часов)
log = logging.getLogger("app.protocols")
TEXT_COPIES = ((TRANSCRIPTS, ("protocol.txt",)), (PROTOCOLS, ("official-protocol.md", "summary.md")), (CHAT, ("chat.txt",)), (BOARDS, ("whiteboard.drawio",)))   # что выгружается в хранилище документов

FINALIZE_LOCK_S = 180                    # замок обработки встречи продлевается, пока процесс жив
FINALIZE_GRACE_S = 120                   # столько даём обычному запуску после завершения, прежде чем подбирать встречу
FINALIZE_MAX_ATTEMPTS = 8                # паузы 2, 4, 8, 16 и далее по 30 минут: сбои на время обновления переживаются (отказ хранилища документов — retry_text_exports)
FINALIZE_BATCH = 10
EXPORT_PENDING = "Файл не записан в хранилище документов: выгрузка повторится автоматически."   # отметка готовой строки: по ней её находит retry_text_exports
SHARED_JOBS = ("protocol-", "map-")      # задания, состояние которых видят все процессы (реестр в Redis)
JOB_ALIVE_TTL_S, JOB_BEAT_S = 20, 5
FILES_BUSY_TTL_S = 6 * 3600              # страховка: признак «файлы обрабатываются» упавшего процесса истекает сам


def job_key(name: str) -> str:
    return f"job:alive:{name}"


EXTERNAL_FRAGMENT_CHARS = 12000      # размер фрагмента для структурного режима внешней модели (проходы по фрагментам, а не одним огромным запросом)


class NothingToProcess(SettingsError):
    """В встрече нет ни реплик, ни чата, ни схемы: это штатный случай (пустая встреча), а не сбой — в журнал ошибкой не пишется."""

NAMES_RULE = ("Имена и фамилии участников пиши точно как в списке участников и в подписях реплик; род глаголов при человеке бери из стенограммы, а если он неясен — пиши нейтрально "
              "(«выступил(а)» не нужно: «выступление», «доклад»). Пол людей не угадывай.")
_BASE_PROMPT = "Ты — секретарь совещания. Пиши по-русски, строго по тексту стенограммы, ничего не выдумывай. " + NAMES_RULE
_ANON_HINT = ("В стенограмме персональные и конфиденциальные данные заменены обозначениями (например, «Участник 1», «Иван И.», «Организация 2», «[секрет удалён]») — "
              "сохраняй обозначения как есть и не пытайся их раскрыть.")


def system_prompt(anonymized: bool = True, sources: bool = False) -> str:
    """Общая часть системного промпта. Примеры обозначений даются ТОЛЬКО когда текст действительно обезличен: иначе небольшие модели
    подражают примеру и выдают метки вместо реальных имён (проверено на Qwen3)."""
    return _BASE_PROMPT + ((" " + _ANON_HINT) if anonymized else "") + " Ответ — только текст протокола." + ((" " + SOURCES_PROMPT) if sources else "")


SYSTEM_PROMPT = system_prompt(True)            # прежнее имя (для совместимости)
SYSTEM_PROMPT_WITH_SOURCES = system_prompt(True, True)

# Промежуточный шаг для длинных встреч. Должен ИЗВЛЕКАТЬ, а не переписывать: прежнее «сделай подробные заметки (факты, решения, поручения)» небольшие модели
# выполняли дословным пересказом стенограммы и упирались в лимит длины (проверено на Qwen3 0.6B — вся середина встречи терялась).
NOTES_PROMPT = ("Ты — секретарь совещания. Из фрагмента стенограммы выпиши КРАТКИЙ список: (1) принятые решения; (2) задачи: кто ответственный, что сделать, срок "
                "(если срок не назван — «не указан»); (3) открытые вопросы. Каждый пункт — одна короткая строка своими словами. "
                "НЕ копируй реплики из стенограммы. Ничего не выдумывай (в частности, адреса, версии и числа, которых нет в тексте). Если пунктов нет — напиши «нет». " + NAMES_RULE)
NOTES_ANON_HINT = " Обозначения вроде «Участник 1» или «Иван И.» сохраняй как есть."
NOTES_MAX_EXTERNAL = 8000   # потолок конспекта фрагмента у внешней модели: ≈ 1/12 знаков фрагмента
NOTES_MAX_TOKENS = 600     # хороший список короткий; если модель вместо списка начинает переписывать текст, это видно по обрезке и не тратит минуты на CPU

TRUNCATED_NOTES = ("Конспект фрагмента оборван по лимиту длины{where}: часть решений и сроков может отсутствовать в документе. "
                   "Укажите окно контекста модели в настройках подключения (тогда встреча идёт одним запросом) или выберите модель с большим допустимым ответом.")
TRUNCATED_EXTERNAL = ("Ответ языковой модели оборван по лимиту длины{where}: результат неполный. "
                      "Увеличьте «Максимальную длину ответа» в настройках языковой модели или сократите материалы.")


def format_clock(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%H:%M:%S")


def render_transcript(room_name: str, started: datetime, ended: datetime | None, participants: list[str],
                      segments: list[tuple[datetime, str, str]], tz: ZoneInfo) -> str:
    """Шапка («участвовали …») и далее реплики по времени: [ЧЧ:ММ:СС] Имя: текст."""
    s = started.astimezone(tz)
    head = [
        f"Переговорка: {room_name}",
        f"Дата: {s:%Y-%m-%d} ({WEEKDAYS_RU[s.weekday()]})",
        f"Начало: {s:%H:%M}" + (f" — окончание: {ended.astimezone(tz):%H:%M}" if ended else ""),
        f"Участвовали: {', '.join(participants) if participants else '—'}",
        "",
    ]
    return "\n".join(head + [f"[{format_clock(t, tz)}] {name}: {text}" for t, name, text in segments]) + "\n"


def split_for_llm(text: str, limit: int) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        if size + len(line) > limit and cur:
            parts.append("".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line)
    if cur:
        parts.append("".join(cur))
    return parts


RETRY_PAUSE_S = 2.0          # пауза перед единственным повтором при временном сбое провайдера
TRANSIENT_CODES = ("timeout", "rate_limited", "provider_error", "invalid_response")


async def complete_with_one_retry(llm: LlmClient, *args, **kw):
    """Обращение к модели с единственным повтором ТОЛЬКО при временном сбое провайдера (таймаут, 429, 5xx, обрыв соединения, ошибка в теле ответа). Повторяется именно
    этот запрос — фрагмент или итоговый документ, остальные части не пересылаются. Отказы по ключу, длине, фильтру и пустой ответ сюда не относятся (их разбирает клиент)."""
    try:
        return await llm.complete(*args, **kw)
    except LlmError as exc:
        c = exc.code
        if not (c in TRANSIENT_CODES or c.startswith("transport_") or (c.startswith("http_5"))):
            raise
        llm.stats["transient_retries"] = llm.stats.get("transient_retries", 0) + 1
        log.warning("Временный сбой провайдера — один повтор этого запроса", extra={"code": c})
        await asyncio.sleep(RETRY_PAUSE_S)
        return await llm.complete(*args, **kw)


@dataclass
class PipelineResult:
    text: str = ""
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    parts: int = 1
    truncated: bool = False
    structured: dict = field(default_factory=dict)       # проверенные пункты (темы, решения, поручения с источниками) — только для локального структурного режима
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)            # проверенные ответы модели по фрагментам — для повторного использования другим документом встречи
    diag: dict = field(default_factory=dict)             # сводка генерации для администратора (обращения, повторы, токены, покрытие)


def external_fragment_chars(context_window: int, out_cap: int, limit: int) -> int:
    """Размер фрагмента для структурного режима внешней модели. Контекст известен — весь текст идёт одним запросом, если помещается (русский текст ≈ 2,3 знака на токен с запасом);
    неизвестен — прежние осторожные 12 000 знаков: одним запросом, пока модель не обещала большего окна, документ не отправляем."""
    if context_window and context_window > out_cap + 4000:
        return max(EXTERNAL_FRAGMENT_CHARS, min(limit, int((context_window - out_cap - 2500) * 2.3)))
    return min(limit, EXTERNAL_FRAGMENT_CHARS)


async def run_llm_pipeline(llm: LlmClient, *, kind: str, instruction: str, text: str, limit: int, anonymized: bool,
                           has_sources: bool = False, mixed: bool = False, structured: bool = True, external_structured: bool = False, attendees: dict | None = None,
                           budget: Budget | None = None, cache: FactsCache | None = None, model: str = "", external_limit: int | None = None, out_cap: int | None = None) -> PipelineResult:
    """Текст → (при необходимости заметки по фрагментам) → документ. Каждый ответ проверяется на обрезку по лимиту длины: молча такой результат не проходит."""
    res = PipelineResult()
    if external_structured and structured:
        # Структурный режим: JSON по схеме → проверка и сборка документа кодом; не получилось — обычный режим ниже
        sr = await structured_pipeline(llm, kind=kind, instruction=instruction, text=text, limit=external_limit or min(limit, EXTERNAL_FRAGMENT_CHARS), attendees=attendees,
                                       cache=cache, model=model, cap=out_cap)
        if sr is not None and sr.ok_fragments:
            res.text, res.calls, res.parts = sr.text, sr.calls, sr.parts
            res.prompt_tokens, res.completion_tokens, res.structured = sr.prompt_tokens, sr.completion_tokens, sr.structured
            res.truncated = sr.truncated
            res.warnings += sr.warnings
            res.facts, res.diag = sr.facts, sr.diag
            return res
        res.warnings.append("Структурный режим не сработал (модель не вернула разбираемый JSON) — использован обычный режим.")
    form = ("Оформи ответ в Markdown: заголовки, списки, при необходимости таблица «Поручения» (ответственный, поручение, срок)."
            if kind == "protocol" else "Оформи ответ коротким Markdown-текстом.")
    system = system_prompt(anonymized, has_sources) + "\n\nИнструкция пользователя:\n" + instruction + "\n\n" + form
    msg = TRUNCATED_EXTERNAL

    def account(r, where: str = "") -> None:
        res.calls += 1
        res.prompt_tokens += r.prompt_tokens or 0
        res.completion_tokens += r.completion_tokens or 0
        if r.truncated:
            res.truncated = True
            res.warnings.append((TRUNCATED_NOTES if where.startswith(" (часть") else msg).format(where=where))

    parts = split_for_llm(text, limit)
    res.parts = len(parts)
    if len(parts) == 1:
        r = await complete_with_one_retry(llm, system, ("Материалы встречи:\n\n" if mixed else "Стенограмма встречи:\n\n") + parts[0])
        account(r)
        res.text = r.text
        return res
    notes_system = NOTES_PROMPT + (NOTES_ANON_HINT if anonymized else "")
    for i, part in enumerate(parts, 1):    # длинная встреча: краткое извлечение по фрагментам → итоговый документ
        # Потолок конспекта растёт вместе с фрагментом у внешней модели (в фрагменте на 60 тыс. знаков десятки решений со сроками: 600 токенов их обрезают); у локальной остаётся 600
        r = await complete_with_one_retry(llm, notes_system, f"Фрагмент {i} из {len(parts)}:\n\n{part}", max_tokens=llm.scaled_cap(NOTES_MAX_TOKENS, NOTES_MAX_EXTERNAL, len(part)))
        res.notes.append(r.text)
        account(r, f" (часть {i} из {len(parts)})")
    r = await complete_with_one_retry(llm, system, "Заметки по фрагментам встречи:\n\n" + "\n\n---\n\n".join(res.notes))
    account(r, " (итоговый документ)")
    res.text = r.text
    return res


class ProtocolService:
    def __init__(self, settings: Settings, session_maker: async_sessionmaker[AsyncSession], svc: SettingsService,
                 *, transports: dict | None = None):
        self._s = settings
        self._sm = session_maker
        self._svc = svc
        self._transports = transports or {}
        self.profiles = ProfileService(svc)
        self.llm = LlmGateway(settings, transport=self._transports.get("llm"))             # подключения к языковым моделям по API
        self.files = FileStore(svc, settings.data_dir)
        self.chat_files = None  # services.chat_files.ChatFilesService; задаётся при запуске приложения
        self.manifests = None  # services.manifest.ManifestService: паспорт встречи (manifest.json) рядом с материалами; задаётся при запуске приложения
        self.after_finalize = None  # async (meeting_id) -> None: рассылка материалов после завершения; задаётся при запуске приложения
        self.journal = None  # services.journal.Journal; задаётся при запуске приложения
        self.maps = None  # services.conv_map.MapService (карта разговора); задаётся при запуске приложения
        self.memory = None  # services.room_memory.MemoryService (память комнаты); задаётся при запуске приложения
        self.on_document = None  # (kind, id, meeting_id, room_id, status, error) -> None: документ или карта готовы/не удались (события публичного API); задаётся при запуске
        self._tasks: set[asyncio.Task] = set()
        self._live: dict[uuid.UUID, Budget] = {}          # идущие задания: время и этап для интерфейса
        self._cancel_requested: set[uuid.UUID] = set()    # задания, которые остановил пользователь (остановка сервера — не отмена)
        self.redis = None                          # реестр живых заданий для всех процессов и экземпляров (задаётся при запуске приложения)
        self._beats: set[asyncio.Task] = set()
        self._reads: dict[uuid.UUID, int] = {}
        self._last_read: dict[uuid.UUID, float] = {}
        self._busy: dict[uuid.UUID, int] = {}      # встречи, чьи файлы сейчас обрабатываются (финализация, сведение, выгрузка): их нельзя переносить между хранилищами
        self.waveforms = None                      # WaveformService (подключается в main.py)
        self.gate = None                           # perf.HeavyGate: очередь тяжёлых фоновых задач, уступающая звонку (подключается в main.py)
        self.flush_delay = 5.0  # даём ASR-воркеру закрыть файлы записи после команды stop
        self.transcript_settle_s = 90.0  # не дольше стольких секунд ждём, пока ASR допишет очередь реплик (последние фразы встречи)

    def heavy(self, kind: str, **kw):
        """Контекст «тяжёлая фоновая задача»: ограничивает число одновременных и откладывает запуск, пока идёт встреча и сервер перегружен."""
        return self.gate.slot(kind, **kw) if self.gate is not None else contextlib.nullcontext()

    def spawn(self, coro, name: str) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        if self.redis is not None and name.startswith(SHARED_JOBS):
            beat = asyncio.create_task(self._beat(task, name), name=f"beat-{name}")
            self._beats.add(beat)
            beat.add_done_callback(self._beats.discard)
        return task

    # ------------------------------------------- живые задания во всех процессах (BACKEND_WORKERS > 1, несколько экземпляров)
    async def _beat(self, task: asyncio.Task, name: str) -> None:
        """Пока задание идёт, его ключ в Redis продлевается (с ходом выполнения для интерфейса), а просьба остановить его из другого процесса — исполняется здесь.
        Процесс упал — ключ истекает через JOB_ALIVE_TTL_S, и задание считается прерванным."""
        key = job_key(name)
        warned = False
        try:
            while not task.done():
                try:
                    await self.redis.set(key, json.dumps(self._local_progress(name)), ex=JOB_ALIVE_TTL_S)
                    if await self.redis.get(f"job:cancel:{name}"):
                        await self.redis.delete(f"job:cancel:{name}")
                        self._cancel_local(name)
                except Exception:  # noqa: BLE001 — Redis недоступен: задание продолжается, страдают только сведения для других процессов
                    if not warned:
                        log.warning("Не удалось отметить живое задание в Redis", extra={"job": name}, exc_info=True)
                        warned = True
                await asyncio.wait({task}, timeout=JOB_BEAT_S)
        finally:
            with contextlib.suppress(Exception):
                await self.redis.delete(key)

    def _local_task(self, name: str) -> asyncio.Task | None:
        return next((t for t in self._tasks if t.get_name() == name and not t.done()), None)

    def _local_progress(self, name: str) -> dict | None:
        if not name.startswith("protocol-"):
            return None
        b = self._live.get(uuid.UUID(name.removeprefix("protocol-")))
        return None if b is None else {"elapsed_s": round(b.elapsed()), "limit_s": int(b.max_s), "target_s": int(b.target_s), **b.progress}

    async def job_alive(self, name: str) -> bool:
        """Задание идёт в этом или любом другом процессе."""
        if self._local_task(name) is not None:
            return True
        if self.redis is None:
            return False
        try:
            return bool(await self.redis.exists(job_key(name)))
        except Exception:  # noqa: BLE001 — не знаем наверняка: не объявляем задание прерванным
            return True

    async def claim(self, name: str) -> bool:
        """Занять задание до запуска (повторный запрос в другом процессе не запустит второе такое же). False — уже идёт."""
        if self._local_task(name) is not None:
            return False
        if self.redis is None:
            return True
        try:
            return bool(await self.redis.set(job_key(name), "null", nx=True, ex=JOB_ALIVE_TTL_S))
        except Exception:  # noqa: BLE001
            return True

    async def drain(self) -> None:
        while self._tasks:      # задачи могут порождать другие (финализация → карта разговора): ждём, пока не опустеет
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ----------------------------------------------------------------- вспомогательное
    async def _tz(self, db: AsyncSession) -> ZoneInfo:
        name = (await self._svc.get(db, "general")).timezone  # type: ignore[attr-defined]
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 — нет базы часовых поясов: работаем в UTC, но не падаем
            log.warning("Часовой пояс недоступен, используется UTC", extra={"timezone": name})
            return timezone.utc  # type: ignore[return-value]

    async def participant_names(self, db: AsyncSession, meeting: Meeting) -> list[str]:
        """Кто участвовал (сотрудники по первому присоединению и гости). Одинаков для протокола и карты: от него зависят список участников в запросе к модели и общий кэш ответов."""
        latest: dict[uuid.UUID, str] = {}
        for p in sorted(meeting.participants, key=lambda p: p.joined_at):
            latest.setdefault(p.user_id, p.user.display_name)
        guests = (await db.execute(select(GuestParticipant).where(GuestParticipant.meeting_id == meeting.id)
                                   .order_by(GuestParticipant.joined_at))).scalars().all()
        return list(latest.values()) + [f"{g.display_name} (гость)" for g in guests]

    async def transcript_text(self, db: AsyncSession, meeting: Meeting, tz: ZoneInfo, *, flat: bool = False) -> str:
        """Стенограмма с шапкой. flat — текст реплики в одну строку без лишних пробелов (так её видит модель в протоколе и в карте; скачиваемая стенограмма остаётся как есть)."""
        rows = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting.id)
                                 .order_by(TranscriptSegment.started_at, TranscriptSegment.id))).scalars().unique().all()
        names = await self.participant_names(db, meeting)
        one = (lambda t: " ".join((t or "").split())) if flat else (lambda t: t)
        return render_transcript(
            meeting.room.name, meeting.started_at, meeting.ended_at, names,
            [(r.started_at, author_name(r) or "Неизвестный участник", one(profanity.maybe(r.text, meeting.room.mask_profanity))) for r in rows], tz)

    async def masked_transcript(self, db: AsyncSession, meeting: Meeting) -> str:
        """Стенограмма с теми же обозначениями участников, что в обезличенных документах этой встречи. Пароли и ключи в ней тоже скрыты."""
        cfg = await self._svc.get(db, "anonymizer")
        profile = room_privacy(cfg, meeting.room)[1]
        text = await self.transcript_text(db, meeting, await self._tz(db))
        names = await self.participant_names(db, meeting)
        await release(db)
        return await self.mask_session(cfg, profile, names, lambda anon: anon.process(text).text)

    async def has_materials(self, meeting_id: uuid.UUID) -> bool:
        """Есть ли что обрабатывать: реплики, сообщения чата или схема на доске."""
        from sqlalchemy import func  # noqa: PLC0415

        from ..models import MeetingChatMessage  # noqa: PLC0415

        async with self._sm() as db:
            if (await db.execute(select(func.count()).select_from(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))).scalar_one():
                return True
            if (await db.execute(select(func.count()).select_from(MeetingChatMessage).where(MeetingChatMessage.meeting_id == meeting_id))).scalar_one():
                return True
            board = await db.get(MeetingWhiteboard, meeting_id)
            return bool(board and board.shapes > 0)

    async def _open(self, db: AsyncSession, group: str, folder: str, *, legacy_prefix: str = ""):
        """Хранилище функции (профиль → подпапка) или None, если выгрузка выключена/недоступна; недоступность пишется в лог и журнал."""
        try:
            return await self.files.backend(db, group, folder, legacy_prefix=legacy_prefix)
        except StorageError as exc:
            log.error("Хранилище недоступно", extra={"error": str(exc), "folder": folder})
            if self.journal is not None:
                self.journal.emit("storage", "storage_unavailable", level="error", message=str(exc)[:300], data={"folder": folder})
            return None

    async def _mark_manifest(self, meeting_id) -> None:
        """Отметить встречу: паспорт (manifest.json) обновит фоновый цикл. Сбой отметки ничего не отменяет."""
        if self.manifests is not None:
            await self.manifests.mark(meeting_id)

    def _ca(self) -> str | None:
        return self._s.ldap_ca_file or None

    # --------------------------------------------------------------- завершение встречи
    # --- активные чтения файла записи (воспроизведение): перенос не удаляет источник, пока кто-то читает файл
    def read_begin(self, rec_id: uuid.UUID) -> None:
        self._reads[rec_id] = self._reads.get(rec_id, 0) + 1
        self._last_read[rec_id] = time.monotonic()

    def read_end(self, rec_id: uuid.UUID) -> None:
        n = self._reads.get(rec_id, 0) - 1
        if n > 0:
            self._reads[rec_id] = n
        else:
            self._reads.pop(rec_id, None)
        now = time.monotonic()
        self._last_read[rec_id] = now
        if len(self._last_read) > 2000:                              # забываем давно закрытые, чтобы словарь не рос
            for k in [k for k, t in self._last_read.items() if now - t > 3600 and k not in self._reads]:
                self._last_read.pop(k, None)

    def is_read(self, rec_id: uuid.UUID, quiet_s: float = 120.0) -> bool:
        """Файл читают сейчас или читали недавно (пауза в воспроизведении между запросами диапазонов не должна приводить к удалению файла)."""
        return rec_id in self._reads or (time.monotonic() - self._last_read.get(rec_id, -1e9)) < quiet_s

    def hold(self, meeting_id: uuid.UUID) -> None:
        self._busy[meeting_id] = self._busy.get(meeting_id, 0) + 1
        self._shared(self._busy_shared(meeting_id, +1))

    def release(self, meeting_id: uuid.UUID) -> None:
        n = self._busy.get(meeting_id, 0) - 1
        if n > 0:
            self._busy[meeting_id] = n
        else:
            self._busy.pop(meeting_id, None)
        self._shared(self._busy_shared(meeting_id, -1))

    def is_busy(self, meeting_id: uuid.UUID) -> bool:
        return meeting_id in self._busy

    # «файлы встречи обрабатываются» и «запись слушают» — для переноса между хранилищами, который выполняет ведущий процесс: обработка и
    # воспроизведение идут в любом процессе, поэтому признаки дублируются в Redis (процесс упал — признак истекает сам; перенос лишь подождёт)
    def _shared(self, coro) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:                       # вызов вне цикла событий (тесты, синхронный код): признак только в этом процессе
            loop = None
        if self.redis is None or loop is None:
            coro.close()
            return
        task = loop.create_task(coro)
        self._beats.add(task)
        task.add_done_callback(self._beats.discard)

    async def _busy_shared(self, meeting_id: uuid.UUID, delta: int) -> None:
        try:
            key = f"files:busy:{meeting_id}"
            async with self.redis.pipeline(transaction=False) as p:
                p.incrby(key, delta)
                p.expire(key, FILES_BUSY_TTL_S)
                n, _ = await p.execute()
            if int(n) <= 0:
                await self.redis.delete(key)
        except Exception:  # noqa: BLE001
            log.warning("Не удалось отметить обработку файлов встречи в Redis", exc_info=True)

    async def mark_read(self, rec_id: uuid.UUID, quiet_s: float) -> None:
        """Запись слушают/скачивают: в течение quiet_s её файл-источник не удаляется ни одним процессом."""
        self._last_read[rec_id] = time.monotonic()
        if self.redis is not None:
            with contextlib.suppress(Exception):
                await self.redis.set(f"files:read:{rec_id}", "1", ex=int(quiet_s))

    async def files_busy(self, meeting_id: uuid.UUID) -> bool:
        if self.is_busy(meeting_id) or self.redis is None:
            return self.is_busy(meeting_id)
        try:
            return int(await self.redis.get(f"files:busy:{meeting_id}") or 0) > 0
        except Exception:  # noqa: BLE001 — не знаем: считаем занятыми, перенос подождёт
            return True

    async def recently_read(self, rec_id: uuid.UUID, quiet_s: float) -> bool:
        if self.is_read(rec_id, quiet_s) or self.redis is None:
            return self.is_read(rec_id, quiet_s)
        try:
            return bool(await self.redis.exists(f"files:read:{rec_id}"))
        except Exception:  # noqa: BLE001
            return True

    async def finalize(self, meeting_id: uuid.UUID) -> None:
        """Обработка завершённой встречи. Каждый шаг можно повторить без дублей; пока finalized_at пуст, встречу подбирает finalize_pending после сбоя или перезапуска."""
        if not await self._finalize_lock(meeting_id):
            return
        self.hold(meeting_id)
        renew = asyncio.create_task(self._finalize_renew(meeting_id))
        try:
            await self._finalize_result(meeting_id, await self._finalize(meeting_id))
        finally:
            renew.cancel()
            self.release(meeting_id)
            if self.redis is not None:
                with contextlib.suppress(Exception):
                    await self.redis.delete(f"finalize:{meeting_id}")

    async def _finalize_lock(self, meeting_id: uuid.UUID) -> bool:
        if self.redis is None:
            return True
        try:
            return bool(await self.redis.set(f"finalize:{meeting_id}", "1", nx=True, ex=FINALIZE_LOCK_S))
        except Exception:  # noqa: BLE001 — Redis недоступен: шаги всё равно повторяемы, а ждать его значит оставить встречу без материалов
            return True

    async def _finalize_renew(self, meeting_id: uuid.UUID) -> None:
        while True:                                  # протокол формируется десятки минут; умерший процесс перестаёт продлевать, и встречу через минуты забирает другой
            await asyncio.sleep(FINALIZE_LOCK_S / 3)
            if self.redis is not None:
                with contextlib.suppress(Exception):
                    await self.redis.set(f"finalize:{meeting_id}", "1", ex=FINALIZE_LOCK_S)

    async def _finalize_result(self, meeting_id: uuid.UUID, error: str | None) -> None:
        async with self._sm() as db:
            meeting = await db.get(Meeting, meeting_id)
            if meeting is None or meeting.ended_at is None:
                return
            if error is None:
                meeting.finalized_at, meeting.finalize_error, meeting.finalize_after = utcnow(), None, None
            else:
                meeting.finalize_attempts += 1
                meeting.finalize_error = error[:490]
                meeting.finalize_after = utcnow() + timedelta(seconds=min(60 * 2 ** meeting.finalize_attempts, 1800))
            await db.commit()
            if error is not None and self.journal is not None:
                final = meeting.finalize_attempts >= FINALIZE_MAX_ATTEMPTS
                self.journal.emit("storage", "meeting_finalize_failed", level="error" if final else "warn", meeting_id=str(meeting_id),
                                  message=("Материалы встречи не сформированы, попытки исчерпаны: " if final else "Материалы встречи не сформированы, будет повтор: ") + error[:200])

    async def finalize_pending(self, db: AsyncSession) -> int:
        """Подобрать завершённые, но не обработанные встречи (сбой, перезапуск, недоступный Redis). Вызывается регулярно на ведущем экземпляре."""
        now = utcnow()
        ids = (await db.execute(select(Meeting.id).where(
            Meeting.ended_at.is_not(None), Meeting.ended_at < now - timedelta(seconds=FINALIZE_GRACE_S), Meeting.finalized_at.is_(None),
            Meeting.finalize_attempts < FINALIZE_MAX_ATTEMPTS, or_(Meeting.finalize_after.is_(None), Meeting.finalize_after <= now)).limit(FINALIZE_BATCH))).scalars().all()
        n = 0
        for mid in ids:
            if self._local_task(f"finalize-{mid}") is not None:
                continue           # уже идёт здесь: без Redis замок обработки пропускает всех, и встреча обрабатывалась бы параллельно каждые 10 с
            self.spawn(self.finalize(mid), f"finalize-{mid}")
            n += 1
        return n

    async def _settle_transcript(self) -> None:
        """После stop ASR ещё распознаёт накопленные сегменты: заключительные фразы приходили уже после выгрузки protocol.txt и автопротокола.
        Ждём, пока по пульсу ASR очередь, распознавание и отложенная публикация опустеют, но не дольше transcript_settle_s. Нет пульса — не ждём."""
        if self.redis is None or self.transcript_settle_s <= 0:
            return
        deadline, waited = time.monotonic() + self.transcript_settle_s, False
        while time.monotonic() < deadline:
            try:
                raw = await self.redis.get("asr:heartbeat")
                hb = json.loads(raw) if raw else None
            except Exception:  # noqa: BLE001 — без сведений об ASR обработку встречи не задерживаем
                return
            if not hb or not sum(int(hb.get(k) or 0) for k in ("queue_depth", "inference_busy", "publish_backlog")):
                break
            waited = True
            await asyncio.sleep(2)
        if waited:
            await asyncio.sleep(2)                   # последние реплики проходят приём из Redis в базу

    async def _finalize(self, meeting_id: uuid.UUID) -> str | None:
        """Выполняется после завершения встречи; каждый шаг изолирован — сбой одного не отменяет остальные. Ответ — None или причина неудачи (тогда будет повтор)."""
        try:
            await self._settle_transcript()
            async with self._sm() as db:
                meeting = await db.get(Meeting, meeting_id)
                if meeting is None or meeting.ended_at is None:
                    return None
                tz = await self._tz(db)
                from .attendees import ensure_snapshots  # noqa: PLC0415

                await ensure_snapshots(db, meeting)       # снимок данных участников сохраняется при завершении встречи — протокол через годы покажет должности того времени
                await db.commit()
                names = {p.user.livekit_identity: p.user.display_name for p in meeting.participants}
                for g in (await db.execute(select(GuestParticipant).where(GuestParticipant.meeting_id == meeting_id))).scalars():
                    names[g.livekit_identity] = g.label
                rel = meeting_relpath(meeting.room.name, meeting.started_at.astimezone(tz), meeting.id)
                room_slug = meeting.room.slug

                if meeting.record_audio or meeting.room.record_audio:  # запись могли включать и выключать во встрече — файлы собираем, если комната её допускает
                    await asyncio.sleep(self.flush_delay)
                    await self._register_recordings(db, meeting, room_slug, rel, names)

                await self._export_transcript(db, meeting, tz)
                await self._mark_manifest(meeting_id)
                proto_cfg = await self._svc.get(db, "protocol")
            if (proto_cfg.auto_generate or proto_cfg.auto_summary) and not await self.has_materials(meeting_id):  # type: ignore[attr-defined]
                # пустая встреча: автоматический протокол не создаётся и ошибок в журнале не плодит
                if self.journal is not None:
                    self.journal.emit("llm", "protocol_skipped", meeting_id=str(meeting_id), message="Автоматический протокол не создан: в встрече нет реплик, чата и схемы")
            else:
                made = await self._auto_kinds(meeting_id)               # повтор после сбоя не создаёт второй протокол
                if proto_cfg.auto_generate and "protocol" not in made:  # type: ignore[attr-defined]
                    await self.run_tracked(await self.create_protocol_row(meeting_id, "protocol", "auto", None))
                if proto_cfg.auto_summary and "summary" not in made:  # type: ignore[attr-defined]
                    await self.run_tracked(await self.create_protocol_row(meeting_id, "summary", "auto", None))
                if self.maps is not None and "map" not in made:
                    try:
                        await self.maps.maybe_auto(meeting_id)      # карта разговора — только если включена в комнате или системно (по умолчанию выключено)
                    except Exception:  # noqa: BLE001 — сбой постановки карты в очередь не должен отменять рассылку материалов
                        log.exception("Не удалось поставить карту разговора в очередь", extra={"meeting_id": str(meeting_id)})
            # рассылка и у пустой встречи: что не готово, она записывает в журнал сама, а записи и другие материалы могут быть
            if self.after_finalize is not None:
                await self.after_finalize(meeting_id)
            return None
        except Exception as exc:  # noqa: BLE001
            log.exception("Ошибка финализации встречи", extra={"meeting_id": str(meeting_id)})
            return f"{type(exc).__name__}: {exc}"

    async def _auto_kinds(self, meeting_id: uuid.UUID) -> set[str]:
        """Что формировать заново не нужно: готово, идёт или закончилось ошибкой. Прерванное перезапуском сервера формируется ещё раз."""
        async with self._sm() as db:
            rows = (await db.execute(select(Protocol.kind, Protocol.meta).where(Protocol.meeting_id == meeting_id, Protocol.created_by == "auto"))).all()
            cmap = (await db.execute(select(ConversationMap).where(ConversationMap.meeting_id == meeting_id))).scalars().first()
            if self.maps is not None:
                cmap = await self.maps.refresh(db, cmap)
            found = [(kind, (meta or {}).get("error_code") == "interrupted") for kind, meta in rows]
            if cmap is not None:
                found.append(("map", cmap.status == "failed" and bool((cmap.meta or {}).get("interrupted"))))
            kinds = {kind for kind, interrupted in found if not interrupted}
            if any(kind not in kinds for kind, _ in found):
                meeting = await db.get(Meeting, meeting_id)
                meeting.finalize_attempts += 1             # повтор идёт в счёт попыток: документ, на котором процесс падает, не должен повторяться вечно
                await db.commit()
            return kinds

    async def _export_transcript(self, db: AsyncSession, meeting: Meeting, tz: ZoneInfo) -> None:
        """Стенограмма, чат и доска в хранилище документов. Сбой хранилища не отменяет остальную обработку встречи: строка остаётся failed (не записана стенограмма)
        или ready с EXPORT_PENDING (не записаны чат и доска), и выгрузку повторяет retry_text_exports."""
        cfg = await self._svc.get(db, "storage")
        storage = await self._open(db, "storage", TRANSCRIPTS)
        if not storage or not cfg.export_transcript:  # type: ignore[attr-defined]
            return
        rows = (await db.execute(select(Protocol).where(Protocol.meeting_id == meeting.id, Protocol.kind == "transcript"))).scalars().all()
        rec = next((r for r in rows if r.status in ("ready", "deleting")), rows[0] if rows else None)
        if rec is None:
            rec = Protocol(meeting_id=meeting.id, kind="transcript", status="pending", created_by="system")
            db.add(rec)
            await db.flush()
        elif rec.status in ("ready", "deleting") and rec.error != EXPORT_PENDING:      # уже выгружена, или срок текста истёк и копии удаляются
            return
        try:
            if rec.status != "ready":
                text = await self.transcript_text(db, meeting, tz)
                dir_rel = await unique_meeting_dir(storage, meeting_relpath(meeting.room.name, meeting.started_at.astimezone(tz), meeting.id))
                loc = await storage_call(storage.write_bytes, f"{dir_rel}/protocol.txt", text.encode("utf-8"))
                rec.status, rec.meta = "ready", {"dir": dir_rel, "location": loc, "profile": str(getattr(storage, "profile_id", None) or "")}
            await self._export_collab(db, meeting, rec.meta, tz)
            rec.error = None
        except StorageError as exc:
            if rec.status == "ready":
                rec.error = EXPORT_PENDING
            else:
                rec.status, rec.error = "failed", str(exc)[:480]
            log.error("Выгрузка стенограммы, чата или доски не удалась, будет повтор", extra={"meeting_id": str(meeting.id), "error": str(exc)})
        await db.commit()

    async def _docs_storage(self, db: AsyncSession, profile: str, folder: str):
        """Хранилище, в которое документ уже выгружен, а не выбранное сейчас; без профиля — настройки раздела, как в `_open`."""
        return await self.files.profile_backend(db, profile, folder) if profile else await self._open(db, "storage", folder)

    async def _export_collab(self, db: AsyncSession, meeting: Meeting, meta: dict, tz: ZoneInfo) -> None:
        """Чат (chat.txt) и схема доски (whiteboard.drawio — её можно открыть и продолжить редактировать) рядом со стенограммой."""
        msgs = await chat_messages(db, meeting.id)
        chat = await self._docs_storage(db, meta["profile"], CHAT)
        if msgs and chat is not None:
            await storage_call(chat.write_bytes, f"{meta['dir']}/chat.txt", render_chat(msgs, tz, await chat_files_map(db, msgs)).encode("utf-8"))
        board = await db.get(MeetingWhiteboard, meeting.id)
        boards = await self._docs_storage(db, meta["profile"], BOARDS) if board is not None and board.xml and board.shapes > 0 else None
        if boards is not None and board is not None:
            await storage_call(boards.write_bytes, f"{meta['dir']}/whiteboard.drawio", board.xml.encode("utf-8"))

    async def _register_recordings(self, db: AsyncSession, meeting: Meeting, room_slug: str, rel_dir: str, names: dict[str, str]) -> None:
        old = (await db.execute(select(Recording).where(Recording.meeting_id == meeting.id, Recording.kind.in_(("participant", "mix_audio"))))).scalars().all()
        finished = await asyncio.to_thread(finalize_pcm_files, self._s.recordings_path, meeting.livekit_room, rel_dir, names, {r.participant_identity for r in old})
        from .livekit import parse_user_identity

        recs: list[Recording] = []
        for f in finished:
            uid = parse_user_identity(f.identity)
            user = await db.get(User, uid) if uid else None
            rec = Recording(meeting_id=meeting.id, room_id=meeting.room_id, user_id=user.id if user else None,
                            participant_identity=f.identity, path=f.rel_path, size_bytes=f.size_bytes, duration_s=f.duration_s, kind="participant", mime="audio/wav",
                            started_at=datetime.fromtimestamp(f.t0, tz=timezone.utc) if f.t0 else None)   # 0:00 файла участника — по нему реплики стенограммы привязываются к записи
            db.add(rec)
            recs.append(rec)
        await db.commit()
        await asyncio.to_thread(drop_pcm, self._s.recordings_path, meeting.livekit_room, [f.identity for f in finished])
        mode = getattr(meeting.room, "recording_mode", "audio") or "audio"
        participants = [*recs, *(r for r in old if r.kind == "participant")]         # повтор после сбоя: дорожки прошлой попытки тоже идут в общую запись
        if participants and mode != "off" and self._s.meeting_mix_enabled and not any(r.kind == "mix_audio" for r in old):
            # Общая запись всей встречи — в фоне: завершение встречи и протокол не ждут. Выгрузка файлов участников откладывается до конца сведения (иначе локальные файлы,
            # если копию не хранят, исчезли бы раньше, чем из них соберут общую запись).
            tracks = [(r.id, r.started_at.timestamp() if r.started_at else None) for r in participants]
            self.hold(meeting.id)                              # снимается по окончании сведения и выгрузки (не по концу финализации)
            task = asyncio.create_task(self._mix_then_export(meeting.id, tracks, mode))
            task.add_done_callback(lambda _t, mid=meeting.id: self.release(mid))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return
        await self._build_waveforms([r.id for r in recs])
        for rec in recs:
            await self.export_recording(db, rec)

    async def _build_waveforms(self, rec_ids) -> None:
        if self.waveforms is not None and rec_ids:
            await self.waveforms.build_many(rec_ids)                  # пока файлы ещё на локальном диске: быстро и без обращения к хранилищу

    async def _mix_then_export(self, meeting_id: uuid.UUID, tracks: list[tuple[uuid.UUID, float | None]], mode: str) -> None:
        mix_id: uuid.UUID | None = None
        try:
            async with self._sm() as db:
                recs = {r.id: r for r in (await db.execute(select(Recording).where(Recording.id.in_([t[0] for t in tracks])))).scalars()}
                if not recs:
                    return
                first = next(iter(recs.values()))
                folder = first.path.rsplit("/", 1)[0] if "/" in first.path else ""
                name = "Общая запись встречи" + mixdown.EXT
                rel = f"{folder}/{name}" if folder else name
                mix_rec = Recording(meeting_id=meeting_id, room_id=first.room_id, participant_identity="meeting", path=rel, size_bytes=0, kind="mix_audio",
                                    mime=mixdown.MIME, status="processing")
                db.add(mix_rec)
                await db.commit()
                mix_id = mix_rec.id
                root = Path(self._s.recordings_path)
                items = [mixdown.Track(root / recs[rid].path, t0) for rid, t0 in tracks if rid in recs and (root / recs[rid].path).is_file()]
                out = root / rel
                try:
                    async with self.heavy("mix"):
                        plan, dur = await asyncio.to_thread(mixdown.mix, items, out)
                    mix_rec.size_bytes, mix_rec.duration_s, mix_rec.status, mix_rec.error = out.stat().st_size, dur, "ready", None
                    if any(t[1] is not None for t in tracks):
                        mix_rec.started_at = datetime.fromtimestamp(plan.start, tz=timezone.utc)
                except mixdown.MixError as exc:
                    mix_rec.status, mix_rec.error = "failed", str(exc)[:290]
                    log.error("Общая запись не сформирована", extra={"meeting_id": str(meeting_id), "error": str(exc)})
                    if self.journal is not None:
                        self.journal.emit("storage", "meeting_mix_failed", level="error", meeting_id=str(meeting_id), message=str(exc)[:300])
                await db.commit()
                await self._build_waveforms(([mix_rec.id] if mix_rec.status == "ready" else []) + [r.id for r in recs.values()])
                if mix_rec.status == "ready":
                    await self.export_recording(db, mix_rec)
                for rec in recs.values():
                    await self.export_recording(db, rec)
        except Exception:  # noqa: BLE001 — фоновая задача не должна ронять приложение; файлы участников остаются локально и выгружаются повторно
            log.exception("Ошибка фоновой сборки общей записи", extra={"meeting_id": str(meeting_id), "mix": str(mix_id)})

    async def _audio_storage(self, db: AsyncSession):
        """Записи аудио: профиль → Audio/…; старые настройки → audio/… (как раньше)."""
        try:
            return await self.files.backend(db, "audio_storage", AUDIO, legacy_prefix="audio")
        except StorageError as exc:
            log.error("Хранилище записей недоступно", extra={"error": str(exc)})
            return None

    @staticmethod
    def area_of_kind(kind: str) -> str:
        return "video" if kind == "mix_video" else "audio"

    def area_of(self, rec: Recording) -> str:
        """Где лежит (или будет лежать) внешняя копия записи: у выгруженной — там, куда её выгрузили; иначе — по виду записи."""
        if (rec.export_status == "exported" or rec.export_profile_id) and rec.export_area in ("audio", "video"):
            return rec.export_area
        return self.area_of_kind(rec.kind)

    async def storage_for(self, db: AsyncSession, rec: Recording | None = None, *, area: str | None = None):
        """Внешнее хранилище записи (аудио — раздел «Хранилища → Аудиозаписи», видео — «Видеозапись»); None — недоступно или не настроено."""
        area = area or (self.area_of(rec) if rec is not None else "audio")
        if rec is not None and rec.export_profile_id:      # файл там, где его выгрузили, даже если функция уже переключена на другое хранилище
            try:
                return await self.files.profile_backend(db, rec.export_profile_id, VIDEO if area == "video" else AUDIO)
            except StorageError as exc:
                log.error("Хранилище записи недоступно", extra={"error": str(exc), "recording": str(rec.id)})
                return None
        if area != "video":
            return await self._audio_storage(db)
        try:
            return await self.files.video_backend(db)
        except StorageError as exc:
            log.error("Хранилище видеозаписей недоступно", extra={"error": str(exc)})
            return None

    async def export_target(self, db: AsyncSession, area: str) -> tuple[bool, bool]:
        """(выгружать ли записи этой области, оставлять ли локальную копию)."""
        if area == "video":
            v = await self._svc.get(db, "video")
            if v.storage == "local":  # type: ignore[attr-defined]
                return False, True
            if v.storage == "audio":  # type: ignore[attr-defined]
                a = await self._svc.get(db, "audio_storage")
                return bool(a.enabled), bool(v.keep_local_copy)  # type: ignore[attr-defined]
            return True, bool(v.keep_local_copy)  # type: ignore[attr-defined]
        a = await self._svc.get(db, "audio_storage")
        return bool(a.enabled), bool(a.keep_local_copy)  # type: ignore[attr-defined]

    async def export_recording(self, db: AsyncSession, rec: Recording) -> None:
        """Выгрузка записи (аудио — WAV/M4A, видео — MP4) во внешнее хранилище своей области. Запись НЕ теряется: при сбое остаётся на локальном томе
        в статусе failed и выгружается повторно (retry_pending_exports). Размер в хранилище сверяется всегда; локальный исходник удаляется
        только после совпадения и размера, и SHA-256 копии в хранилище."""
        if rec.export_status == "exported":     # повторный запуск: локального файла уже может не быть, ошибка затёрла бы удачную выгрузку
            return
        area = self.area_of_kind(rec.kind)
        enabled, keep_local = await self.export_target(db, area)
        if not enabled:
            rec.export_status = "local"
            await db.commit()
            return
        storage = await self.storage_for(db, area=area)
        from pathlib import Path

        from .transfer import sha256_file, sha256_storage  # noqa: PLC0415

        src = Path(self._s.recordings_path, rec.path)
        drop_local = False
        try:
            if storage is None:
                raise StorageError("хранилище " + ("видеозаписей" if area == "video" else "записей") + " недоступно или настроено некорректно")
            size = (await asyncio.to_thread(src.stat)).st_size
            digest = await asyncio.to_thread(sha256_file, src)
            loc = await storage_call(storage.copy_in, rec.path, str(src))      # потоком: запись встречи может быть большой
            got = await storage_call(storage.size_of, rec.path)
            if got != size:
                raise StorageError(f"размер копии в хранилище ({got}) не совпал с исходным ({size})")
            if not keep_local and await storage_call(sha256_storage, storage, rec.path, size) != digest:
                raise StorageError("контрольная сумма копии в хранилище не совпала с исходной")
            rec.export_status, rec.export_location, rec.export_error, rec.exported_at = "exported", loc, None, utcnow()
            rec.export_area, rec.sha256, rec.size_bytes = area, digest, size
            rec.export_profile_id = getattr(storage, "profile_id", None)  # профиль открытой папки, даже если его уже сменили в настройках
            drop_local = not keep_local
        except (OSError, StorageError) as exc:
            rec.export_status, rec.export_error = "failed", str(exc)[:480]
            log.error("Выгрузка записи не удалась — файл сохранён локально, будет повтор",
                      extra={"recording": str(rec.id), "error": str(exc)})
            if self.journal is not None:
                self.journal.emit("storage", "recording_export_failed", level="error", meeting_id=str(rec.meeting_id),
                                  message=str(exc)[:300], data={"recording": str(rec.id), "size_bytes": rec.size_bytes, "area": area})
        await db.commit()
        if drop_local:                          # только после фиксации в базе: иначе при сбое здесь база считала бы файл локальным, а его уже нет
            try:
                await asyncio.to_thread(delete_recording_file, self._s.recordings_path, rec.path)
            except OSError as exc:
                log.warning("Копия в хранилище подтверждена, но локальный файл не удалён", extra={"recording": str(rec.id), "error": str(exc)})
        await self._mark_manifest(rec.meeting_id)

    async def retry_pending_exports(self, db: AsyncSession) -> int:
        n = 0
        for area in ("audio", "video"):
            if not (await self.export_target(db, area))[0]:
                continue
            kinds = [Recording.kind == "mix_video"] if area == "video" else [Recording.kind != "mix_video"]
            recs = (await db.execute(select(Recording).where(Recording.export_status.in_(("pending", "failed")), Recording.file_state == "ok",
                                                             Recording.status == "ready", *kinds))).scalars().all()
            for rec in recs:
                await self.export_recording(db, rec)
                n += rec.export_status == "exported"
                if rec.export_status == "failed" and ((storage := await self.storage_for(db, area=area)) is None or await storage_down(storage)):
                    break
        return n

    async def read_recording(self, db: AsyncSession, rec: Recording) -> bytes:
        """Содержимое WAV: локальный файл, а если его нет (keep_local_copy=false) — из внешнего хранилища."""
        from pathlib import Path

        root = Path(self._s.recordings_path).resolve()
        full = (root / rec.path).resolve()
        if root in full.parents and full.is_file():
            return await asyncio.to_thread(full.read_bytes)
        storage = await self.storage_for(db, rec) if rec.export_status == "exported" else None
        if storage is None:
            raise StorageError("Файл записи недоступен")
        return await storage_call(storage.read_bytes, rec.path)

    async def media_source(self, db: AsyncSession, rec: Recording) -> tuple[int, "Callable[[int, int], Iterator[bytes]]"]:
        """Источник для воспроизведения: (размер, чтение диапазона). Локальный файл или внешнее хранилище; физические пути наружу не выдаются.
        Файл читается потоком (по диапазону) — целиком в память backend не попадает."""
        root = Path(self._s.recordings_path).resolve()
        full = (root / rec.path).resolve()
        # Внешнее хранилище готовим заранее: если пока запрос идёт, файл переносят и локальный источник исчезает, чтение продолжится оттуда (ссылка и права не меняются)
        storage = await self.storage_for(db, rec) if rec.export_status == "exported" else None
        if root in full.parents and full.is_file():
            def local(start: int, end: int):
                try:
                    fh = open(full, "rb")
                except FileNotFoundError:
                    if storage is None:
                        raise
                    yield from storage.read_range(rec.path, start, end)
                    return
                with fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(1 << 20, left))
                        if not chunk:
                            break
                        left -= len(chunk)
                        yield chunk
            return full.stat().st_size, local
        if storage is None:
            raise StorageError("Файл записи недоступен")
        size = await storage_call(storage.size_of, rec.path)
        return size, lambda s, e: storage.read_range(rec.path, s, e)

    async def delete_recording(self, db: AsyncSession, rec: Recording) -> bool:
        """Удаление записи. Сначала строка помечается «удаляется» (это переживает перезапуск сервера), затем удаляются локальный файл и копия
        во внешнем хранилище, и проверяется, что копии там больше нет. Строка исчезает только после полного удаления: при сбое хранилища
        (нет связи, отказ в доступе, нет места для корзины SMB) остаются причина, число попыток и время повтора — повторяет
        `workers.retention.run_deletions`. True — удалено полностью; повторный вызов для уже удалённого файла безопасен."""
        from ..models import RecordingWaveform  # noqa: PLC0415

        from .material_archive import recording_archived  # noqa: PLC0415

        # хранилище выведено из работы («После переезда»): к нему не обращаемся, удаляется только строка и локальный файл
        retired = rec.file_state == "archived" or (rec.file_state == "deleting" and await recording_archived(db, rec.id))
        if rec.file_state != "deleting":
            rec.file_state, rec.delete_error, rec.delete_attempts, rec.delete_next_at = "deleting", None, 0, None
            await db.commit()
        try:
            await asyncio.to_thread(delete_recording_file, self._s.recordings_path, rec.path)
            if retired:
                log.info("Запись удалена без обращения к выведенному хранилищу: файл мог остаться в нём", extra={"recording": str(rec.id), "path": rec.path})
            elif rec.export_status == "exported" or rec.export_profile_id:   # профиль у локальной записи — перенос на диск, внешний файл ещё ждёт уборки
                storage = await self.storage_for(db, rec)
                if storage is None:
                    raise StorageError("внешнее хранилище этой записи не найдено в настройках — файл мог остаться в нём")
                await storage_call(storage.delete, rec.path)
                if await storage_call(storage.exists, rec.path):
                    raise StorageError("файл остался во внешнем хранилище после удаления")
        except (StorageError, OSError) as exc:
            rec.delete_attempts += 1
            rec.delete_error = (str(exc) or type(exc).__name__)[:300]
            rec.delete_next_at = utcnow() + timedelta(seconds=DELETE_BACKOFF_S[min(rec.delete_attempts, len(DELETE_BACKOFF_S)) - 1])
            await db.commit()
            log.warning("Удаление записи отложено: хранилище недоступно", extra={"recording": str(rec.id), "attempt": rec.delete_attempts, "error": rec.delete_error})
            return False
        w = await db.get(RecordingWaveform, rec.id)
        if w is not None:
            await db.delete(w)
        await db.delete(rec)
        return True

    # ------------------------------------------------------- протокол и краткое резюме (LLM)
    async def default_instruction(self, db: AsyncSession, meeting: Meeting, kind: str) -> str:
        """Инструкция по умолчанию: общая (протокол/резюме) + дополнения конкретной переговорки."""
        cfg = await self._svc.get(db, "protocol")
        base = (cfg.summary_instructions if kind == "summary" else cfg.instructions).strip()  # type: ignore[attr-defined]
        extra = (meeting.room.protocol_instructions or "").strip()
        return base + (f"\n\nДополнительно для этой переговорки: {extra}" if extra else "")

    async def create_protocol_row(self, meeting_id: uuid.UUID, kind: str, actor: str, instruction: str | None, llm_once: str | None = None, anonymize: str | None = None) -> uuid.UUID:
        async with self._sm() as db:
            meeting = await db.get(Meeting, meeting_id)
            instr = (instruction or "").strip() or (await self.default_instruction(db, meeting, kind) if meeting else None)
            rec = Protocol(meeting_id=meeting_id, kind=kind, status="pending", created_by=actor, instruction=instr,
                           meta={k: v for k, v in (("llm_once", llm_once), ("anonymize_choice", anonymize)) if v} or None)
            db.add(rec)
            await db.commit()
            return rec.id

    def start_protocol(self, protocol_id: uuid.UUID) -> None:
        self.spawn(self.run_protocol(protocol_id), f"protocol-{protocol_id}")

    async def run_tracked(self, protocol_id: uuid.UUID) -> None:
        """Сформировать документ и дождаться его как зарегистрированное задание: прямой вызов run_protocol не виден
        job_alive, и recover_orphans (раз в минуту) объявлял идущий автопротокол «прерванным перезапуском»."""
        await self.spawn(self.run_protocol(protocol_id), f"protocol-{protocol_id}")

    async def run_protocol(self, protocol_id: uuid.UUID) -> None:
        """Жизненный цикл: в очереди (pending) → в работе (running) → ready | failed | timeout | cancelled. Время всего задания ограничено (MAX_S):
        по истечении идущий запрос к модели отменяется, новые не отправляются, документ не выдаётся за готовый."""
        async with self._sm() as db:
            rec = await db.get(Protocol, protocol_id)
            if rec is None:
                return
            await release(db)                              # очередь «heavy» может ждать минутами: за это время соединение не держим
            started = datetime.now(timezone.utc)
            once = (rec.meta or {}).get("llm_once")
            choice = (rec.meta or {}).get("anonymize_choice")
            info: dict = {"requested": rec.created_at, "started": started}      # времена этапов и сведения о модели (заполняет _generate)
            try:
                async with self.heavy("protocol", defer_at="overloaded", max_defer=600):      # «в очереди»: при перегрузке ждёт до 10 минут и затем всё равно запускается
                    info["started"] = datetime.now(timezone.utc)
                    rec.status, rec.meta = "running", {**(rec.meta or {}), "run_started_at": info["started"].isoformat()}
                    await db.commit()
                    budget = Budget()
                    cfg_limit = float((await self._svc.get(db, "protocol")).job_limit_s)      # type: ignore[attr-defined]
                    if budget.max_s == MAX_S:
                        budget.max_s = cfg_limit                      # предел из настроек (по умолчанию прежние 600 с)
                    self._live[protocol_id] = budget
                    try:
                        async with asyncio.timeout(budget.max_s):
                            text, meta = await self._generate(db, rec.meeting_id, rec.kind, rec.instruction or "", once=once, info=info, budget=budget, anonymize=choice)
                    except TimeoutError:
                        if budget.elapsed() < budget.max_s - 1:
                            raise                                    # TimeoutError изнутри (не наш предел): обычная ошибка, а не «превышено время»
                        raise JobTimeout(f"Задание остановлено через {f'{round(budget.max_s / 60)} мин' if budget.max_s >= 120 else f'{int(budget.max_s)} с'}: запросы к модели отменены, документ не сформирован.") from None
                meta.update(self._timing_meta(info, datetime.now(timezone.utc)))
                if once:
                    meta["llm_once"] = once
                rec.content, rec.status, rec.error, rec.meta = text, "ready", None, meta
                await db.commit()
                self._emit("llm", "protocol_ready", rec, started, data={k: meta.get(k) for k in (
                    "model", "llm_profile", "anonymizer_profile", "anonymized", "llm_calls", "prompt_tokens", "completion_tokens")})
                await self._export_generated(db, rec)
            except JobTimeout as exc:
                rec.status, rec.error = "timeout", "Превышено время выполнения. " + str(exc)
                rec.meta = {**self._failure_meta(info, once, "timeout"), "progress": exc.progress or None, "limit_s": int(budget.max_s)}
                log.warning("Формирование документа остановлено по времени", extra={"protocol": str(protocol_id), "progress": exc.progress})
                await db.commit()
                self._emit("llm", "protocol_failed", rec, started, level="error", message=rec.error, data={"code": "timeout", "stage": "timeout", "progress": exc.progress or None})
            except asyncio.CancelledError:
                if protocol_id not in self._cancel_requested:
                    raise                                             # остановка сервера: строка останется «в работе» и будет закрыта при следующем запуске
                self._cancel_requested.discard(protocol_id)
                task = asyncio.current_task()
                if task is not None:
                    task.uncancel()
                rec.status, rec.error = "cancelled", "Формирование отменено."
                rec.meta = self._failure_meta(info, once, "cancelled")
                await db.commit()
                self._emit("llm", "protocol_cancelled", rec, started, level="info", message=rec.error, data={"code": "cancelled"})
            except (PrivacyError, LlmError) as exc:
                rec.status, rec.error = "failed", exc.describe()
                rec.meta = self._failure_meta(info, once, exc.code)
                log.warning("Протокол не создан", extra={"protocol": str(protocol_id), "code": exc.code})
                await db.commit()
                self._emit("llm", "protocol_failed", rec, started, level="error", message=rec.error, data={"code": exc.code, "stage": "anonymizer" if isinstance(exc, PrivacyError) else "llm"})
            except SettingsError as exc:
                rec.status, rec.error = "failed", str(exc)[:480]
                rec.meta = self._failure_meta(info, once, "settings")
                await db.commit()
                if isinstance(exc, NothingToProcess):  # штатное отсутствие данных — не ошибка
                    self._emit("llm", "protocol_skipped", rec, started, level="info", message=rec.error, data={"stage": "empty"})
                else:
                    self._emit("llm", "protocol_failed", rec, started, level="error", message=rec.error, data={"stage": "settings"})
            except Exception:  # noqa: BLE001
                log.exception("Ошибка создания протокола", extra={"protocol": str(protocol_id)})
                rec.status, rec.error = "failed", "Внутренняя ошибка (см. журнал сервера)"
                rec.meta = self._failure_meta(info, once, "internal")
                await db.commit()
                self._emit("llm", "protocol_failed", rec, started, level="error", message=rec.error, data={"stage": "internal"})
        self._live.pop(protocol_id, None)
        await self._notify_document(protocol_id)

    async def live_progress(self, protocol_id: uuid.UUID) -> dict | None:
        """Ход идущего задания для интерфейса: прошедшее время, предел, этап и обработанные фрагменты — из любого процесса. None — задание не идёт или ещё в очереди."""
        name = f"protocol-{protocol_id}"
        if self._local_task(name) is not None or self.redis is None:
            return self._local_progress(name)
        try:
            raw = await self.redis.get(job_key(name))
        except Exception:  # noqa: BLE001
            return None
        return json.loads(raw) if raw else None

    def _cancel_local(self, name: str) -> bool:
        task = self._local_task(name)
        if task is None:
            return False
        if name.startswith("protocol-"):
            self._cancel_requested.add(uuid.UUID(name.removeprefix("protocol-")))
        task.cancel()
        return True

    async def cancel(self, protocol_id: uuid.UUID) -> bool:
        """Остановить формирование по просьбе пользователя: идущий запрос к модели отменяется (соединение закрывается), новые не отправляются.
        Задание в другом процессе останавливает его владелец (флаг в Redis, не позже JOB_BEAT_S). False — живой задачи нет нигде
        (документ уже готов или задание осиротело: его закрывает `recover_orphans`)."""
        name = f"protocol-{protocol_id}"
        if self._cancel_local(name):
            return True
        if not await self.job_alive(name):
            return False
        await self.redis.set(f"job:cancel:{name}", "1", ex=JOB_ALIVE_TTL_S * 3)
        return True

    async def recover_orphans(self) -> int:
        """Документы, которые числятся «в очереди» или «в работе», но живой задачи у них нет (сервер перезапускали): переводятся в конечное состояние.
        Стенограммы и материалы встречи не затрагиваются; пользователь может сформировать документ заново."""
        n = 0
        async with self._sm() as db:
            rows = (await db.execute(select(Protocol).where(Protocol.status.in_(("pending", "running")), Protocol.kind.in_(("protocol", "summary"))))).scalars().all()
            for rec in rows:
                if await self.job_alive(f"protocol-{rec.id}"):        # идёт здесь или в другом процессе/экземпляре — не трогаем
                    continue
                rec.status, rec.error = "failed", "Формирование прервано перезапуском сервера. Нажмите «Сформировать заново»: стенограмма и материалы встречи не затронуты."
                rec.meta = {**(rec.meta or {}), "failed": True, "error_code": "interrupted"}
                n += 1
            await db.commit()
        if n:
            log.warning("Прерванные формирования документов закрыты", extra={"count": n})
        return n

    async def _notify_document(self, protocol_id: uuid.UUID) -> None:
        """Готовность документа для подписчиков публичного API (события document.ready / document.failed). Сбой уведомления документ не затрагивает."""
        if self.on_document is None:
            return
        try:
            async with self._sm() as db:
                rec = await db.get(Protocol, protocol_id)
                meeting = await db.get(Meeting, rec.meeting_id) if rec else None
                if rec is not None and meeting is not None and rec.status in ("ready", "failed", "timeout", "cancelled"):
                    self.on_document(rec.kind, rec.id, meeting.id, meeting.room_id, "ready" if rec.status == "ready" else "failed", rec.error)
        except Exception:  # noqa: BLE001
            log.exception("Не удалось передать событие документа")

    @staticmethod
    def _aware(d: datetime | None) -> datetime | None:
        return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)

    def _timing_meta(self, info: dict, finished: datetime) -> dict:
        """Времена этапов документа: нажатие «Сформировать» → начало обработки → начало работы модели → готово; очередь, подготовка и работа модели отдельно."""
        req = self._aware(info.get("requested")) or info["started"]
        started, ls, lf = info["started"], info.get("llm_started"), info.get("llm_finished")

        def iso(d):
            return d.isoformat() if d else None

        def sec(a, b):
            return round((b - a).total_seconds(), 1) if a and b else None
        return {"requested_at": iso(req), "started_at": iso(started), "llm_started_at": iso(ls), "llm_finished_at": iso(lf), "finished_at": iso(finished),
                "queue_s": max(0.0, sec(req, started) or 0.0), "prepare_s": sec(started, ls), "llm_s": sec(ls, lf), "total_s": sec(req, finished)}

    def _failure_meta(self, info: dict, once: str | None, code: str) -> dict:
        """Метаданные неудачной попытки: модель и время — чтобы ошибки учитывались в статистике моделей."""
        m = {k: info[k] for k in ("model", "model_title", "llm_type", "llm_profile", "llm_source", "api_type") if k in info}
        m.update(self._timing_meta(info, datetime.now(timezone.utc)), failed=True, error_code=code)
        if "llm_started" in info and not info.get("llm_finished"):
            m["llm_s"] = round((datetime.now(timezone.utc) - info["llm_started"]).total_seconds(), 1)
        if once:
            m["llm_once"] = once
        return m

    @staticmethod
    async def mask_session(cfg, profile: str, people: list[str], work):
        """Единый этап обезличивания перед анализом: протокол, резюме, карта и стенограмма проходят его одинаково. `work(anon)` выполняется в потоке с одной сессией замен на встречу:
        участник везде обозначен одинаково. Таблица замен живёт только здесь и нигде не сохраняется.
        Обезличивание не останавливает документ: сбой полного разбора (нет моделей имён, внутренняя ошибка) — запасной разбор по правилам с предупреждением; исходный текст в модель не уходит."""
        policy = build_policy(cfg, profile)
        names = [p for p in people if p]
        try:
            return await asyncio.to_thread(lambda: work(Anonymizer(policy, names)))
        except Exception as exc:  # noqa: BLE001 — в журнал только тип ошибки, без текста встречи
            reason = "модели распознавания имён не установлены" if isinstance(exc, NlpUnavailable) else f"внутренняя ошибка {type(exc).__name__}"
            log.error("Обезличивание: полный разбор не выполнен, применён разбор по правилам", extra={"error": type(exc).__name__})
            return await asyncio.to_thread(lambda: work(RulesAnonymizer(policy, names, reason)))

    @classmethod
    async def _anonymize(cls, cfg, profile: str, text: str, att: dict, instruction: str = "") -> tuple[str, dict, dict, str]:
        """Материалы, список участников и инструкция пользователя → обезличенные: в том числе раздел «Присутствовали» и инструкция."""
        people = [p.get("name") or "" for p in att.get("people", [])] + [g.get("name") or "" for g in att.get("guests", [])]

        def work(anon):
            res = anon.process(text)
            alias = lambda v: anon.process(v).text if v else v          # noqa: E731 — те же замены, что в тексте
            safe = {"people": [{"name": alias(p.get("name") or ""), "title": p.get("title") or "", "department": alias(p.get("department") or ""),
                                "email": "", "phone": ""} for p in att.get("people", [])],
                    "guests": [{"name": alias(g.get("name") or ""), "status": g.get("status") or ""} for g in att.get("guests", [])]}
            return res, safe, alias(instruction)

        res, safe, instruction = await cls.mask_session(cfg, profile, people, work)
        log.info("Материалы обезличены", extra={"replaced": len(res.replacements), "categories": res.stats()})      # только числа: без значений и таблицы замен
        return res.text, safe, {"replaced": len(res.replacements), "categories": res.stats(), "warnings": res.warnings}, instruction

    async def plan(self, db: AsyncSession, meeting: Meeting, kind: str = "protocol", once: str | None = None, anonymize: str | None = None) -> dict:
        """Что произойдёт при создании протокола в этой комнате: готова ли LLM и будет ли текст обезличен (для окна подтверждения)."""
        room = meeting.room
        purpose = "summary" if kind == "summary" else "protocol"
        try:
            once_choice = parse_once(once)
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        llm = await resolve_llm(self.profiles, self.llm, db, room, meeting, purpose, once=once_choice)    # разово → встреча → комната → система
        llm.settings = await discover_window(llm.settings, ca_file=self._ca(), transport=self._transports.get("llm"))       # type: ignore[arg-type]
        eff = self.llm.effective(llm.settings)
        an_cfg = await self._svc.get(db, "anonymizer")
        room_default = room_privacy(an_cfg, room)[0]
        do_anonymize, profile = document_privacy(an_cfg, room, anonymize)
        from ..privacy import fetch_models  # noqa: PLC0415
        from ..privacy.names import NLP_DIR  # noqa: PLC0415

        nlp_ok = (not do_anonymize) or await asyncio.to_thread(fetch_models.ready, NLP_DIR)
        out = {"llm_ready": bool(eff.enabled) and llm.available, "llm_profile": llm.name, "llm_source": llm.source, "llm_note": llm.note, "llm_reason": llm.reason,
               "anonymize": do_anonymize, "anonymize_default": room_default, "anonymize_choice": anonymize or "", "anonymize_required": bool(an_cfg.required),
               "anonymize_available": bool(an_cfg.enabled or an_cfg.required), "anonymizer_profile": PROFILE_TITLES.get(profile) if do_anonymize else None, "anonymizer_ready": nlp_ok,
               "llm_model": eff.model if eff.enabled else None, "warnings": [], "input_chars": None, "once": bool(once_choice), "llm_api_type": eff.type}
        if not nlp_ok:
            out["warnings"].append("Обезличивание включено, но модели распознавания имён не установлены на сервере: документ будет обезличен по правилам "
                                   "(секреты, контакты, номера, участники встречи), имена людей вне списка участников могут остаться. "
                                   "Администратору: «Обезличивание → Общие» показывает причину.")
        tokens, tnote = eff.output_limit(purpose)
        out["max_output_tokens"], out["max_output_note"] = tokens, tnote
        out["job_limit_s"] = int((await self._svc.get(db, "protocol")).job_limit_s)         # type: ignore[attr-defined]
        if out["llm_ready"]:
            out["input_chars"] = len(await self.transcript_text(db, meeting, await self._tz(db)))
            pr = await self._svc.get(db, "protocol")
            limit = pr.max_input_chars   # type: ignore[attr-defined]
            if eff.context_window > 16000:
                limit = max(limit, min(1_000_000, int((eff.context_window - 8192 - 2500) * 2.0)))        # как при формировании: встреча, помещающаяся в окно, идёт одним запросом
            out["forecast"] = llm_stats.forecast(await llm_stats.recent_runs(db, 600), kind=purpose, model=eff.model, profile=llm.name, chars=out["input_chars"], limit=limit)
        return out

    def _emit(self, category: str, event: str, rec: Protocol, started: datetime, *, level: str = "info", message: str | None = None,
              data: dict | None = None) -> None:
        if self.journal is None:
            return
        ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        self.journal.emit(category, event, level=level, meeting_id=str(rec.meeting_id), message=message or f"{rec.kind}: {ms} мс",
                          data={"kind": rec.kind, "duration_ms": ms, "created_by": rec.created_by, **(data or {})})

    async def last_choice(self, db: AsyncSession, meeting_id: uuid.UUID, kind: str) -> str:
        """Режим обезличивания, выбранный для последнего документа этого вида этой встречи: окно формирования открывается с ним."""
        rec = (await db.execute(select(Protocol).where(Protocol.meeting_id == meeting_id, Protocol.kind == kind).order_by(Protocol.created_at.desc()).limit(1))).scalars().first()
        return str((rec.meta or {}).get("anonymize_choice") or "") if rec else ""

    async def _generate(self, db: AsyncSession, meeting_id: uuid.UUID, kind: str, instruction: str, *, once: str | None = None,
                        info: dict | None = None, budget: Budget | None = None, anonymize: str | None = None) -> tuple[str, dict]:
        info = info if info is not None else {}
        meeting = await db.get(Meeting, meeting_id)
        if meeting is None:
            raise SettingsError("Встреча не найдена")
        room = meeting.room
        purpose = "summary" if kind == "summary" else "protocol"
        try:
            once_choice = parse_once(once)
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        llm_res = await resolve_llm(self.profiles, self.llm, db, room, meeting, purpose, once=once_choice)   # системная → комната → встреча; для резюме своя цепочка
        if not llm_res.available:
            raise LlmError("unavailable", llm_res.reason or "")
        llm_cfg = llm_res.settings
        found = await discover_window(llm_cfg, ca_file=self._ca(), transport=self._transports.get("llm"))       # type: ignore[arg-type]
        if found.context_window != llm_cfg.context_window:
            llm_cfg = found
            llm_res.limit_note = "; ".join(x for x in (llm_res.limit_note, f"окно контекста {found.context_window} токенов определено автоматически по списку моделей провайдера") if x)
        eff_cfg = self.llm.effective(llm_cfg)
        info.update(model=eff_cfg.model, model_title=llm_res.name, llm_type=eff_cfg.type, api_type=eff_cfg.type, llm_profile=llm_res.name, llm_source=llm_res.source)
        pr_cfg = await self._svc.get(db, "protocol")
        tz = await self._tz(db)
        transcript = await self.transcript_text(db, meeting, tz, flat=True)
        materials = await build_materials(db, meeting, tz, transcript)
        if not materials.usable:
            raise NothingToProcess("В стенограмме нет реплик, а чат и доска пусты — протокол не создаётся")
        text = materials.text
        from .attendees import attendees as load_attendees  # noqa: PLC0415

        att = await load_attendees(db, meeting)          # единый источник для всех видов документа: снимок данных участников на момент встречи

        instruction = instruction.strip() or await self.default_instruction(db, meeting, kind)
        # 1. Обезличивание — по настройке комнаты (обязательное у администратора сильнее). Включено → сбой полного разбора = разбор по правилам с предупреждением: документ формируется, исходный текст в модель не уходит.
        an_cfg = await self._svc.get(db, "anonymizer")
        do_anonymize, an_profile = document_privacy(an_cfg, room, anonymize)       # выбор для этого документа; настройки комнаты и сервера не меняются
        await release(db)                                  # дальше — тяжёлая обработка и сетевые обращения: транзакция PostgreSQL не должна жить во время них
        stats: dict = {}
        if do_anonymize:
            text, att, stats, instruction = await self._anonymize(an_cfg, an_profile, text, att, instruction)
        else:
            log.info("Обезличивание для этого документа выключено — имена передаются в модель без замены (пароли и ключи маскируются всегда)",
                     extra={"meeting_id": str(meeting_id)})

        # 2. LLM получает только обезличенный текст. Инструкция — та, что подтвердил пользователь (при обезличивании — с теми же заменами, что в тексте).
        llm = self.llm.client(llm_cfg, ca_file=self._ca(), transport=self._transports.get("llm"), purpose=purpose)  # type: ignore[arg-type]
        limit = pr_cfg.max_input_chars   # type: ignore[attr-defined]
        warnings: list[str] = list(stats.get("warnings") or [])
        # Ответы модели по фрагментам, уже полученные для этой встречи другим документом (карта, протокол, резюме) той же моделью: повторять запрос к модели незачем.
        # Читается только сохранённое при формировании; пока запрос к модели не совпал побайтно, кэш не используется.
        cache = FactsCache(await load_facts(db, meeting_id, eff_cfg.model))
        start_local = meeting.started_at.astimezone(tz)
        time_base = {"offset_s": start_local.hour * 3600 + start_local.minute * 60 + start_local.second}
        out_cap, _ = eff_cfg.output_limit(purpose)
        if eff_cfg.context_window > 16000:
            # Окно контекста известно: встреча, которая в него помещается (с запасом ≈ 8 тыс. токенов под документ), идёт ОДНИМ запросом, а не заметками по частям — это быстрее и без потерь.
            # Русский текст — ≈ 2 знака на токен (берём с запасом). Заданный администратором предел «Максимум знаков стенограммы» в этом случае только расширяется, а не сужается.
            limit = max(limit, min(1_000_000, int((eff_cfg.context_window - 8192 - 2500) * 2.0)))
        ext_limit = external_fragment_chars(eff_cfg.context_window or 0, out_cap, limit)
        await release(db)
        info["llm_started"] = datetime.now(timezone.utc)
        try:
            pipe = await run_llm_pipeline(llm, kind=kind, instruction=instruction, text=text, limit=limit, anonymized=do_anonymize,
                                          has_sources=bool(materials.chat_messages or materials.whiteboard_shapes), mixed=text is not transcript,
                                          external_structured=getattr(pr_cfg, "external_mode", "free") == "structured", attendees=att, budget=budget,
                                          cache=cache, model=eff_cfg.model, external_limit=ext_limit, out_cap=out_cap)
        finally:
            info["llm_finished"] = datetime.now(timezone.utc)
            info["llm_stats"] = dict(llm.stats)
        warnings += pipe.warnings
        out = pipe.text
        if kind == "protocol" and not pipe.structured:         # свободный режим / текстовый запасной путь: раздел «Присутствовали» добавляет код
            from .doc_render import inject_attendees  # noqa: PLC0415

            out = inject_attendees(out, att)
        meta = {"model": eff_cfg.model, "llm_type": eff_cfg.type, "warnings": warnings, "truncated": pipe.truncated,  # type: ignore[attr-defined]
                "llm_calls": pipe.calls, "parts": pipe.parts, "structured": pipe.structured or None,
                "prompt_tokens": pipe.prompt_tokens, "completion_tokens": pipe.completion_tokens,
                "anonymized_replaced": stats.get("replaced"), "anonymized_categories": stats.get("categories") or None, "anonymized": do_anonymize, "anonymize_choice": anonymize or None,
                "llm_profile": llm_res.name, "llm_source": llm_res.source, "llm_note": llm_res.note,
                "anonymizer_profile": PROFILE_TITLES.get(an_profile) if do_anonymize else None, "generated_at": utcnow().isoformat(),
                "sources": materials.meta(), "time_base": time_base, "facts": pipe.facts or None, "diag": {**pipe.diag, "cache_hits": cache.hits} if pipe.diag else None}
        st = llm.stats
        sstats = (pipe.structured or {}).get("stats") or {}
        meta.update(coverage=(pipe.structured or {}).get("coverage"),
                    model_title=info["model_title"], api_type=info["api_type"], input_chars=len(text), output_chars=len(out), chunks=pipe.parts,
                    retries=int(sstats.get("length_retries", 0)) + int(sstats.get("json_retries", 0)) + int(st.get("empty_retries", 0)),
                    llm_calls=max(pipe.calls, st["calls"]), length_hits=st["length"], finish=dict(st["finish"]),
                    max_tokens=st["max_tokens"] or None, limit_requested=llm_res.limit_requested, limit_applied=st["max_tokens"] or None,
                    limit_note=limit_report(llm_res, eff_cfg, purpose, st), llm_source=llm_res.source)
        return out, meta

    async def _export_generated(self, db: AsyncSession, rec: Protocol) -> None:
        cfg = await self._svc.get(db, "storage")
        if not cfg.export_summary or not rec.content:  # type: ignore[attr-defined]
            return
        storage = await self._open(db, "storage", PROTOCOLS)
        if not storage:
            return
        prev = (await db.execute(select(Protocol).where(Protocol.meeting_id == rec.meeting_id, Protocol.kind == "transcript",
                                                         Protocol.status == "ready").order_by(Protocol.created_at.desc()))).scalars().first()
        meeting = await db.get(Meeting, rec.meeting_id)
        if meeting is None:
            return
        tz = await self._tz(db)
        await release(db)                                  # запись в файловое хранилище (сеть, SMB, WebDAV) идёт без транзакции PostgreSQL
        name = "official-protocol.md" if rec.kind == "protocol" else "summary.md"
        try:
            dir_rel = (prev.meta or {}).get("dir") if prev else None
            dir_rel = dir_rel or await unique_meeting_dir(storage, meeting_relpath(meeting.room.name, meeting.started_at.astimezone(tz), meeting.id))
            loc = await storage_call(storage.write_bytes, f"{dir_rel}/{name}", (rec.content + "\n").encode("utf-8"))
            rec.meta = {**(rec.meta or {}), "dir": dir_rel, "location": loc, "profile": str(getattr(storage, "profile_id", None) or "")}
            rec.error, rec.file_state = None, "ok"          # файл только что записан: прежнее «missing» или «archived» (старое хранилище) больше не относится к нему
            await db.commit()
            await self._mark_manifest(rec.meeting_id)
        except StorageError as exc:
            rec.error = EXPORT_PENDING     # текст готов и остаётся доступен: не выгружен только файл
            await db.commit()
            log.error("Выгрузка протокола не удалась, будет повтор", extra={"protocol": str(rec.id), "error": str(exc)})

    async def retry_text_exports(self, db: AsyncSession) -> int:
        """Стенограммы с чатом и доской и документы, которые не удалось записать в хранилище сразу."""
        storage = await self._open(db, "storage", TRANSCRIPTS)
        if storage is None:
            return 0
        ids = (await db.execute(select(Protocol.id).join(Meeting, Meeting.id == Protocol.meeting_id).where(
            Meeting.finalized_at.is_not(None), or_(and_(Protocol.kind == "transcript", Protocol.status == "failed"), Protocol.error == EXPORT_PENDING))
            .order_by(Protocol.created_at, Protocol.id))).scalars().all()
        tz, n = await self._tz(db), 0
        for pid in ids:
            rec = await db.get(Protocol, pid)
            if rec is None:
                continue
            if rec.kind == "transcript":
                meeting = await db.get(Meeting, rec.meeting_id)
                await self._export_transcript(db, meeting, tz)
            else:
                await self._export_generated(db, rec)
            if rec.status == "ready" and rec.error is None:
                n += 1
                await self._mark_manifest(rec.meeting_id)
            elif await storage_down(storage):
                break
        return n

    # ------------------------------------------------------------------------- хранение
    @staticmethod
    def _drop_text_copies(storage: StorageBackend, directory: str, names: tuple[str, ...]) -> None:
        """Только файлы, которые пишет сервер: каталог целиком не удаляется, чужое в нём остаётся. Паспорт уходит вместе с последним материалом папки: описывать ему больше нечего."""
        for name in names:
            storage.delete(f"{directory}/{name}")
            if storage.exists(f"{directory}/{name}"):
                raise StorageError(f"файл {name} остался в хранилище после удаления")
        if not any(classify(n) for n in storage.list_dir(directory)):
            storage.delete(f"{directory}/{MANIFEST_FILE}")

    @staticmethod
    def _has_text_copies(stores: list[tuple[StorageBackend, tuple[str, ...]]], directory: str) -> bool:
        return any(storage.exists(f"{directory}/{name}") for storage, names in stores for name in names)

    async def purge_text_copies(self, db: AsyncSession, meeting_ids: list[uuid.UUID]) -> tuple[int, dict[tuple[uuid.UUID, str, str], str]]:
        """Удаление по сроку текста: копии стенограммы, протокола, резюме, чата и доски в том хранилище, куда их выгрузили.
        Ответ — (сколько каталогов очищено, {(встреча, каталог, профиль): причина сбоя}).
        Встречи, восстановленные из хранилища, не трогаем: их исходные файлы обещано не менять, а срок от старой даты завершения истёк бы сразу после восстановления.
        Не трогаем и файлы хранилища, выведенного из работы (archived)."""
        rows = (await db.execute(select(Protocol.meeting_id, Protocol.meta, Protocol.file_state).where(Protocol.meeting_id.in_(meeting_ids)))).all()
        current, prefixes = await doc_owners(db, self.files)
        # пустой profile — выгрузка со старыми настройками без профиля: если теперь профиль есть, хранилище находим по адресу файла
        pairs = {(mid, meta["dir"], doc_owner({**meta, "profile": meta.get("profile") or None}, "", prefixes))
                 for mid, meta, state in rows if meta and meta.get("dir") and not meta.get("restored") and state != "archived"}
        cleared, failed, unknown = 0, {}, []
        stores: dict[str, list] = {}
        down: dict[str, str] = {}
        for key in pairs:
            mid, directory, pid = key
            try:
                if pid in down:
                    raise StorageError(down[pid])
                if pid not in stores:
                    stores[pid] = [(await self._docs_storage(db, pid, folder), names) for folder, names in TEXT_COPIES]
                    await release(db)                      # удаление в хранилище (сеть, SMB, WebDAV) идёт без транзакции PostgreSQL
                if any(storage is None for storage, _names in stores[pid]):
                    raise StorageError("хранилище документов выключено или недоступно — файлы могли остаться в нём")
                if not pid and current and not await storage_call(self._has_text_copies, stores[pid], directory):
                    unknown.append(directory)              # в нынешнем хранилище файлов нет, а в каком они — неизвестно
                    continue
                for storage, names in stores[pid]:
                    await storage_call(self._drop_text_copies, storage, directory, names)
                cleared += 1
            except (StorageError, OSError) as exc:
                failed[key] = (str(exc) or type(exc).__name__)[:300]
                storage = stores[pid][0][0] if pid in stores else None
                if pid not in down and (storage is None or await storage_down(storage)):
                    down[pid] = failed[key]
        if unknown:
            log.warning("Копии текстов не удалены: неизвестно, в какое хранилище их выгрузили", extra={"folders": unknown[:20], "count": len(unknown)})
            if self.journal is not None:
                self.journal.emit("storage", "retention_copies_unknown", level="warn", data={"count": len(unknown), "folders": unknown[:20]},
                                  message=f"Срок текста истёк, но копии {len(unknown)} встреч не удалены из хранилища документов: неизвестно, в какое хранилище их выгрузили")
        return cleared, failed

    async def purge_recording(self, db: AsyncSession, rec: Recording) -> bool:
        return await self.delete_recording(db, rec)
