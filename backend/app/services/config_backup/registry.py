"""Реестр конфигурации: ЧТО входит в резервную копию настроек и КАК переносится. Единственное место, где это решается.

Любой параметр, которым пользуется приложение, обязан быть здесь описан — иначе тест покрытия (`tests/test_config_registry.py`) падает. Это защита от «тихой потери»: добавили настройку или
столбец, забыли про перенос — тест не пройдёт, пока политика не выбрана осознанно.

Четыре слоя:
  * ТАБЛИЦЫ БД (`TABLES`): каждая таблица — «переносится» (с политикой для каждого столбца) или «не переносится» (с причиной: данные встреч, журналы, сессии, пользователи …);
  * ГРУППЫ НАСТРОЕК (`GROUPS_POLICY`): настройки из «Администрирования» (таблица `app_settings`), секреты определяются самими группами (`SECRETS`);
  * ФАЙЛЫ (`FILES`): изображения оформления;
  * ОКРУЖЕНИЕ (`ENV`): параметры `.env` — принадлежат конкретной установке и не переносятся (с причиной по каждому).

Политики столбцов: data — переносится как есть; secret — зашифрованное значение (расшифровывается ключом исходного сервера, в архиве хранится внутри шифрованного контейнера,
при импорте шифруется ключом нового сервера); hash — хэш пароля/ключа, переносится как хэш (исходного секрета в системе нет, но по хэшу он продолжает проверяться);
reset — состояние времени выполнения (счётчики, идентификаторы объектов старого LiveKit): не переносится, получает значение по умолчанию; user_ref — ссылка на пользователя
этого сервера: не переносится (на новом сервере пользователи другие), остаётся только текстовое имя.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

SCHEMA_VERSION = 1                 # версия формата содержимого архива; меняется вместе с правилами преобразования старых архивов (`TRANSFORMS`)
FORMAT_VERSION = 1                 # версия контейнера (шифрование, структура заголовка)

DATA, SECRET, HASH, RESET, USER_REF = "data", "secret", "hash", "reset", "user_ref"
POLICIES = (DATA, SECRET, HASH, RESET, USER_REF)

# виды параметров, привязанных к конкретному серверу: по ним в предпросмотре показываются предупреждения
BOUND_HOST, BOUND_URL, BOUND_PATH, BOUND_SMB, BOUND_PORT, BOUND_CERT, BOUND_LIVEKIT, BOUND_ADDRESS = "host", "url", "path", "smb", "port", "cert", "livekit", "address"
# Что сделать администратору (показывается, если у предупреждения нет более точного пояснения). Адреса, порты, пути и сертификаты НЕ подменяются автоматически:
# на новом сервере они могут быть другими, и подставлять их по догадке небезопасно.
BOUND_ACTION = {
    "host": "укажите адрес сервера, доступный с нового сервера, и нажмите «Проверить» в соответствующем разделе",
    "url": "проверьте адрес: на новом сервере он может отличаться",
    "path": "проверьте, что каталог существует на новом сервере и доступен приложению на запись",
    "smb": "проверьте сервер, ресурс и учётные данные SMB и нажмите «Проверить» у хранилища",
    "port": "проверьте порт: на новом сервере он может быть другим или закрыт файрволом",
    "cert": "убедитесь, что имя нового сервера соответствует сертификату",
    "livekit": "идентификатор принадлежит LiveKit старого сервера и не переносится — создаётся заново на новом при включении",
    "address": "проверьте адрес или сеть: допустимые источники на новом сервере могут отличаться",
}
BOUND_TITLE = {
    BOUND_HOST: "имя или адрес сервера", BOUND_URL: "адрес (URL)", BOUND_PATH: "путь в файловой системе", BOUND_SMB: "сетевая папка SMB", BOUND_PORT: "порт",
    BOUND_CERT: "сертификат (проверьте соответствие имени нового сервера)", BOUND_LIVEKIT: "объект LiveKit старого сервера", BOUND_ADDRESS: "адрес/сеть",
}


@dataclass(frozen=True)
class TablePolicy:
    export: bool
    reason: str = ""                                         # для не переносимых — почему; для переносимых — пояснение
    title: str = ""                                          # как называется в предпросмотре
    columns: dict[str, str] = field(default_factory=dict)    # столбец → политика (для переносимых таблиц покрыть нужно ВСЕ столбцы)
    bound: dict[str, str] = field(default_factory=dict)      # столбец → вид привязки к серверу (BOUND_*)
    aad: Callable[[dict], bytes] | None = None               # как формируется AAD шифрования секрета (по строке)
    where: str = ""                                          # человекочитаемое условие отбора строк (для документации); отбор — в exporter.FILTERS
    order: int = 100                                         # порядок вставки (родители раньше детей)
    hashes: tuple[str, ...] = ()                             # (столбец) — показывать в предпросмотре как «хранится только хэш»


def _aad(prefix: str) -> Callable[[dict], bytes]:
    return lambda row: f"{prefix}{row['id']}".encode()


def _cols(policy_by_col: dict[str, list[str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for pol, names in policy_by_col.items():
        for n in names:
            out[n] = pol
    return out


_TS = ["created_at", "updated_at"]

TABLES: dict[str, TablePolicy] = {
    # ------------------------------------------------------------------------------ переносятся
    "ca_certificates": TablePolicy(True, "доверенные корпоративные сертификаты (публичные части)", "Сертификаты УЦ", order=10,
        columns=_cols({DATA: ["id", "label", "subject", "issuer", "serial", "sha256", "not_before", "not_after", "is_ca", "self_signed", "pem", "added_by", "created_at"]})),
    "api_profiles": TablePolicy(True, "профили внешних API (языковые модели, обезличивание и др.), секреты и секретные заголовки", "Профили внешних API", order=10, aad=_aad("api_profile."),
        columns=_cols({DATA: ["id", "kind", "name", "config", "is_default", *_TS], SECRET: ["secret_enc"]}), bound={"config": BOUND_URL}),
    "live_destinations": TablePolicy(True, "внешние площадки трансляций комнат (RTMP/RTMPS): адрес сервера и ключ потока (ключ — зашифрованно)", "Площадки трансляций", order=22, aad=_aad("live_destination."),
        columns=_cols({DATA: ["id", "room_id", "platform", "name", "server_url", "channel", "watch_url", "enabled", "position", *_TS], SECRET: ["key_enc"], RESET: ["status", "last_ok_at", "last_error"]}),
        bound={"server_url": BOUND_URL}),
    "ldap_profiles": TablePolicy(True, "подключения к каталогу (LDAP/AD), пароль учётной записи для чтения", "Подключения к каталогу", order=10, aad=_aad("ldap_profile."),
        columns=_cols({DATA: ["id", "name", "enabled", "position", "host", "port", "protocol", "base_dn", "upn_suffix", "netbios_domain", "timeout_s", "bind_dn", "login_attribute",
                              "display_name_attribute", "email_attribute", "use_for_users", "use_for_admins", *_TS], SECRET: ["secret_enc"]}), bound={"host": BOUND_HOST, "port": BOUND_PORT}),
    "mail_profiles": TablePolicy(True, "подключения к почтовому серверу (SMTP), пароль", "Почта (SMTP)", order=10, aad=_aad("mail_profile."),
        columns=_cols({DATA: ["id", "name", "host", "port", "security", "auth_type", "username", "from_address", "from_name", "timeout_s", "verify_cert", "is_active", *_TS], SECRET: ["secret_enc"]}),
        bound={"host": BOUND_HOST, "port": BOUND_PORT}),
    "mail_templates": TablePolicy(True, "шаблоны писем", "Шаблоны писем", order=10,
        columns=_cols({DATA: ["id", "name", "subject", "body", "signature", "materials", "is_default", *_TS]})),
    "sip_profiles": TablePolicy(True, "SIP-подключения, пароль; идентификаторы транков LiveKit старого сервера не переносятся — после импорта подключение нужно синхронизировать", "SIP-телефония", order=10, aad=_aad("sip_profile."),
        columns=_cols({DATA: ["id", "name", "enabled", "is_default", "direction", "host", "port", "transport", "username", "realm", "caller_id", "allowed_numbers", "inbound_numbers",
                              "allowed_addresses", "codecs", "media_encryption", "ring_timeout_s", "created_at", "updated_at"], SECRET: ["secret_enc"],
                       RESET: ["lk_outbound_trunk_id", "lk_inbound_trunk_id", "last_check", "last_check_at"]}),
        bound={"host": BOUND_HOST, "port": BOUND_PORT, "allowed_addresses": BOUND_ADDRESS, "lk_outbound_trunk_id": BOUND_LIVEKIT, "lk_inbound_trunk_id": BOUND_LIVEKIT}),
    "storage_profiles": TablePolicy(True, "файловые хранилища (SMB / папка), пароль", "Файловые хранилища", order=10, aad=_aad("storage_profile."),
        columns=_cols({DATA: ["id", "name", "kind", "config", *_TS], SECRET: ["secret_enc"]}), bound={"config": BOUND_SMB}),
    "protocol_templates": TablePolicy(True, "общие шаблоны и инструкции протоколов (личные шаблоны пользователей не переносятся)", "Шаблоны протоколов", order=10, where="scope != 'user'",
        columns=_cols({DATA: ["id", "name", "kind", "instruction", "scope", *_TS], USER_REF: ["owner_user_id"]})),
    "legal_documents": TablePolicy(True, "документы организации (черновик и опубликованная редакция)", "Документы организации", order=10,
        columns=_cols({DATA: ["kind", "title", "draft_md", "content_md", "published_title", "version", "published", "require_consent", "published_at", "updated_at", "updated_by"]})),
    "legal_revisions": TablePolicy(True, "история редакций документов (подтверждения пользователей не переносятся)", "Редакции документов", order=11,
        columns=_cols({DATA: ["id", "kind", "version", "title", "content_md", "published_at", "published_by", "unpublished_at"]})),
    "rooms": TablePolicy(True, "постоянные переговорки: настройки, роли, запись и транскрибация, инструкции; временные не переносятся; пароль — как хэш", "Переговорки", order=20,
        where="lifetime = 'permanent'", hashes=("password_hash", "live_password_hash"),
        columns=_cols({DATA: ["id", "slug", "name", "description", "is_enabled", "max_participants", "transcription_enabled", "record_audio", "camera_allowed", "screen_share_allowed",
                              "text_retention_days", "audio_retention_days", "protocol_instructions", "history_access", "anonymize_mode", "llm_profile_id", "anonymize_profile",
                              "mute_on_join", "guest_access_enabled", "guest_token", "room_type", "peer_access", "encrypt_storage", "e2ee_mode", "scheduled_start", "scheduled_end", "join_opens_at", "outlook_key", "recurring", "cancelled_at", "auto_record", "recording_mode", "video_mode", "video_quality", "camera_quality", "board_allowed", "board_access", "mail_delivery",
                              "llm_mode", "llm_summary_mode", "llm_summary_profile_id", "sip_mode", "sip_profile_id", "sip_extension",
                              "sip_allow_inbound", "sip_allow_outbound", "sip_contacts", "welcome_message", "auto_map_mode", "memory_mode", "memory_keep", "slug_history", "lifetime", "lifecycle",
                              "created_by_name", "created_at", "updated_at", "icon_kind", "icon_key", "icon_hue", "mask_profanity", "idle_end_minutes", "live_enabled", "live_start", "live_quality", "live_record", "live_own_hls", "live_cdn", "live_replay", "live_title", "live_starts_at", "live_password_enabled", "live_download", "live_link_days",
                              "video_retention_days", "text_retention_custom", "audio_retention_custom", "video_retention_custom", "group_id"],      # значок из библиотеки переносится; загруженное изображение — файл в каталоге данных, в копию настроек не входит
                       HASH: ["password_hash", "live_password_hash"], RESET: ["live_token", "live_view_access", "live_stream_access", "icon_rev", "sip_dispatch_rule_id", "closed_at", "auto_close_at", "outlook_organizer", "outlook_ews_id", "outlook_rest_id", "outlook_series_id", "outlook_recurrence", "outlook_exceptions", "outlook_tz", "outlook_synced_at", "outlook_sync_state", "outlook_sync_error"], USER_REF: ["created_by_user_id"]}), bound={"sip_dispatch_rule_id": BOUND_LIVEKIT}),
    "room_groups": TablePolicy(True, "группы комнат на главной: название, описание, порядок, значок из библиотеки и цвет (загруженное изображение — файл, в копию не входит)", "Группы комнат", order=19,
        columns=_cols({DATA: ["id", "name", "description", "sort_order", "icon_kind", "icon_key", "icon_hue", "created_at", "updated_at"], RESET: ["icon_rev"]})),
    "room_group_members": TablePolicy(True, "владельцы и операторы групп комнат (группы и пользователи каталога)", "Люди групп комнат", order=21,
        columns=_cols({DATA: ["id", "group_id", "role", "subject_type", "subject_ref", "display_name"]})),
    "room_acl": TablePolicy(True, "кому доступна переговорка (группы и пользователи каталога)", "Доступ к переговоркам", order=21,
        columns=_cols({DATA: ["id", "room_id", "subject_type", "subject_ref", "display_name"]})),
    "room_moderators": TablePolicy(True, "руководители переговорок", "Руководители переговорок", order=21,
        columns=_cols({DATA: ["id", "room_id", "subject_type", "subject_ref", "display_name"]})),
    "room_deny": TablePolicy(True, "кому вход в переговорку закрыт (группы и пользователи каталога)", "Запреты входа в переговорки", order=21,
        columns=_cols({DATA: ["id", "room_id", "subject_type", "subject_ref", "display_name"]})),
    "room_group_access": TablePolicy(True, "кто может входить в комнаты группы и кому вход закрыт (группы и пользователи каталога)", "Доступ к группам комнат", order=21,
        columns=_cols({DATA: ["id", "group_id", "effect", "subject_type", "subject_ref", "display_name"]})),
    "api_clients": TablePolicy(True, "интеграции публичного API: права, комнаты, разрешённые адреса", "Интеграции API", order=30,
        columns=_cols({DATA: ["id", "name", "description", "enabled", "scopes", "rooms", "ip_allowlist", "created_by", "created_at", "updated_at"]}), bound={"ip_allowlist": BOUND_ADDRESS}),
    "api_keys": TablePolicy(True, "ключи интеграций: в системе хранится только хэш, поэтому переносится хэш (ключ продолжает работать); сам ключ восстановить нельзя", "Ключи API", order=31,
        hashes=("secret_hash",),
        columns=_cols({DATA: ["id", "client_id", "key_id", "last4", "label", "expires_at", "revoked_at", "created_at"], HASH: ["secret_hash"], RESET: ["last_used_at", "last_used_ip"]})),
    "webhook_endpoints": TablePolicy(True, "получатели событий (webhooks), секрет подписи", "События (webhooks)", order=30, aad=_aad("webhook:"),
        columns=_cols({DATA: ["id", "name", "url", "enabled", "events", "rooms", "created_by", "created_at", "updated_at"], SECRET: ["secret_enc", "previous_secret_enc"],
                       RESET: ["status", "previous_until", "consecutive_failures", "last_success_at", "last_failure_at", "last_error", "disabled_reason"]}), bound={"url": BOUND_URL}),
    # ------------------------------------------------------------------------------ настройки: отдельный раздел
    "app_settings": TablePolicy(False, "переносится отдельным разделом «настройки» (по группам, см. GROUPS_POLICY)"),
    # ------------------------------------------------------------------------------ не переносятся
    "cdn_nodes": TablePolicy(False, "узлы CDN привязаны к серверу: ключ управления, отпечаток SSH и ключ доступа к источнику зашифрованы его главным ключом — на новом сервере узлы подключаются заново"),
    "users": TablePolicy(False, "пользователи принадлежат конкретному серверу и каталогу; локальный администратор нового сервера сохраняется и после импорта"),
    "allowed_networks": TablePolicy(False, "доверенные подсети привязаны к сети конкретной установки: на новом сервере ограничение по адресам выключено, а список сетей задаётся заново (иначе импорт мог бы закрыть доступ администратору)"),
    "security_events": TablePolicy(False, "журнал событий безопасности — данные конкретного сервера (адреса и учётные записи); не переносится"),
    "room_invitees": TablePolicy(False, "приглашённые на конференции из календаря — данные встреч; временные комнаты не переносятся"),
    "chats": TablePolicy(False, "переписка сотрудников — данные пользователей конкретного сервера"), "chat_members": TablePolicy(False, "участники переписок"),
    "chat_messages": TablePolicy(False, "переписка сотрудников"), "chat_files": TablePolicy(False, "вложения переписки"), "chat_folders": TablePolicy(False, "личные папки чатов"), "chat_reactions": TablePolicy(False, "реакции на сообщения"), "meeting_chat_reactions": TablePolicy(False, "реакции в чатах встреч"),
    "signing_agents": TablePolicy(False, "подписывающие узлы подключаются к новому серверу заново (токен агента выдаётся этим сервером)"),
    "signing_certs": TablePolicy(False, "сведения о сертификатах узлов — появятся снова после подключения узла; ключи на сервере не хранятся"),
    "calendar_links": TablePolicy(False, "согласие сотрудника на показ его календаря — личные данные, не конфигурация: после переноса сотрудник подтверждает доступ заново"),
    "calendar_create_requests": TablePolicy(False, "операции создания событий в ящиках пользователей — данные встреч, а не конфигурация"),
    "restore_jobs": TablePolicy(False, "журнал сканирований и восстановлений материалов — результат работы с конкретным хранилищем, не конфигурация"),
    "signing_jobs": TablePolicy(False, "история заданий подписи и готовые пакеты — артефакты, а не конфигурация"),
    "guest_participants": TablePolicy(False, "данные встреч"), "meetings": TablePolicy(False, "данные встреч"), "meeting_participants": TablePolicy(False, "данные встреч"),
    "meeting_grants": TablePolicy(False, "данные встреч"), "meeting_chat_messages": TablePolicy(False, "переписка встреч"), "meeting_chat_attachments": TablePolicy(False, "вложения чата"),
    "meeting_whiteboards": TablePolicy(False, "схемы встреч"), "transcript_segments": TablePolicy(False, "стенограммы"), "protocols": TablePolicy(False, "протоколы и резюме встреч"),
    "conversation_maps": TablePolicy(False, "карты разговора"),
    "room_memories": TablePolicy(False, "память комнат: состояние анализа и ручные привязки тем — данные встреч"), "room_threads": TablePolicy(False, "сквозные темы комнат: данные встреч"),
    "room_thread_events": TablePolicy(False, "события сквозных тем: данные встреч"), "recordings": TablePolicy(False, "записи встреч"), "broadcasts": TablePolicy(False, "прямые эфиры: данные встреч (состояние, время, ошибки), не переносятся"), "live_diag_events": TablePolicy(False, "журнал диагностики эфиров: данные конкретных эфиров"), "live_diag_samples": TablePolicy(False, "показатели эфиров: данные конкретных эфиров"), "live_viewers": TablePolicy(False, "зрители эфиров (имя, почта): данные встреч, не переносятся"), "live_questions": TablePolicy(False, "вопросы зрителей эфиров: данные встреч, не переносятся"), "recording_waveforms": TablePolicy(False, "волновые формы записей: производные данные, строятся заново по запросу"),
    "storage_transfers": TablePolicy(False, "задания переноса записей между хранилищами: состояние выполнения"), "storage_transfer_items": TablePolicy(False, "задания переноса записей между хранилищами: состояние выполнения"),
    "storage_migrations": TablePolicy(False, "задания переноса данных между хранилищами: состояние выполнения"), "storage_migration_items": TablePolicy(False, "файлы заданий переноса"),
    "storage_sync_runs": TablePolicy(False, "отчёты сверки хранилища"), "storage_material_archive": TablePolicy(False, "архив ссылок на материалы встреч: относится к данным встреч и переносится вместе с базой"), "config_backup_runs": TablePolicy(False, "история заданий копирования настроек"), "storage_keys": TablePolicy(False, "ключи шифрования хранилища привязаны к APP_MASTER_KEY и данным в базе: переносятся только вместе с базой, в копию настроек не входят"), "user_backup_codes": TablePolicy(False, "резервные коды входа пользователей: личные данные безопасности, не переносятся"),
    "audit_log": TablePolicy(False, "журнал аудита"), "sip_calls": TablePolicy(False, "журнал телефонных вызовов"), "event_log": TablePolicy(False, "журнал событий"),
    "mail_messages": TablePolicy(False, "очередь и история отправленных писем"), "legal_consents": TablePolicy(False, "подтверждения документов пользователями"),
    "api_idempotency": TablePolicy(False, "служебные данные публичного API"), "api_jobs": TablePolicy(False, "задачи публичного API"), "api_request_log": TablePolicy(False, "журнал запросов публичного API"),
    "webhook_deliveries": TablePolicy(False, "история доставки событий"),
}

# столбцы app_settings: переносятся не по таблице, а по группам
APP_SETTINGS_COLUMNS = ("key", "value", "is_secret", "updated_at", "updated_by")


@dataclass(frozen=True)
class GroupPolicy:
    export: bool = True
    reason: str = ""
    title: str = ""
    skip: dict[str, str] = field(default_factory=dict)       # поле → причина, почему не переносится (состояние выполнения, привязка к установке)
    bound: dict[str, str] = field(default_factory=dict)      # поле → вид привязки к серверу


GROUPS_POLICY: dict[str, GroupPolicy] = {
    "api": GroupPolicy(title="Публичный API и события", bound={"webhook_allow_hosts": BOUND_ADDRESS}),
    "bitrix24": GroupPolicy(title="Bitrix24", bound={"portal_url": BOUND_URL, "webhook_url": BOUND_URL}),
    "privacy": GroupPolicy(title="Конфиденциальность и сроки хранения", bound={"policy_url": BOUND_URL}),
    "site": GroupPolicy(title="Оформление и документы организации", bound={"org_url": BOUND_URL, "support_url": BOUND_URL, "portal_url": BOUND_URL}),
    "storage": GroupPolicy(title="Хранилище протоколов и материалов", bound={"local_path": BOUND_PATH, "smb_server": BOUND_SMB, "smb_share": BOUND_SMB, "smb_base_path": BOUND_SMB}),
    "audio_storage": GroupPolicy(title="Хранилище аудиозаписей", bound={"local_path": BOUND_PATH, "smb_server": BOUND_SMB, "smb_share": BOUND_SMB, "smb_base_path": BOUND_SMB}),
    "chat_files": GroupPolicy(title="Вложения чата"),
    "chats": GroupPolicy(title="Корпоративные чаты"),
    "anonymizer": GroupPolicy(title="Обезличивание"),
    "llm": GroupPolicy(title="Языковая модель", bound={"base_url": BOUND_URL}),
    "protocol": GroupPolicy(title="Протоколы и резюме (инструкции)"),
    "screen": GroupPolicy(title="Показ экрана"),
    "general": GroupPolicy(title="Общие настройки"),
    "asr": GroupPolicy(title="Распознавание речи (модели)"),
    "journal": GroupPolicy(title="Журнал событий", bound={"local_path": BOUND_PATH, "smb_server": BOUND_SMB, "smb_share": BOUND_SMB, "smb_base_path": BOUND_SMB}),
    "access": GroupPolicy(title="Доступ к системе (группы каталога)"),
    "setup": GroupPolicy(title="Мастер первой настройки"),
    "mail_policy": GroupPolicy(title="Политика отправки писем"),
    "storage_sync": GroupPolicy(title="Сверка хранилища"),
    "captcha": GroupPolicy(title="CAPTCHA"),
    "login_protection": GroupPolicy(title="Защита входа от перебора", bound={"nat_addresses": BOUND_ADDRESS}),
    "ip_access": GroupPolicy(export=False, reason="ограничение по подсетям привязано к сети конкретной установки; список сетей хранится отдельно и не переносится", title="Доверенные подсети"),
    "waf": GroupPolicy(title="Встроенный WAF (режим и правила)"),
    "security_log": GroupPolicy(title="Хранение событий безопасности"),
    "net_trust": GroupPolicy(export=False, reason="определение адреса клиента зависит от сети конкретной установки (прокси, WAF)", title="Определение адреса клиента"),
    "outlook": GroupPolicy(title="Надстройка Outlook", bound={"public_url": BOUND_URL}),
    "sip_policy": GroupPolicy(title="Политика телефонии"),
    "video": GroupPolicy(title="Видеозапись встреч"),
    "live": GroupPolicy(title="Трансляции"),
    "profile_policy": GroupPolicy(title="Правка профиля пользователями"),
    "auth_security": GroupPolicy(title="Двухфакторная аутентификация (политика)"),
    "multifactor": GroupPolicy(title="Второй фактор MULTIFACTOR", bound={"api_url": BOUND_URL}),
    "desktop_channel": GroupPolicy(title="Канал обновлений приложения Windows (адрес и открытый ключ издателя)"),
    "auto_backup": GroupPolicy(title="Автоматическая копия настроек", skip={"archive_key": "ключ шифрования копий не кладётся в саму копию: на новом сервере создаётся новый"}),
    "autoupdate": GroupPolicy(title="Автообновление", reason="расписание обновлений относится к серверу, но безопасно переносится как настройка"),
}

# файлы данных, которые входят в копию (имя в архиве → пояснение)
FILES: dict[str, str] = {
    "branding/logo": "логотип", "branding/logo_compact": "компактный логотип", "branding/favicon": "значок вкладки",
}

# параметры окружения (.env) — относятся к конкретной установке, не переносятся
ENV_REASON_DEFAULT = "параметр установки (.env): задаётся при развёртывании сервера и не переносится"
ENV: dict[str, str] = {
    "app_version": "версия определяется собранным образом", "app_git_commit": "версия определяется собранным образом", "app_built_at": "версия определяется собранным образом",
    "app_public_url": "внешний адрес этой установки", "log_level": ENV_REASON_DEFAULT, "log_format": ENV_REASON_DEFAULT, "docs_enabled": ENV_REASON_DEFAULT, "db_pool_size": ENV_REASON_DEFAULT, "db_max_overflow": ENV_REASON_DEFAULT, "db_bg_pool_size": ENV_REASON_DEFAULT, "db_bg_max_overflow": ENV_REASON_DEFAULT, "db_pool_timeout_s": ENV_REASON_DEFAULT, "db_pool_recycle_s": ENV_REASON_DEFAULT, "db_idle_in_tx_timeout_s": ENV_REASON_DEFAULT, "db_statement_timeout_s": ENV_REASON_DEFAULT, "db_hold_warn_s": ENV_REASON_DEFAULT, "leader_lease_s": ENV_REASON_DEFAULT, "redis_max_connections": ENV_REASON_DEFAULT, "postgres_max_connections": "ресурсы этой установки (предел PostgreSQL из .env)", "uvicorn_workers": "ресурсы этой установки (число процессов backend из .env)", "tls_local_configured": "топология сети этой установки (есть ли собственный TLS-сертификат)", "outlook_check_ca_file": "файл корня организации для проверок с сервера; относится к этой установке",
    "data_dir": "каталог данных этой установки", "meeting_mix_enabled": ENV_REASON_DEFAULT, "trusted_proxy_hops": "топология сети этой установки", "trusted_proxy_cidrs": "топология сети этой установки", "ip_access_disable": "аварийный выключатель ограничения по подсетям этой установки", "allowed_origins": "адреса внешнего доступа этой установки", "strict_origins": "режим проверки адресов внешнего доступа этой установки",
    "database_url": "подключение к базе этой установки", "postgres_host": "подключение к базе этой установки", "postgres_port": "подключение к базе этой установки", "postgres_db": "подключение к базе этой установки",
    "postgres_user": "подключение к базе этой установки", "postgres_password": "секрет этой установки (не копируется)",
    "redis_url": "подключение к Redis этой установки", "redis_host": "подключение к Redis этой установки", "redis_port": "подключение к Redis этой установки", "redis_password": "секрет этой установки (не копируется)",
    "livekit_internal_url": "адрес LiveKit этой установки", "livekit_public_url": "адрес LiveKit этой установки", "livekit_api_key": "ключ LiveKit этой установки (не копируется)",
    "livekit_api_secret": "секрет LiveKit этой установки (не копируется)", "livekit_token_ttl_seconds": ENV_REASON_DEFAULT, "livekit_server_version": "определяется установленным LiveKit",
    "asr_internal_url": "адрес службы распознавания этой установки", "web_internal_url": "адрес службы web этой установки", "recorder_base_url": "адрес приложения для службы записи в сети этой установки",
    "sip_enabled": ENV_REASON_DEFAULT, "video_enabled": ENV_REASON_DEFAULT, "sip_signaling_port": "сеть этой установки", "sip_rtp_start": "сеть этой установки", "sip_rtp_end": "сеть этой установки", "sip_media_ip": "сеть этой установки",
    "sip_allowed_cidrs": "сеть этой установки", "sip_health_url": "адрес службы этой установки", "livekit_node_ip": "сеть этой установки", "livekit_rtc_tcp_port": "сеть этой установки", "livekit_rtc_udp_port": "сеть этой установки",
    "ldap_uris": "прежние параметры каталога из .env: при первом запуске автоматически становятся подключением в базе, которое переносится", "ldap_base_dn": "см. ldap_uris",
    "ldap_bind_dn": "см. ldap_uris", "ldap_bind_password": "см. ldap_uris (секрет не копируется из .env)", "ldap_ca_file": "файл сертификатов этой установки; сертификаты из базы переносятся",
    "ldap_login_attribute": "см. ldap_uris", "ldap_display_name_attribute": "см. ldap_uris", "ldap_admin_group_dn": "см. ldap_uris; группы администраторов переносятся в «Доступ к системе»",
    "ldap_access_group_dn": "см. ldap_uris", "ldap_timeout_seconds": "см. ldap_uris",
    "cookie_secure": ENV_REASON_DEFAULT, "cookie_name": ENV_REASON_DEFAULT, "session_idle_timeout_seconds": ENV_REASON_DEFAULT, "session_absolute_timeout_seconds": ENV_REASON_DEFAULT,
    "app_master_key": "ключ шифрования этой установки: НЕ переносится — секреты в архиве перешифровываются ключом нового сервера", "internal_api_token": "секрет этой установки (не копируется)",
    "meeting_end_grace_seconds": ENV_REASON_DEFAULT, "heavy_concurrency": ENV_REASON_DEFAULT, "heavy_max_defer_seconds": ENV_REASON_DEFAULT, "livekit_metrics_url": "адрес метрик LiveKit этой установки", "default_text_retention_days": ENV_REASON_DEFAULT, "default_audio_retention_days": ENV_REASON_DEFAULT, "segment_consumer_block_ms": ENV_REASON_DEFAULT,
    "lowlatency_rtmp_url": ENV_REASON_DEFAULT, "lowlatency_hls_url": ENV_REASON_DEFAULT, "live_relay_url": ENV_REASON_DEFAULT,
    "room_password_max_failures": ENV_REASON_DEFAULT, "room_password_failure_window_seconds": ENV_REASON_DEFAULT,
}
# переменные окружения вне Settings, которые читает приложение
ENV_OTHER: dict[str, str] = {"INTERNAL_API_TOKEN": "служебный секрет этой установки: служба ретрансляции сверяет с ним запросы backend; не переносится", "RELAY_SRC_PREFIX": "откуда служба ретрансляции может читать поток (локальный MediaMTX этой установки)", "LIVE_DIR": "том трансляций внутри backend (HLS и ссылки доступа; по умолчанию каталог данных/live): общий с Egress и nginx web", "LIVE_EGRESS_DIR": "тот же том внутри контейнера Egress (по умолчанию /live)", "VIDEO_EGRESS_OUT": "каталог записей внутри контейнера Egress (по умолчанию /out): общий том с backend", "FFMPEG_BIN": "путь к ffmpeg на этом сервере", "PDF_FONT_DIR": "каталог шрифтов на этом сервере", "KRB5_CONFIG": "служебный файл Kerberos, формируется из настроек сверки при необходимости", "OUTLOOK_CHECK_CA_FILE": "файл корня организации для проверок с сервера (относится к этой установке)", "PRIVACY_NLP_DIR": "каталог моделей распознавания имён в образе backend",
    # медиасоединения (services/medianet.py): адреса и порты этой установки из .env через compose — в резервную копию конфигурации не входят
    "LIVEKIT_RTC_TCP_PORT": "порт LiveKit ICE/TCP этой установки (из LIVEKIT_TCP_PORT)", "LIVEKIT_RTC_UDP_PORT": "порт LiveKit ICE/UDP этой установки (из LIVEKIT_UDP_PORT)",
    "LIVEKIT_PUBLIC_IP": "публичный адрес для звонков: auto, off или IPv4 (относится к этой установке)", "LIVEKIT_STUN_SERVERS": "серверы STUN этой установки",
    "LIVEKIT_MEDIA_MODE": "режим медиасоединений, вычисляет scripts/medianet.py", "LIVEKIT_RTC_NODE_IP": "объявляемый адрес LiveKit, вычисляет scripts/medianet.py",
    "LIVEKIT_RTC_USE_EXTERNAL_IP": "STUN в LiveKit, вычисляет scripts/medianet.py", "LIVEKIT_RTC_ADVERTISE_INTERNAL": "объявлять адрес локальной сети, вычисляет scripts/medianet.py",
    "LIVEKIT_RTC_LAN_IP": "адрес сервера в локальной сети для кандидатов ICE, вычисляет scripts/medianet.py"}


def exported_tables() -> list[str]:
    return sorted((n for n, p in TABLES.items() if p.export), key=lambda n: (TABLES[n].order, n))


# --------------------------------------------------------------------------------- преобразование старых архивов
# {версия, с которой переходим: функция(payload) → payload следующей версии}. Пока схема одна; при её изменении здесь описывается переход, а тест проверяет цепочку до текущей.
TRANSFORMS: dict[int, Callable[[dict], dict]] = {}


def upgrade_payload(payload: dict, from_version: int) -> dict:
    v = from_version
    while v < SCHEMA_VERSION:
        step = TRANSFORMS.get(v)
        if step is None:
            raise ValueError(f"Нет правила преобразования архива версии {v} в {v + 1}")
        payload = step(payload)
        v += 1
    return payload


# --------------------------------------------------------------------------------- постоянные тома (compose: ${DATA_ROOT}/<имя>)
# Что лежит на постоянных томах и как это учитывается в копии конфигурации. Тест сверяет список с deployment/compose.yml: новый том без политики — ошибка.
VOLUMES: dict[str, str] = {
    "postgres": "база данных: настройки и таблицы переносятся логически (по реестру), а не копированием файлов",
    "redis": "служебные данные и сессии (временные): не переносятся",
    "ca": "собранный набор сертификатов (производный файл): пересобирается из сертификатов базы при импорте и при запуске",
    "branding": "изображения оформления: переносятся (см. FILES)",
    "avatars": "фото профилей пользователей: не переносятся (пользователи принадлежат серверу)",
    "chat-files": "вложения чата встреч: данные встреч, не переносятся",
    "recordings": "записи встреч: данные встреч, не переносятся (для них — перенос между хранилищами)",
    "live": "сегменты HLS идущих эфиров и ссылки доступа (временные, удаляются уборщиком) и секрет подписи для nginx (производный от главного ключа): не переносятся",
    "exports": "локальная папка-хранилище материалов: данные, не переносятся; настройки хранилища переносятся",
    "updater": "состояние помощника обновления этого сервера: не переносится",
    "ext": "точки монтирования внешних томов этого сервера: подключения настраиваются на сервере и не переносятся, данные на томах остаются на месте",
    "models": "модели распознавания и языковые модели: файлы устанавливаются на сервере отдельно; выбор моделей (настройки) переносится",
}

# --------------------------------------------------------------------------------- файл окружения .env (все ключи .env.example)
# Ключи .env описывают конкретный сервер и не переносятся, но влияют на работу: поэтому они сгруппированы по причинам, а отличия исходного и нового сервера показываются в предпросмотре импорта.
ENV_FILE_PREFIX: dict[str, str] = {
    "MEDIAMTX_": "образ службы низкой задержки этой установки",
    "BACKEND_": "число процессов backend этой установки (масштабирование, docs/DB_AND_SCALING.md)",
    "COMPOSE_": "параметры развёртывания (compose)", "INSTALL_": "параметры установки", "APP_": "адреса и ключи этой установки", "DATA_": "каталог данных этой установки", "IMAGE_": "версия образов этой установки",
    "LOG_": "журналирование этой установки", "WEB_": "сетевые порты этой установки", "LIVEKIT_": "параметры LiveKit этой установки (ключи, адреса, порты)", "POSTGRES_": "подключение к базе этой установки",
    "REDIS_": "подключение к Redis этой установки", "DOCS_": "служебная документация API этой установки", "INTERNAL_": "служебный секрет этой установки", "LDAP_": "прежние параметры каталога: при первом запуске становятся подключением в базе, которое переносится",
    "IP_": "аварийный выключатель ограничения по подсетям этой установки",
    "COOKIE_": "параметры сессии этой установки", "TRUSTED_": "топология сети этой установки", "ALLOWED_": "адреса внешнего доступа этой установки", "STRICT_ORIGINS": "режим проверки адресов внешнего доступа этой установки", "SESSION_": "параметры сессии этой установки", "LOGIN_": "защита входа этой установки",
    "DEFAULT_": "значения по умолчанию установки (сроки хранения задаются в настройках и переносятся)", "MEETING_": "параметры встреч этой установки", "ASR_": "службы распознавания этой установки (выбор модели — в настройках, переносится)",
    "GIGAAM_": "источник модели распознавания этой установки", "LLM_": "языковая модель этой установки", "SIP_": "сеть SIP этой установки (подключения — в настройках, переносятся)", "VIDEO_": "служба видеозаписи этой установки (режимы и пределы — в настройках, переносятся)", "NGINX_": "веб-сервер этой установки",
    "HOST_NETDEV": "какой файл счётчиков сети подключить этому серверу", "VOLUME_": "откуда на этом сервере можно подключать внешние тома", "HEAVY_": "очередь тяжёлых фоновых задач этого сервера (по умолчанию подходит всем)", "BACKUP_": "каталог резервных копий этого сервера", "MIN_": "пороги проверки ресурсов этого сервера",
    "UPD_": "обслуживание диска при обновлении этого сервера (запас места, кэш сборки, хранимые версии образов)",
}


def env_file_reason(key: str) -> str | None:
    for p, why in ENV_FILE_PREFIX.items():
        if key.startswith(p):
            return why
    return None


_SECRET_HINTS = ("PASSWORD", "SECRET", "TOKEN", "MASTER_KEY", "API_KEY", "DATABASE_URL", "REDIS_URL", "_KEY")


def is_secret_env(name: str) -> bool:
    n = name.upper()
    return any(h in n for h in _SECRET_HINTS)
