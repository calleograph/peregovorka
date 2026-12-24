"""Фабрика приложения FastAPI."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
import uuid
from pathlib import Path
from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from redis.asyncio import Redis
from starlette.datastructures import MutableHeaders

from .services.avatars import AvatarStore
from .services.multifactor import Multifactor
from .services.room_icons import RoomIconStore
from .services.branding import BrandingStore
from .profiles.service import ProfileEnrichment
from .publicapi import ids as public_ids
from .publicapi.jobs import JobRunner
from .publicapi.requestlog import RequestLogWriter
from .publicapi.webhooks import WebhookService
from .publicapi.routes import router as public_router
from .api import recorder as recorder_api, live_diag as live_diag_api, admin_cdn, admin_privacy, admin_components, admin_video, admin_live, live as live_api, chats as chats_api, room_calls as room_calls_api, desktop as desktop_api, signing as signing_api, dictation as dictation_api, meeting_access, room_icons as room_icons_api, room_groups as room_groups_api, room_journal, api_docs, config_backup as config_backup_api, media as media_api, storage_admin as storage_admin_api, site as site_api, admin, admin_bitrix, admin_public_api, admin_webhooks, admin_asr, admin_access, admin_mail, admin_storage_sync, admin_auto_backup, admin_crypto, admin_multifactor, auth_multifactor, auth_totp, outlook as outlook_api, admin_outlook, peer_rooms as peer_rooms_api, captcha as captcha_api, delivery as delivery_api, meeting_settings, maps as maps_api, room_memory as room_memory_api, admin_journal, admin_llm, admin_sip, telephony, admin_system, admin_security, admin_ip_access, admin_sec_events, admin_captcha_test, admin_network, admin_restore, calendar as calendar_api, admin_performance, admin_updates, auth, client, collab, guest, health, internal, profile, meetings, moderation, room_manage, rooms, templates, ws
from .auth.deps import client_ip
from .auth.directory import DirectoryClient
from .auth.service import AuthService
from .auth.guests import GuestSessionStore
from .auth.sessions import SessionStore
from .auth.throttle import LoginThrottle
from .config import Settings, get_settings
from .db import create_engine, create_health_engine, create_session_maker, pool_plan
from .services import db_health
from .services.leader import Leader
from .logging_setup import configure_logging, request_id_var
from .services.api_profiles import ProfileService
from .services.asr_bridge import AsrBridge
from .services.audit import audit_ctx, session_fingerprint, set_audit_key, set_journal_sink
from .services.events import EventHub
from .services.live_diag import LiveDiag
from .services.perf import PerfHub
from .services.chat_files import ChatFilesService
from .services.journal import Journal, run_journal_retention
from .security.secretbox import SecretBox, SecretBoxError
from .services.meetings import MeetingService
from .services.conv_map import MapService
from .services.protocols import ProtocolService
from .services.ca_bundle import CaBundleService
from .services.audit import audit_now, write_audit
from .services.mail import MailService
from .services.reconcile import Reconciler
from .services.mail_delivery import DeliveryService
from .services.ldap_profiles import LdapService, ProfileDirectory
from .services.legacy_ldap import LegacyLdapMigrator
from .services.sip import SipGateway, SipRouting, SipService
from .services.outlook_sync import SyncRunner
from .util_errors import describe_error
from .services.settings import SettingsService
from .workers.asr_sync import run_asr_sync
from .workers.mail_queue import run_mail_queue
from .workers.storage_sync import run_storage_sync
from .workers.reaper import run_steps
from .workers.autoupdate import run_autoupdate
from .services.auto_backup import AutoBackup, run_auto_backup
from .services.autoupdate import AutoUpdater
from .workers.retention import run_deletions, run_exports, run_retention
from .workers.segment_consumer import run_consumer

log = logging.getLogger("app")
_RID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def make_redis(settings: Settings) -> Redis:
    """Клиент Redis с ОЖИДАЮЩИМ пулом: при пике запросов команды ждут свободное соединение (до `db_pool_timeout_s`), а не падают с MaxConnectionsError (раньше это были HTTP 500).
    Обрыв соединения (перезапуск или переключение Redis) — до 6 повторов с паузой 0,1→1 с: перезапуск проходит без ошибок у пользователей (замер: 0 ошибок против
    ~500 на 10 тыс. команд без повторов). Дольше — ответ 503 (redis_unavailable)."""
    from redis.asyncio import BlockingConnectionPool  # noqa: PLC0415
    from redis.asyncio.retry import Retry  # noqa: PLC0415
    from redis.backoff import ExponentialBackoff  # noqa: PLC0415
    from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError  # noqa: PLC0415

    plan = pool_plan(settings, background=False)
    limit = settings.redis_max_connections or max(200, 3 * (plan["pool_size"] + plan["max_overflow"]))
    return Redis(connection_pool=BlockingConnectionPool.from_url(settings.effective_redis_url, max_connections=limit, timeout=settings.db_pool_timeout_s, decode_responses=True,
                                                               retry=Retry(ExponentialBackoff(cap=1.0, base=0.1), 6),
                                                               retry_on_error=[RedisConnectionError, RedisTimeoutError]))


class RequestContext:
    """Идентификатор запроса, контекст журнала аудита и базы, заголовки безопасности, строка журнала на каждый запрос API.
    Чистый ASGI, а не @app.middleware("http"): тот запускает обработчик отдельной задачей с потоками памяти — заметная доля цены лёгкого запроса."""

    def __init__(self, app, settings: Settings):
        self.app, self.settings = app, settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        path = scope["path"]
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if _RID_RE.match(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        ctx_token = audit_ctx.set({"ip": client_ip(request), "user_agent": (request.headers.get("user-agent") or "")[:300] or None,
                                   "session": session_fingerprint(request.cookies.get(self.settings.cookie_name))})
        started = time.perf_counter()
        db_ctx = db_health.db_context.set(f"{scope['method']} {path}")
        status = 0

        async def send_with_headers(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                h = MutableHeaders(scope=message)
                h["X-Request-ID"] = rid
                h.setdefault("X-Content-Type-Options", "nosniff")
                h.setdefault("Referrer-Policy", "same-origin")
                if path.startswith("/api/"):
                    h.setdefault("Cache-Control", "no-store")  # ответы API (персональные данные, токены) не кэшируются
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            log.exception("Необработанная ошибка", extra={"path": path, "method": scope["method"]})
            raise
        finally:
            request_id_var.reset(token)
            audit_ctx.reset(ctx_token)
            db_health.db_context.reset(db_ctx)
        if status == 403 and path.startswith("/api/") and not path.startswith("/api/v1/health"):
            try:        # ошибки проверки прав — в журнал безопасности (не чаще раза в минуту на адрес и путь); отказы самого защитного слоя пишутся им самим
                ev = getattr(scope["app"].state, "secevents", None)
                if ev is not None and not scope.get("pg_gate_denied"):
                    await ev.emit("permission_denied", ip=client_ip(request), account="", result="denied", reason=f"{scope['method']} {path[:100]}", component="api", level="info", dedupe=path[:100])
            except Exception:  # noqa: BLE001
                pass
        if path.startswith("/api/") and not path.startswith("/api/v1/health"):
            log.info("http", extra={"method": scope["method"], "path": path, "status": status,
                                    "ms": int((time.perf_counter() - started) * 1000), "request_id_echo": rid})


def start_reason(stat: str | None = None, uptime: float | None = None, ticks: int = 0) -> tuple[str, str, str]:
    """Что на самом деле случилось при старте процесса: запуск контейнера и замена одного рабочего процесса выглядят для людей одинаково, а причины у них разные."""
    try:
        started_s = int((stat or Path("/proc/1/stat").read_text()).rsplit(")", 1)[1].split()[19]) / (ticks or os.sysconf("SC_CLK_TCK"))
        age = (uptime if uptime is not None else float(Path("/proc/uptime").read_text().split()[0])) - started_s
    except (OSError, ValueError, IndexError):
        return "app_started", "info", "Приложение запущено."
    if os.getpid() != 1 and age > 60:      # shortcut: миграции дольше минуты при нескольких процессах тоже попадут сюда; отличить можно будет только меткой первого запуска
        return "app_worker_restarted", "warn", f"Рабочий процесс приложения заменён внутри работающего контейнера (контейнер работает {int(age // 60)} мин): прежний процесс завершился или не отвечал. Соединения этого процесса переподключились."
    return "app_started", "info", "Контейнер приложения запущен."


async def _config_sync(session_maker, directory, every: float = 30.0) -> None:
    """Настройки, которые каждый процесс держит в памяти, меняет только процесс, принявший запрос. Здесь остальные их догоняют."""
    from .services import storage_encryption  # noqa: PLC0415

    while True:
        await asyncio.sleep(every)
        try:
            async with session_maker() as db:
                if hasattr(directory, "reload_if_changed"):
                    await directory.reload_if_changed(db)
                await storage_encryption.reload_if_changed(db)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — следующий проход повторит
            log.exception("Не удалось сверить настройки с базой")


def create_app(
    settings: Settings | None = None,
    *,
    redis_factory: Callable[[Settings], Redis] | None = None,
    directory_factory: Callable[[Settings], DirectoryClient] | None = None,
    start_workers: bool = True,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings)                              # запросы пользователей
        sqlite = str(settings.sqlalchemy_url).startswith("sqlite")
        bg_engine = engine if sqlite else create_engine(settings, background=True)       # фоновые задачи (LLM, экспорт, карты, рассылка): свой пул, чужие запросы не вытесняет
        health_engine = create_health_engine(settings)               # крошечный пул проверок готовности и статистики
        if not sqlite and (note := pool_plan(settings, background=False)["note"]):
            log.warning(note, extra={"error": "db_pool_over_limit"})
        db_stats = db_health.DbStats()
        db_health.install(engine, "api", db_stats, settings.db_hold_warn_s)
        if bg_engine is not engine:
            db_health.install(bg_engine, "background", db_stats, settings.db_hold_warn_s)
        session_maker = create_session_maker(engine)
        bg_sm = create_session_maker(bg_engine)
        redis = redis_factory(settings) if redis_factory else make_redis(settings)
        bridge = AsrBridge(redis)
        meetings_svc = MeetingService(settings, redis, bridge)
        sessions = SessionStore(redis, settings)
        try:
            box = SecretBox(settings.app_master_key) if settings.app_master_key else None
        except SecretBoxError:
            log.error("APP_MASTER_KEY некорректен — секретные настройки недоступны")
            box = None
        settings_svc = SettingsService(box)
        journal = Journal(bg_sm, settings_svc, settings.data_dir)
        profiles = ProfileService(settings_svc)
        ca = CaBundleService(settings.data_dir, settings.ldap_ca_file)
        ldap_service = LdapService(settings_svc, ca)
        directory = directory_factory(settings) if directory_factory else ProfileDirectory(settings, ldap_service)
        protocols = ProtocolService(settings, bg_sm, settings_svc, transports=getattr(app.state, "test_transports", None))
        meetings_svc.settings_svc = settings_svc
        meetings_svc.sessions = sessions
        protocols.journal = journal
        loop = asyncio.get_running_loop()

        def _smb_failure(message: str, data: dict) -> None:
            # Файловые операции выполняются в рабочих потоках, а очередь журнала принадлежит циклу приложения.
            try:
                loop.call_soon_threadsafe(lambda: journal.emit("storage", "smb_operation_failed", level="warn", message=message, data=data))
            except RuntimeError:
                pass  # приложение уже завершилось

        protocols.files.on_smb_failure = _smb_failure
        protocols.profiles = profiles
        protocols.maps = MapService(protocols)
        protocols.maps.journal = journal
        app.state.maps = protocols.maps
        from .services.room_memory import MemoryService  # noqa: PLC0415

        protocols.memory = MemoryService(protocols)           # память комнаты: связывает темы карт разных встреч (services/room_memory.py)
        app.state.memory = protocols.memory
        meetings_svc.on_ended = lambda mid: protocols.spawn(protocols.finalize(mid), f"finalize-{mid}")

        app.state.settings = settings
        app.state.engine = engine
        app.state.session_maker = session_maker
        app.state.bg_session_maker = bg_sm
        app.state.db_stats = db_stats
        app.state.health_engine = health_engine
        app.state.redis = redis
        from .services.selfaddr import SelfAddress  # noqa: PLC0415
        app.state.selfaddr = SelfAddress(settings, redis)                 # адрес сервера для ссылок и адреса входа при смене домена (services/selfaddr.py)
        protocols.redis = redis                           # реестр живых заданий (протоколы, карты): ход, отмена и «сироты» — во всех процессах
        app.state.event_hub = EventHub(redis)             # единый подписчик Redis для всех WebSocket (services/events.py)
        app.state.event_hub.start()
        app.state.perf = PerfHub(settings, redis, session_maker)          # показатели нагрузки и очередь тяжёлых фоновых задач (services/perf.py)
        app.state.directory = directory
        app.state.bridge = bridge
        app.state.meetings = meetings_svc
        from .services.stage import StageService  # noqa: PLC0415
        app.state.stage = StageService(redis, meetings_svc)                  # сцена ведущего (Spotlight) для всех участников встречи
        app.state.sessions = sessions
        app.state.guest_sessions = GuestSessionStore(redis)
        app.state.settings_svc = settings_svc
        from .security.netcfg import NetCfgHolder  # noqa: PLC0415
        app.state.netcfg = NetCfgHolder(settings)
        from .security.allownets import AllowHolder  # noqa: PLC0415
        from .security.wafcfg import PolicyHolder  # noqa: PLC0415
        app.state.allownets = AllowHolder(settings)
        app.state.policies = PolicyHolder()
        app.state.protocols = protocols
        from .services.video_rec import VideoRecorder  # noqa: PLC0415
        app.state.video = meetings_svc.video = VideoRecorder(settings, bg_sm, redis, settings_svc, export=protocols.export_recording, journal=journal)     # видеозапись (LiveKit Egress)
        from .services.live import LiveBroadcaster  # noqa: PLC0415
        app.state.live = meetings_svc.live = LiveBroadcaster(settings, bg_sm, redis, settings_svc, api=app.state.video.api, video=app.state.video, journal=journal)   # трансляции
        from .services.live_destinations import Destinations  # noqa: PLC0415
        app.state.live.destinations = app.state.destinations = Destinations(settings_svc, redis, app.state.video.api, journal=journal)      # внешние площадки трансляций
        if settings.live_relay_url:
            from .services.live_relay import RelayClient  # noqa: PLC0415

            app.state.destinations.relay = RelayClient(settings.live_relay_url, settings.internal_api_token)        # площадки вне конвейера Egress
        from .services.cdn import CdnService  # noqa: PLC0415
        from .services.cdn_jobs import CdnJobs  # noqa: PLC0415

        app.state.cdn = CdnService(settings, settings_svc, redis, journal=journal)          # свои узлы CDN (раздача HLS)
        app.state.cdn_jobs = CdnJobs(app)
        app.state.live_diag = LiveDiag(settings, bg_sm, redis, settings_svc, live=app.state.live, perf=app.state.perf, journal=journal, cdn=app.state.cdn)     # диагностика эфиров
        app.state.live.diag = app.state.live_diag
        app.state.live.prepare()
        app.state.live.on_air = meetings_svc.set_broadcast_media        # комната трансляции: распознавание и запись — с начала эфира
        protocols.gate = app.state.perf.gate
        app.state.avatars = AvatarStore(settings.data_dir)
        app.state.room_icons = RoomIconStore(settings.data_dir)
        app.state.branding = BrandingStore(settings.data_dir)
        app.state.enrichment = ProfileEnrichment(bg_sm, settings_svc, app.state.avatars, journal, transports=getattr(app.state, "test_transports", None), ca_file=settings.ldap_ca_file or None)
        app.state.llm = protocols.llm
        app.state.api_log = RequestLogWriter(bg_sm, settings_svc)
        app.state.api_log.start()
        # публичный API, этап 2: события (webhooks) и фоновые задачи; воркеры стартуют ниже вместе с остальными
        webhooks = WebhookService(bg_sm, settings_svc, journal, transports=getattr(app.state, "test_transports", None), ca_file=settings.ldap_ca_file or None)
        app.state.webhooks = webhooks
        app.state.jobs = JobRunner(bg_sm, settings_svc, protocols, webhooks, journal)

        def _meeting_event(event: str, m) -> None:
            r = m.room
            data = {"meeting_id": public_ids.pub("meeting", m.id), "room": {"id": public_ids.pub("room", r.id), "slug": r.slug, "name": r.name}, "started_at": m.started_at.isoformat()}
            if event == "meeting.ended":
                data.update(ended_at=m.ended_at.isoformat() if m.ended_at else None, end_reason=m.end_reason)
            webhooks.emit_safe(event, data, room_id=r.id)

        def _document_event(kind: str, doc_id, meeting_id, room_id, status: str, error) -> None:
            data = {"meeting_id": public_ids.pub("meeting", meeting_id), "kind": kind, "document_id": public_ids.pub("map" if kind == "map" else "protocol", doc_id)}
            if status != "ready":
                data["error"] = (error or "")[:300]
            webhooks.emit_safe("document.ready" if status == "ready" else "document.failed", data, room_id=room_id)

        meetings_svc.on_event = _meeting_event
        protocols.on_document = _document_event
        # SIP-телефония (LiveKit SIP): профили, шлюз к LiveKit API, исходящие звонки и маршрутизация входящих
        app.state.auto_backup = AutoBackup(app)


        async def _verify_backup(_target: str) -> str | None:
            run = await app.state.auto_backup.verify(None, None)
            return None if run.status == "ok" or "Нет копии" in (run.message or "") or "ключ" in (run.message or "") else run.message
        app.state.autoupdate = AutoUpdater(bg_sm, settings_svc, redis, settings.data_dir, settings.app_version)
        app.state.sip = SipService(settings_svc)
        from .services.manifest import ManifestService  # noqa: PLC0415

        protocols.manifests = app.state.manifests = ManifestService(protocols.files, settings.recordings_path, settings.app_master_key, redis, journal)
        from .services.restore import RestoreService  # noqa: PLC0415

        async def _restore_audit(*, actor, action, target_id, details):
            await audit_now(app, actor_user_id=None, actor_name=actor, action=action, target_type="storage", target_id=target_id, details=details)

        app.state.restore = RestoreService(bg_sm, protocols.files, settings_svc, redis, settings.recordings_path, settings.app_master_key, journal, _restore_audit)
        app.state.outlook_sync = SyncRunner(settings_svc, journal, getattr(app.state, "test_transports", {}).get("outlook_sync"))
        app.state.sip_gateway = SipGateway(settings)
        app.state.sip_routing = SipRouting(app.state.sip, app.state.sip_gateway, session_maker)
        app.state.files = protocols.files
        protocols.chat_files = ChatFilesService(protocols.files, settings_svc, journal)
        app.state.chat_files = protocols.chat_files
        app.state.journal = journal
        app.state.sip_routing.journal = journal
        meetings_svc.on_started = lambda mid: protocols.spawn(app.state.sip_routing.on_meeting_started(mid), f"sip-start-{mid}")  # spawn хранит ссылку: голую задачу мог собрать сборщик мусора
        meetings_svc.on_ended_extra = lambda mid: protocols.spawn(app.state.sip_routing.on_meeting_ended(mid), f"sip-end-{mid}")
        app.state.profiles = profiles
        mail = MailService(settings_svc, ca)
        delivery = DeliveryService(bg_sm, settings_svc, mail, protocols, directory, lambda: app.state.selfaddr.base, journal)
        delivery.redis = redis
        protocols.after_finalize = delivery.run_auto
        async def _sync_audit(db, *, actor, action, target_id, details):
            await write_audit(db, actor_user_id=None, actor_name=actor, action=action, target_type="storage", target_id=target_id, details=details)

        reconciler = Reconciler(bg_sm, protocols.files, settings.recordings_path, journal, _sync_audit, settings.app_master_key or "")
        app.state.reconciler = reconciler
        from .services.storage_stats import StorageStats  # noqa: PLC0415
        from .services.transfer import TransferService  # noqa: PLC0415
        app.state.storage_stats = StorageStats(bg_sm, protocols, redis)
        app.state.transfers = TransferService(bg_sm, protocols, journal, _sync_audit)
        from .services.storage_migration import StorageMigrations  # noqa: PLC0415
        app.state.migrations = StorageMigrations(bg_sm, protocols.files, settings_svc, protocols, journal, _sync_audit)
        app.state.migrations.verify_backup = _verify_backup
        from .services.waveforms import WaveformService  # noqa: PLC0415
        protocols.waveforms = app.state.waveforms = WaveformService(bg_sm, protocols)
        app.state.mail = mail
        app.state.delivery = delivery
        app.state.ca = ca
        app.state.cdn.ca_bundle = ca.bundle_path
        app.state.ldap = ldap_service
        from .security.events import SecurityEvents  # noqa: PLC0415
        from .security.loginguard import LoginGuard  # noqa: PLC0415
        guard = LoginGuard(redis)                                     # центральная защита входа: счётчики в Redis, общие для всех экземпляров backend
        guard.bind(settings_svc, session_maker)
        app.state.login_guard = guard
        app.state.secevents = guard.events = SecurityEvents(app)     # журнал безопасности
        app.state.auth = AuthService(settings, directory, LoginThrottle(redis, settings, guard), sessions)
        app.state.auth.settings_svc = settings_svc
        app.state.auth.multifactor = app.state.multifactor = Multifactor(redis, transport=(getattr(app.state, "test_transports", None) or {}).get("multifactor"), ca_file=settings.ldap_ca_file or None)

        # Набор CA и подключения к каталогу из базы. Два РАЗНЫХ шага: сбой перестройки набора CA (например, нет прав на каталог /data/ca)
        # не должен лишать приложение каталога — иначе вход по домену молча превращается в «not_configured» (реальный сбой при обновлении до 0.3.0).
        # Причина сбоя пишется в журнал безопасным описанием (класс ошибки, ошибка ОС, путь) — без секретов.
        app.state.boot_errors = {}
        legacy = LegacyLdapMigrator(settings, ldap_service, ca, settings_svc)
        app.state.legacy_ldap = legacy
        try:
            async with session_maker() as boot_db:
                try:
                    await ca.rebuild(boot_db)
                except Exception as exc:  # noqa: BLE001
                    app.state.boot_errors["ca"] = describe_error(exc)
                    log.error("Не удалось собрать набор CA: %s (проверьте права на каталог данных; администратору: Администрирование → Обзор → «Исправить автоматически»)",
                              app.state.boot_errors["ca"], extra={"error": "boot_ca_failed"})
                try:
                    if hasattr(directory, "reload"):
                        await directory.reload(boot_db)
                except Exception as exc:  # noqa: BLE001
                    app.state.boot_errors["directory"] = describe_error(exc)
                    log.error("Не удалось загрузить подключения к каталогу: %s", app.state.boot_errors["directory"], extra={"error": "boot_directory_failed"})
        except Exception as exc:  # noqa: BLE001
            app.state.boot_errors["database"] = describe_error(exc)
            log.warning("Не удалось загрузить подключения к каталогу: база недоступна (%s; при первом запуске до миграций это нормально)", app.state.boot_errors["database"],
                        extra={"error": "boot_load_failed"})
        try:
            await protocols.recover_orphans()            # документы «в работе» после перезапуска сервера закрываются понятным состоянием
        except Exception as exc:  # noqa: BLE001
            log.warning("Не удалось закрыть прерванные формирования документов (%s)", describe_error(exc))
        tasks: list[asyncio.Task] = []
        if start_workers:                                       # до первого запроса загружаем политики: окно «ограничение ещё не применено» после перезапуска недопустимо
            await app.state.netcfg.refresh(settings_svc, session_maker)
            await app.state.allownets.refresh(settings_svc, session_maker)
            await app.state.policies.refresh(settings_svc, session_maker, redis)
        if start_workers:                                       # в тестах фоновые циклы не запускаются (конкурируют за SQLite): снимки обновляются при записи настроек и по явному вызову
            tasks.append(asyncio.create_task(app.state.netcfg.run(settings_svc, session_maker), name="netcfg"))        # настройки определения адреса клиента (security/netcfg.py)
            tasks.append(asyncio.create_task(app.state.allownets.run(settings_svc, session_maker), name="allownets"))  # доверенные подсети (security/allownets.py)
            tasks.append(asyncio.create_task(_config_sync(bg_sm, directory), name="config-sync"))                       # каталог и ключи шифрования: изменения других процессов
            tasks.append(asyncio.create_task(app.state.policies.run(settings_svc, session_maker, redis), name="waf-policies"))  # WAF и список заблокированных адресов (security/wafcfg.py)
            tasks.append(asyncio.create_task(app.state.selfaddr.run(), name="selfaddr"))                                 # основной адрес в DNS: ссылки от живого адреса
        if start_workers:
            app.state.secevents.start()                                                                              # запись событий безопасности пачками
        journal.start()
        set_journal_sink(journal.emit)
        set_audit_key(settings.app_master_key)
        from .services import storage_encryption as _se  # noqa: PLC0415

        try:
            app.state.storage_keys_loaded = await _se.init(session_maker, settings.app_master_key)       # ключи шифрования хранилища: загрузить (или создать первый)
        except Exception as exc:  # noqa: BLE001 — база может быть ещё не обновлена: приложение запускается, шифрование недоступно до миграции
            log.warning("Ключи шифрования хранилища не загружены (%s)", type(exc).__name__)
        from .services import totp as _totp  # noqa: PLC0415

        _totp.set_pepper(settings.app_master_key)
        from .services import captcha as _captcha  # noqa: PLC0415

        _captcha.set_captcha_key(settings.app_master_key)
        if start_workers:
            tasks.append(asyncio.create_task(run_consumer(redis, bg_sm, block_ms=settings.segment_consumer_block_ms), name="segment-consumer"))      # группа потребителей Redis: безопасно на каждом экземпляре
            # Одиночные фоновые задачи выполняет только «ведущий» экземпляр (аренда в Redis): при нескольких экземплярах backend нет дублей писем, заданий и синхронизаций.
            leader = Leader(redis, settings.leader_lease_s)
            app.state.leader = leader

            def _task(name, make):
                return lambda: asyncio.create_task(make(), name=name)

            leader.register("legacy-ldap-import", _task("legacy-ldap-import", lambda: legacy.auto_import(bg_sm, redis, directory)))
            # сверка присутствия последней: при молчащем LiveKit каждая встреча ждёт тайм-аут. Outlook, хранилища и Egress — в своих циклах
            leader.register("meeting-reaper", _task("meeting-reaper", lambda: run_steps(bg_sm, protocols.finalize_pending, app.state.sip_routing.sweep, meetings_svc.sync_asr, meetings_svc.reap_once)))
            leader.register("outlook-sync", _task("outlook-sync", lambda: run_steps(bg_sm, app.state.outlook_sync.tick)))
            leader.register("manifests", _task("manifests", lambda: run_steps(bg_sm, app.state.manifests.tick)))

            async def _media_reconcile(db):
                await app.state.live.reconcile(db)                   # первым: повтор запуска эфира перевешивает запись на новое задание
                await app.state.video.reconcile(db)
            leader.register("media-reconcile", _task("media-reconcile", lambda: run_steps(bg_sm, _media_reconcile)))
            leader.register("auto-update", _task("auto-update", lambda: run_autoupdate(app.state.autoupdate)))
            leader.register("auto-backup", _task("auto-backup", lambda: run_auto_backup(app.state.auto_backup)))
            leader.register("retention", _task("retention", lambda: run_retention(bg_sm, protocols)))
            leader.register("export-retry", _task("export-retry", lambda: run_exports(bg_sm, protocols)))
            leader.register("recording-deletions", _task("recording-deletions", lambda: run_deletions(bg_sm, protocols)))

            async def _job_orphans():
                while True:                                   # процесс-владелец упал: его ключ истёк — документ закрывается как прерванный (раньше — только при перезапуске)
                    await asyncio.sleep(60)
                    try:
                        await protocols.recover_orphans()
                    except Exception:  # noqa: BLE001
                        log.warning("Не удалось закрыть прерванные формирования документов", exc_info=True)
            leader.register("job-orphans", _task("job-orphans", _job_orphans))

            async def _room_memory():
                while True:                                   # догнать карты, готовые после прошлого прохода (перезапуск, недоступная модель); без новых карт — ничего не делает
                    await asyncio.sleep(900)
                    try:
                        await protocols.memory.sweep()
                    except Exception:  # noqa: BLE001
                        log.warning("Память комнат: проход не удался", exc_info=True)
            leader.register("room-memory", _task("room-memory", _room_memory))
            leader.register("asr-model-sync", _task("asr-model-sync", lambda: run_asr_sync(bg_sm, settings_svc, redis)))
            leader.register("journal-retention", _task("journal-retention", lambda: run_journal_retention(journal)))
            leader.register("mail-queue", _task("mail-queue", lambda: run_mail_queue(bg_sm, delivery)))
            leader.register("webhooks", lambda: webhooks.start(), lambda: webhooks.stop())
            leader.register("jobs", lambda: app.state.jobs.start(), lambda: app.state.jobs.stop())
            leader.register("storage-sync", _task("storage-sync", lambda: run_storage_sync(bg_sm, settings_svc, reconciler, redis)))
            leader.register("storage-stats", _task("storage-stats", lambda: app.state.storage_stats.run()))
            leader.register("cdn-health", _task("cdn-health", lambda: app.state.cdn.run(bg_sm)))
            leader.register("live-diag", _task("live-diag", app.state.live_diag.run))
            leader.register("storage-transfer", _task("storage-transfer", lambda: app.state.transfers.run()))
            leader.register("storage-migration", _task("storage-migration", lambda: app.state.migrations.run()))
            tasks.append(asyncio.create_task(leader.run(), name="background-leader"))
        log.info("Приложение запущено", extra={"version": settings.app_version, "commit": settings.app_git_commit})
        code, level, text = start_reason()
        journal.emit("system", code, level=level, message=f"{text} Версия {settings.app_version}, commit {settings.app_git_commit}.")
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
            await app.state.event_hub.stop()
            await app.state.secevents.stop()
            await protocols.shutdown()
            await app.state.jobs.stop()
            await app.state.webhooks.stop()
            await app.state.api_log.stop()
            await journal.stop()
            with contextlib.suppress(Exception):
                await redis.aclose()
            await engine.dispose()
            if bg_engine is not engine:
                await bg_engine.dispose()
            if health_engine is not None:
                await health_engine.dispose()

    app = FastAPI(
        title="Peregovorka API", version=settings.app_version, lifespan=lifespan,
        docs_url="/api/v1/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json" if settings.docs_enabled else None,
    )

    from .security.gate_mw import SecurityGate  # noqa: PLC0415

    app.add_middleware(SecurityGate)                  # подсети → блокировки анонимных запросов → WAF (внутри RequestContext: отказы получают X-Request-ID и заголовки безопасности)
    app.add_middleware(RequestContext, settings=settings)

    from fastapi.responses import JSONResponse as _JSON
    from sqlalchemy import exc as sa_exc

    @app.exception_handler(sa_exc.TimeoutError)
    async def pool_exhausted(request: Request, exc: Exception):
        stats = getattr(request.app.state, "db_stats", None)
        if stats is not None:
            stats.pool_timeouts += 1
        log.error("Нет свободных соединений с базой: запрос отклонён 503", extra={"path": request.url.path, "method": request.method})
        return _JSON({"detail": "Сервер перегружен: нет свободных соединений с базой данных. Повторите через несколько секунд."}, status_code=503, headers={"Retry-After": "5"})

    from redis.exceptions import ConnectionError as _RedisConnError, TimeoutError as _RedisTimeout

    @app.exception_handler(_RedisConnError)
    @app.exception_handler(_RedisTimeout)
    async def redis_unavailable(request: Request, exc: Exception):
        stats = getattr(request.app.state, "db_stats", None)
        if stats is not None:
            stats.redis_unavailable += 1
        log.error("Redis недоступен: запрос отклонён 503", extra={"path": request.url.path, "error": type(exc).__name__})
        return _JSON({"detail": "Сервис временно недоступен (хранилище сеансов). Повторите через несколько секунд."}, status_code=503, headers={"Retry-After": "5"})

    @app.exception_handler(sa_exc.DBAPIError)
    async def db_unavailable(request: Request, exc: sa_exc.DBAPIError):
        if not (exc.connection_invalidated or isinstance(exc, (sa_exc.OperationalError, sa_exc.InterfaceError))):
            raise exc
        stats = getattr(request.app.state, "db_stats", None)
        if stats is not None:
            stats.db_unavailable += 1
        log.error("База данных недоступна или соединение потеряно: запрос отклонён 503", extra={"path": request.url.path, "error": type(exc.orig).__name__ if exc.orig else type(exc).__name__})
        return _JSON({"detail": "База данных временно недоступна. Повторите через несколько секунд."}, status_code=503, headers={"Retry-After": "5"})

    prefix = "/api/v1"
    for r in (recorder_api.router, live_diag_api.router, live_diag_api.public_router, admin_cdn.router, admin_privacy.router, admin_components.router, admin_video.router, admin_live.router, live_api.router, live_api.public_router, desktop_api.router, signing_api.router, chats_api.router, room_calls_api.router, dictation_api.router, site_api.router, admin_outlook.router, admin_crypto.router, outlook_api.router, peer_rooms_api.router, config_backup_api.router, media_api.router, storage_admin_api.router, auth.router, admin_bitrix.router, admin_public_api.router, admin_webhooks.router, profile.router, rooms.router, meetings.router, collab.router, guest.router, templates.router, client.router, moderation.router, room_manage.router, admin.router, admin_access.router, admin_mail.router, admin_storage_sync.router, admin_auto_backup.router, auth_totp.router, auth_multifactor.router, admin_multifactor.router, captcha_api.router, delivery_api.router, delivery_api.templates_router, meeting_settings.router, meeting_access.router, room_icons_api.router, room_groups_api.router, room_journal.router, maps_api.router, room_memory_api.router, admin_system.router, admin_security.router, admin_ip_access.router, admin_sec_events.router, admin_captcha_test.router, admin_network.router, admin_restore.router, calendar_api.router, admin_performance.router, admin_llm.router, admin_sip.router, telephony.router, admin_journal.router, admin_updates.router, admin_asr.router, health.router, ws.router):
        app.include_router(r, prefix=prefix)
    app.include_router(internal.router)
    app.include_router(api_docs.router)     # /api/docs: общедоступная документация (выполнение запросов остаётся под аутентификацией)
    app.include_router(public_router)     # публичный API: /api/public/v1 (свой формат ошибок, ключи вместо cookie-сессии)
    return app


def app_factory() -> FastAPI:  # uvicorn --factory app.main:app_factory
    return create_app()
