"""ORM-модели. Схема БД меняется ТОЛЬКО через Alembic (backend/migrations)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, joinedload, mapped_column, raiseload, relationship, selectinload

from .base import Base, BigIntPK, JSONType, UTCDateTime, utcnow


class User(Base):
    """Локальное представление доменного пользователя. Пароли не хранятся."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ad_guid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # objectGUID, стабильный
    sam_account_name: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    upn: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # ad — доменный пользователь (пароль не хранится); local — локальный (аварийный) администратор, независимый от LDAP
    auth_source: Mapped[str] = mapped_column(String(8), default="ad", server_default="ad", nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text)            # только для local (argon2id)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    password_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Двухфакторная аутентификация (TOTP): секрет зашифрован ключом APP_MASTER_KEY; последний принятый шаг — защита от повтора кода
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Профиль из каталога (только разрешённые атрибуты) и собственная аватарка. Обновляется при каждом входе и кнопкой «Обновить данные из AD».
    title: Mapped[str | None] = mapped_column(String(300))            # должность
    department: Mapped[str | None] = mapped_column(String(300))       # подразделение
    phone: Mapped[str | None] = mapped_column(String(64))
    profile_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    avatar_mime: Mapped[str | None] = mapped_column(String(20))       # есть аватарка — файл в DATA_DIR/avatars (см. services/avatars.py)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Откуда аватарка: manual — загрузил сам пользователь; bitrix — скачана с портала (обновляется по сроку); пусто с файлом — прежняя ручная.
    avatar_source: Mapped[str | None] = mapped_column(String(10))
    # Значения профиля по источникам {"ad": {...}, "bitrix": {..., "fetched_at": iso}} и внешние идентификаторы {"bitrix": "123"} — для слияния по приоритетам
    profile_sources: Mapped[dict | None] = mapped_column(JSONType)
    external_ids: Mapped[dict | None] = mapped_column(JSONType)
    # Личные настройки чатов: {"presence": показывать ли мой статус «в сети», "sound": звук новых сообщений} (см. services/chats.py)
    chat_prefs: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    @property
    def livekit_identity(self) -> str:
        return f"u-{self.id.hex}"


class Room(Base):
    """Постоянная переговорка (настройки). Конкретные сеансы — Meeting."""

    __tablename__ = "rooms"
    __table_args__ = (Index("uq_rooms_outlook_key", "created_by_user_id", "outlook_key", unique=True),)      # одна комната на событие календаря у одного организатора

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # технический идентификатор
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    max_participants: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    transcription_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    record_audio: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    camera_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    screen_share_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    text_retention_days: Mapped[int | None] = mapped_column(Integer)   # None = бессрочно
    audio_retention_days: Mapped[int | None] = mapped_column(Integer)  # None = бессрочно
    video_retention_days: Mapped[int | None] = mapped_column(Integer)  # None = бессрочно
    # Срок своё у комнаты (true) или общий срок сервера (Администрирование → Общие → «Сроки хранения»); значения *_retention_days действуют только при true
    text_retention_custom: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    audio_retention_custom: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    video_retention_custom: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    protocol_instructions: Mapped[str | None] = mapped_column(Text)
    # Кто видит завершённую встречу после выхода: 'admin' — только администраторы (и участники, пока они на странице встречи);
    # 'participants' — участники встречи; явные разрешения (meeting_grants) действуют всегда.
    history_access: Mapped[str] = mapped_column(String(20), default="admin", server_default="admin", nullable=False)
    # Обезличивание материалов перед языковой моделью (app/privacy): off — выключено (по умолчанию), on — включено. Обязательное у администратора сильнее.
    anonymize_mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off", nullable=False)
    anonymize_profile: Mapped[str] = mapped_column(String(12), default="", server_default="", nullable=False)     # basic | strict | custom; пусто — профиль сервера
    # Какой API использовать: пусто — общий по умолчанию. Ссылка мягкая (без FK): удалённый профиль = «по умолчанию».
    llm_profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Участники входят с выключенным микрофоном (удобно для больших встреч); текст приветствия показывается при входе.
    mute_on_join: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Гостевой доступ по ссылке (без AD): включается отдельно; ссылку можно отозвать (перевыпустить токен) без удаления комнаты.
    guest_access_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    guest_token: Mapped[str | None] = mapped_column(String(64), unique=True)
    # Тип комнаты: regular — обычная (все публикуют звук/видео по правам комнаты); presentation — участники входят слушателями, публиковать
    # (микрофон, камера, экран) и править доску могут руководители и те, кому руководитель «дал слово» на время встречи.
    room_type: Mapped[str] = mapped_column(String(16), default="regular", server_default="regular", nullable=False)
    # Только для равноправных временных комнат (room_type = peer): link — войти может любой вошедший сотрудник со ссылкой; invited — владелец, администратор и приглашённые.
    peer_access: Mapped[str] = mapped_column(String(8), default="link", server_default="link", nullable=False)
    # Шифрование хранимых чата и стенограмм этой комнаты (AES-256-GCM, ключи — таблица storage_keys). Прежние записи при включении не меняются.
    encrypt_storage: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Сквозное шифрование звука и видео (LiveKit E2EE): off | full (серверные запись и распознавание недоступны) | trusted (ключ получает служба распознавания). Действует с начала следующей встречи.
    e2ee_mode: Mapped[str] = mapped_column(String(8), default="off", server_default="off", nullable=False)
    # Запланированная конференция из календаря Outlook (временная комната с окном входа): время (UTC), ключ события (идемпотентность), серия, отмена.
    scheduled_start: Mapped[datetime | None] = mapped_column(UTCDateTime)
    scheduled_end: Mapped[datetime | None] = mapped_column(UTCDateTime)
    join_opens_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    outlook_key: Mapped[str | None] = mapped_column(String(80))
    # Связь с событием календаря для серверной сверки (Graph/EWS): организатор, идентификаторы события, серия, часовой пояс и итог последней сверки.
    outlook_organizer: Mapped[str | None] = mapped_column(String(254))
    outlook_ews_id: Mapped[str | None] = mapped_column(String(700))
    outlook_rest_id: Mapped[str | None] = mapped_column(String(700))
    outlook_series_id: Mapped[str | None] = mapped_column(String(700))
    outlook_tz: Mapped[str | None] = mapped_column(String(64))
    outlook_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    outlook_sync_state: Mapped[str | None] = mapped_column(String(12))      # ok | error | missing
    outlook_sync_error: Mapped[str | None] = mapped_column(String(300))
    recurring: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Шаблон повторения серии (services/recurrence.py): по нему «Предстоящие встречи» показывают ближайшее занятие. None — неизвестен.
    outlook_recurrence: Mapped[dict | None] = mapped_column(JSONType)
    # Перенесённые и отменённые занятия серии из календаря (серверная сверка): {"cancelled": [даты], "moved": {дата: [начало, окончание]}}.
    outlook_exceptions: Mapped[dict | None] = mapped_column(JSONType)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Начинать запись аудио автоматически при старте встречи (иначе — вручную). Транскрибация идёт всегда (её можно остановить во встрече).
    auto_record: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Общая запись всей встречи: audio — единая аудиозапись; audio_video — зарезервировано (видео включается отдельно: rooms.video_mode); off — общая запись не создаётся.
    recording_mode: Mapped[str] = mapped_column(String(12), default="audio", server_default="audio", nullable=False)
    # Видеозапись всей встречи одним файлом (MP4, LiveKit Egress), независимо от записи аудио: off — нет; manual — руководитель запускает и останавливает сам;
    # auto — запись идёт, пока в комнате есть участники (для презентационных комнат включается по умолчанию, если администратор разрешил видеозапись).
    video_mode: Mapped[str] = mapped_column(String(8), default="off", server_default="off", nullable=False)
    video_quality: Mapped[str] = mapped_column(String(8), default="720p", server_default="720p", nullable=False)   # 720p | 1080p
    # Качество камеры участников по умолчанию (при входе в комнату; участник может сменить у себя): auto | high | medium | low | min | off. «min» — 180p, до 100 кбит/с, 5 кадров/с.
    camera_quality: Mapped[str] = mapped_column(String(8), default="low", server_default="low", nullable=False)
    # Трансляция (LiveKit Egress → HLS и внешние площадки, зрители смотрят без подключения к LiveKit). Включается на комнате любого типа; тип «broadcast» включает её по умолчанию.
    live_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    live_start: Mapped[str] = mapped_column(String(8), default="manual", server_default="manual", nullable=False)      # manual | auto (эфир начинается с первым выступающим)
    live_quality: Mapped[str] = mapped_column(String(8), default="1080p", server_default="1080p", nullable=False)     # 720p | 1080p | 1440p
    live_record: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)    # сохранять MP4-запись эфира в историю
    live_own_hls: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)   # собственный просмотр (страница зрителя и ссылка на поток); иначе только внешние площадки
    live_title: Mapped[str | None] = mapped_column(String(200))                  # название мероприятия на странице зрителя (пусто — название комнаты)
    live_starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime)         # объявленное время начала (страница ожидания, обратный отсчёт)
    live_token: Mapped[str | None] = mapped_column(String(64), unique=True)      # ссылка зрителя /live/<токен>; перевыпуск отзывает прежнюю
    live_view_access: Mapped[str | None] = mapped_column(String(40), unique=True)    # идентификатор доступа к HLS для страницы зрителя (имя ссылки в /live/acc); смена — мгновенный отзыв
    live_stream_access: Mapped[str | None] = mapped_column(String(40), unique=True)  # то же для ссылки на поток (отдельно, отзывается независимо)
    live_password_hash: Mapped[str | None] = mapped_column(String(255))         # пароль зрителя (argon2id); не совпадает с паролем выступающего (rooms.password_hash)
    live_replay: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)    # зрители могут смотреть запись последнего эфира на странице после его окончания
    live_cdn: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)       # раздавать этот эфир через CDN (если администратор включил CDN)
    live_password_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    live_download: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)    # зрители могут скачать запись эфира (если запись показывается)
    live_link_days: Mapped[int] = mapped_column(Integer, default=5, server_default="5", nullable=False)                 # сколько дней после эфира ссылка зрителя открывает запись
    # Могут ли обычные участники (не руководители) править общую доску; руководители — всегда.
    board_allowed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    # Кто работает с общей доской: auto — по типу комнаты (обычная: все, если board_allowed; презентация: только руководитель); everyone — все правят;
    # speakers — руководители и те, кому дали слово; leaders — правят только руководители, остальные смотрят; private — доска только у руководителей
    # (остальные её не видят и не получают её изменений).
    board_access: Mapped[str] = mapped_column(String(10), default="auto", server_default="auto", nullable=False)
    # Скрывать нецензурную лексику в стенограмме (выдача: живая стенограмма, история, субтитры, выгрузки, письма, материалы для протокола); исходный текст хранится как есть.
    mask_profanity: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    # Забытая встреча: человек остался в комнате один и столько минут ничего не делает (не говорит, не показывает экран, не трогает страницу) — встреча
    # завершается после предупреждения. 0 — не завершать. Встреча, где есть другие люди, по тишине не завершается: молча слушать — нормально.
    idle_end_minutes: Mapped[int] = mapped_column(Integer, default=30, server_default=text("30"), nullable=False)
    # Значок комнаты: NULL — стандартный (цветной квадрат с буквами); library — из встроенной библиотеки (icon_key); image — загруженное изображение (файл в каталоге данных, icon_rev — его хэш).
    icon_kind: Mapped[str | None] = mapped_column(String(10))
    icon_key: Mapped[str | None] = mapped_column(String(40))
    icon_rev: Mapped[str | None] = mapped_column(String(16))
    icon_hue: Mapped[int | None] = mapped_column(Integer)          # цвет буквенного и библиотечного значка (оттенок 0–359 из палитры интерфейса); NULL — по названию
    # доставка материалов встречи по почте (настраивает руководитель): {enabled, materials[], recipients{leaders,participants,users[],emails[]}}
    mail_delivery: Mapped[dict | None] = mapped_column(JSONType)
    # Языковая модель комнаты: inherit — системная по умолчанию; profile — подключение (llm_profile_id); off — отключена.
    # Для комнат старых версий: llm_profile_id задан → profile. Выбранный профиль удалён/модель недоступна → политика llm.on_missing (системная или «недоступна»).
    llm_mode: Mapped[str] = mapped_column(String(10), default="inherit", server_default="inherit", nullable=False)
    # То же для КРАТКОГО РЕЗЮМЕ (протокол и резюме — разные задачи, модель выбирается отдельно): inherit — системная модель для резюме.
    llm_summary_mode: Mapped[str] = mapped_column(String(10), default="inherit", server_default="inherit", nullable=False)
    llm_summary_profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Телефония (SIP через LiveKit SIP): off — отключена; default — профиль по умолчанию; profile — конкретный (sip_profile_id).
    sip_mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off", nullable=False)
    sip_profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    sip_extension: Mapped[str | None] = mapped_column(String(32), unique=True)      # внутренний номер комнаты для входящих звонков
    sip_allow_inbound: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    sip_allow_outbound: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    sip_dispatch_rule_id: Mapped[str | None] = mapped_column(String(100))          # правило LiveKit для входящих (постоянное, переиспользуется)
    sip_contacts: Mapped[list | None] = mapped_column(JSONType)                     # сохранённые номера для исходящих: [{name, number}]
    welcome_message: Mapped[str | None] = mapped_column(Text)
    # Автоматически формировать «Карту разговора» после встречи: inherit — как в системных настройках («Протоколы»), on / off — явно для комнаты.
    auto_map_mode: Mapped[str] = mapped_column(String(10), default="inherit", server_default="inherit", nullable=False)
    # «Память комнаты» (эволюция обсуждений): off / on. Включённая память строит карты встреч сама и связывает их темы между встречами (services/room_memory.py).
    memory_mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off", nullable=False)
    # Хранить историю тем дольше стенограммы: при очистке текста по сроку события остаются без цитат и с пометкой «первоисточник удалён».
    memory_keep: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Прежние технические идентификаторы (адреса) комнаты: по ним старая ссылка перенаправляет на нынешнюю. Список строк.
    slug_history: Mapped[list | None] = mapped_column(JSONType)
    # Срок жизни: permanent — обычная переговорка; temporary — временная, создаётся пользователем на одну встречу и по её окончании закрывается.
    # (Не путать с room_type: обычная / презентационная.) Материалы закрытой временной комнаты остаются в истории: строка не удаляется.
    lifetime: Mapped[str] = mapped_column(String(12), default="permanent", server_default="permanent", nullable=False)
    # Состояние временной комнаты: active → grace_period (все вышли, ждём возврата) → closed. У постоянной всегда active.
    lifecycle: Mapped[str] = mapped_column(String(12), default="active", server_default="active", nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    auto_close_at: Mapped[datetime | None] = mapped_column(UTCDateTime)      # когда комната закроется сама, если никто не вернётся
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_by_name: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    # Группа комнат на главной (подразделение, отдел): её владельцы и операторы управляют комнатами группы как руководители. NULL — без группы.
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("room_groups.id", ondelete="SET NULL"), index=True)

    acl: Mapped[list["RoomAcl"]] = relationship(back_populates="room", cascade="all, delete-orphan", lazy="selectin")
    moderators: Mapped[list["RoomModerator"]] = relationship(back_populates="room", cascade="all, delete-orphan", lazy="selectin")
    # люди группы (владельцы и операторы) — только для проверки прав; правятся через RoomGroup.members
    group_managers: Mapped[list["RoomGroupMember"]] = relationship(primaryjoin="Room.group_id == foreign(RoomGroupMember.group_id)", viewonly=True, lazy="selectin")
    # кому вход закрыт (сильнее разрешений) и списки входа группы — для правила rooms.acl_allows; список группы правится через RoomGroup.access
    deny: Mapped[list["RoomDeny"]] = relationship(back_populates="room", cascade="all, delete-orphan", lazy="selectin")
    group_access: Mapped[list["RoomGroupAccess"]] = relationship(primaryjoin="Room.group_id == foreign(RoomGroupAccess.group_id)", viewonly=True, lazy="selectin")


class RoomAcl(Base):
    """Кому разрешён вход: AD-группа (DN) или конкретный пользователь (objectGUID)."""

    __tablename__ = "room_acl"
    __table_args__ = (UniqueConstraint("room_id", "subject_type", "subject_ref", name="uq_room_acl_subject"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)  # 'group' | 'user'
    subject_ref: Mapped[str] = mapped_column(String(512), nullable=False)  # group DN (lower) | ad_guid
    display_name: Mapped[str | None] = mapped_column(String(300))

    room: Mapped[Room] = relationship(back_populates="acl")


class RoomDeny(Base):
    """Кому вход в комнату закрыт: AD-группа (DN) или пользователь (objectGUID). Запрет сильнее разрешения; не действует на администраторов сервера
    и руководителей комнаты — иначе комнату можно закрыть от тех, кто ею управляет."""

    __tablename__ = "room_deny"
    __table_args__ = (UniqueConstraint("room_id", "subject_type", "subject_ref", name="uq_room_deny_subject"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)  # 'group' | 'user'
    subject_ref: Mapped[str] = mapped_column(String(512), nullable=False)  # group DN (lower) | ad_guid (lower)
    display_name: Mapped[str | None] = mapped_column(String(300))

    room: Mapped[Room] = relationship(back_populates="deny")


class RoomGroup(Base):
    """Группа комнат на главной странице: подразделение, отдел, «комнаты под проект». Название, описание и значок задаёт администратор или владелец группы.
    Владельцы (назначает администратор) и операторы (назначают владельцы) создают комнаты группы и управляют ими без системной админки."""

    __tablename__ = "room_groups"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # значок — как у комнаты (services/room_icons): library / image; цвет — оттенок 0–359
    icon_kind: Mapped[str | None] = mapped_column(String(10))
    icon_key: Mapped[str | None] = mapped_column(String(40))
    icon_rev: Mapped[str | None] = mapped_column(String(16))
    icon_hue: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    members: Mapped[list["RoomGroupMember"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="RoomGroupMember.id")
    access: Mapped[list["RoomGroupAccess"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="RoomGroupAccess.id")


class RoomGroupMember(Base):
    """Человек или группа каталога в группе комнат: owner — владелец (группа, её люди, комнаты), operator — оператор (создаёт комнаты группы и управляет ими)."""

    __tablename__ = "room_group_members"
    __table_args__ = (UniqueConstraint("group_id", "subject_type", "subject_ref", name="uq_room_group_member"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("room_groups.id", ondelete="CASCADE"), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)          # owner | operator
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)  # 'group' | 'user'
    subject_ref: Mapped[str] = mapped_column(String(512), nullable=False)  # group DN (lower) | ad_guid (lower)
    display_name: Mapped[str | None] = mapped_column(String(300))


class RoomGroupAccess(Base):
    """Вход в комнаты группы: allow — кто может входить (пустой список не ограничивает), deny — кому закрыто. Группа сильнее комнаты: кого не пускает группа,
    того не пускает ни одна её комната; комната без своего списка «Кто может заходить» открыта всем, кого пускает группа (services/rooms.acl_allows)."""

    __tablename__ = "room_group_access"
    __table_args__ = (UniqueConstraint("group_id", "effect", "subject_type", "subject_ref", name="uq_room_group_access"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("room_groups.id", ondelete="CASCADE"), index=True, nullable=False)
    effect: Mapped[str] = mapped_column(String(5), nullable=False)         # allow | deny
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)  # 'group' | 'user'
    subject_ref: Mapped[str] = mapped_column(String(512), nullable=False)  # group DN (lower) | ad_guid (lower)
    display_name: Mapped[str | None] = mapped_column(String(300))


class RoomModerator(Base):
    """Руководитель (модератор) комнаты: AD-группа или пользователь. Может выключать микрофоны участников; вход в комнату ему разрешён всегда."""

    __tablename__ = "room_moderators"
    __table_args__ = (UniqueConstraint("room_id", "subject_type", "subject_ref", name="uq_room_moderator_subject"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(10), nullable=False)  # 'group' | 'user'
    subject_ref: Mapped[str] = mapped_column(String(512), nullable=False)  # group DN (lower) | ad_guid (lower)
    display_name: Mapped[str | None] = mapped_column(String(300))

    room: Mapped[Room] = relationship(back_populates="moderators")


class RoomInvitee(Base):
    """Приглашённый на запланированную конференцию (из события календаря Outlook): адрес почты, имя, сотрудник (если найден по адресу).
    Только сведения «кто приглашён» — для списка «Предстоящие встречи» и карточки встречи; права входа даёт не эта таблица, а правила комнаты."""

    __tablename__ = "room_invitees"
    __table_args__ = (UniqueConstraint("room_id", "email", name="uq_room_invitee_email"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(254), index=True, nullable=False)                 # строчными
    name: Mapped[str | None] = mapped_column(String(300))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    optional: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    source: Mapped[str] = mapped_column(String(10), default="addin", server_default="addin", nullable=False)   # addin | calendar — откуда последнее подтверждение
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Meeting(Base):
    """Конкретный сеанс встречи в комнате."""

    __tablename__ = "meetings"
    __table_args__ = (
        # не более одной активной встречи на комнату
        Index("uq_meetings_one_active_per_room", "room_id", unique=True,
              postgresql_where=text("ended_at IS NULL"), sqlite_where=text("ended_at IS NULL")),
        Index("ix_meetings_finalize_pending", "ended_at", postgresql_where=text("ended_at IS NOT NULL AND finalized_at IS NULL"),
              sqlite_where=text("ended_at IS NOT NULL AND finalized_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    livekit_room: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)  # m-<uuid hex>
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    # Очередь обработки — сама эта строка: «завершена, но не обработана» пишется одной транзакцией с ended_at и переживает перезапуск и сбой Redis
    finalized_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finalize_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    finalize_after: Mapped[datetime | None] = mapped_column(UTCDateTime)    # следующая попытка не раньше
    finalize_error: Mapped[str | None] = mapped_column(String(500))
    end_reason: Mapped[str | None] = mapped_column(String(40))
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    empty_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Настройки ЭТОЙ встречи поверх настроек комнаты (задаёт руководитель): рассылка материалов и языковая модель; None — как в комнате
    delivery_override: Mapped[dict | None] = mapped_column(JSONType)
    llm_override: Mapped[dict | None] = mapped_column(JSONType)
    llm_summary_override: Mapped[dict | None] = mapped_column(JSONType)
    transcription_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    record_audio: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    record_video: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)     # видеозапись идёт сейчас (задача Egress запущена)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    room: Mapped[Room] = relationship(lazy="joined")
    participants: Mapped[list["MeetingParticipant"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", lazy="selectin"
    )


class MeetingParticipant(Base):
    __tablename__ = "meeting_participants"
    __table_args__ = (Index("ix_meeting_participants_meeting_user", "meeting_id", "user_id"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    joined_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)  # токен выдан
    connected_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # подтверждено LiveKit
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # удалён руководителем: до конца встречи и в её материалах прав участника нет
    # Снимок данных сотрудника на момент встречи (ФИО, должность, подразделение, e-mail, телефон): не меняется после сохранения, протоколы показывают данные того времени
    snapshot: Mapped[dict | None] = mapped_column(JSONType)

    meeting: Mapped[Meeting] = relationship(back_populates="participants")
    user: Mapped[User] = relationship(lazy="joined")


class TranscriptSegment(Base):
    """Реплика одного участника. Каждый микрофон — отдельный трек → независимые записи."""

    __tablename__ = "transcript_segments"
    __table_args__ = (Index("ix_segments_meeting_started", "meeting_id", "started_at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    segment_uid: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)  # идемпотентность приёма
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    guest_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("guest_participants.id", ondelete="SET NULL"), index=True)
    participant_identity: Mapped[str] = mapped_column(String(80), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    ended_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(16))
    model: Mapped[dict | None] = mapped_column(JSONType)  # провайдер/модель/устройство
    metrics: Mapped[dict | None] = mapped_column(JSONType)  # длительности, очередь
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    user: Mapped[User | None] = relationship(lazy="joined")
    guest: Mapped["GuestParticipant | None"] = relationship(lazy="joined")


class GuestParticipant(Base):
    """Гость встречи (вход по ссылке без AD). Это отдельный тип участника, а НЕ фиктивный пользователь AD: у него нет прав и учётной записи."""

    __tablename__ = "guest_participants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    participant_type: Mapped[str] = mapped_column(String(10), default="guest", server_default="guest", nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    client: Mapped[str | None] = mapped_column(String(160))
    joined_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    connected_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Идентификатор участника в LiveKit, если он выдан не нами (входящий телефонный звонок: sip_<номер>…); иначе выводится из id
    lk_identity: Mapped[str | None] = mapped_column(String(160), index=True)
    # Почта, которую гость указал при входе: контакт для организаторов и администраторов (другим участникам не показывается); материалы встречи на неё —
    # только с согласием гостя (materials_consent) и если рассылка включена в настройках комнаты
    email: Mapped[str | None] = mapped_column(String(254))
    materials_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # сколько гость пробыл в звонке за прошлые подключения (текущее — от connected_at): материалы уходят только тому, кто посидел и послушал
    present_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)

    @property
    def is_phone(self) -> bool:
        return self.participant_type == "phone"

    @property
    def label(self) -> str:
        """Как показывать участника: гость — «Имя (гость)», телефонный абонент — «Телефон: +7…»."""
        return self.display_name if self.is_phone else f"{self.display_name} (гость)"

    @property
    def livekit_identity(self) -> str:
        if self.lk_identity:
            return self.lk_identity
        return f"{'p' if self.is_phone else 'g'}-{self.id.hex}"


class MeetingChatMessage(Base):
    """Сообщение чата встречи. Привязано к конкретной встрече (в одной комнате встреч много), хранится вместе с материалами встречи."""

    __tablename__ = "meeting_chat_messages"
    __table_args__ = (Index("ix_chat_meeting_id", "meeting_id", "id"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    author_type: Mapped[str] = mapped_column(String(10), default="user", nullable=False)  # user | guest | system
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    guest_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("guest_participants.id", ondelete="SET NULL"))
    author_name: Mapped[str] = mapped_column(String(300), nullable=False)  # имя на момент отправки
    text: Mapped[str] = mapped_column(Text, nullable=False)


class ChatAttachment(Base):
    """Вложение чата: в базе — только метаданные, сам файл лежит в файловом хранилище (профиль хранилища или локальный диск приложения).
    До отправки сообщения (`message_id` пуст) вложение «ожидает» и удаляется, если сообщение так и не отправлено."""

    __tablename__ = "meeting_chat_attachments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("meeting_chat_messages.id", ondelete="CASCADE"), index=True)
    uploader_type: Mapped[str] = mapped_column(String(10), nullable=False)       # user | guest
    uploader_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)               # очищенное имя для показа и скачивания
    mime: Mapped[str] = mapped_column(String(120), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)                 # image | file
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)        # путь внутри хранилища (формирует сервер, не клиент)
    profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)                   # профиль хранилища на момент загрузки (None — локальный диск)
    file_state: Mapped[str] = mapped_column(String(12), default="ok", server_default="ok", nullable=False)   # ok | missing
    file_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)


class StorageProfile(Base):
    """Профиль файлового хранилища: создаётся администратором один раз (локальный каталог или SMB-ресурс с учётной записью), а функции
    (записи, протоколы, стенограммы, вложения чата, доски) лишь выбирают профиль. Пароль хранится зашифрованным."""

    __tablename__ = "storage_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)                 # local | smb
    config: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)  # local_path | smb_server, smb_share, smb_base_path, smb_username, smb_domain
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class MeetingWhiteboard(Base):
    """Общая доска встречи: схема в формате draw.io (XML) — её можно открыть и продолжить редактировать; одна на встречу."""

    __tablename__ = "meeting_whiteboards"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True)
    xml: Mapped[str] = mapped_column(Text, default="", nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)       # номер последнего учтённого в снимке патча
    shapes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)    # блоков и связей (для списка встреч и протокола)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(300))


class AuditLog(Base):
    """Аудит административных действий (отдельно от технического лога)."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_name: Mapped[str] = mapped_column(String(300), nullable=False)
    action: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str] = mapped_column(String(80), nullable=False)
    details: Mapped[dict | None] = mapped_column(JSONType)
    request_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(12), default="user", server_default="user", nullable=False)   # user | guest | system | service
    user_agent: Mapped[str | None] = mapped_column(String(300))
    session_id: Mapped[str | None] = mapped_column(String(24))              # отпечаток сеанса, не сам идентификатор
    result: Mapped[str] = mapped_column(String(12), default="success", server_default="success", index=True, nullable=False)   # success | denied | failure
    sig: Mapped[str | None] = mapped_column(String(64))                     # HMAC записи (services/audit.py); пусто у записей до появления подписи


class AppSetting(Base):
    """Глобальные настройки; секретные значения хранятся зашифрованными (SecretBox)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(300))


class Recording(Base):
    """Файл записи аудио одного участника (хранение отдельно от текста, свой срок)."""

    __tablename__ = "recordings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    participant_identity: Mapped[str] = mapped_column(String(80), nullable=False)
    path: Mapped[str] = mapped_column(String(1000), nullable=False)  # относительно каталога записей
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    duration_s: Mapped[int | None] = mapped_column(Integer)
    # local — только локальный том; pending/failed — выгрузка во внешнее хранилище не удалась (будет повтор); exported — выгружена
    export_status: Mapped[str] = mapped_column(String(20), default="local", server_default="local", nullable=False)
    export_location: Mapped[str | None] = mapped_column(String(1000))
    export_error: Mapped[str | None] = mapped_column(String(500))
    exported_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # в каком хранилище лежит выгруженный файл: audio — хранилище аудиозаписей, video — видеозаписей (раздел «Видеозапись»); у записей до 0.52.0 — audio
    export_area: Mapped[str | None] = mapped_column(String(10))
    export_profile_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)   # профиль, где лежит выгруженный файл; пусто — старая запись, ищется по текущей настройке
    # ok — файл есть (по последней сверке); missing — удалён из хранилища/с диска вне приложения: ссылка не отдаётся
    file_state: Mapped[str] = mapped_column(String(12), default="ok", server_default="ok", nullable=False)   # ok | missing | deleting (удаление не завершено)
    file_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # удаление файла (локально и во внешнем хранилище): строка живёт, пока файл не удалён везде — недоступное хранилище не теряет сведения о файле
    delete_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    delete_error: Mapped[str | None] = mapped_column(String(300))
    delete_next_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    # participant — файл одного участника (для транскрибации и разбора); mix_audio / mix_video — общая запись ВСЕЙ встречи (основной материал для просмотра в браузере)
    kind: Mapped[str] = mapped_column(String(12), default="participant", server_default="participant", nullable=False)
    mime: Mapped[str | None] = mapped_column(String(60))
    # ready — файл готов; processing — общая запись формируется в фоне; failed — не удалось (причина в error)
    status: Mapped[str] = mapped_column(String(12), default="ready", server_default="ready", nullable=False)
    error: Mapped[str | None] = mapped_column(String(300))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)    # момент, которому соответствует 0:00 записи: по нему реплики стенограммы связываются с плеером
    sha256: Mapped[str | None] = mapped_column(String(64))              # контрольная сумма (заполняется при переносе между хранилищами)
    has_video: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    egress_id: Mapped[str | None] = mapped_column(String(64), index=True)                                      # задача LiveKit Egress, создавшая файл (видеозапись)


class RecordingWaveform(Base):
    """Волновая форма записи: массив пиков громкости (1 байт на 100 мс), строится один раз. Привязана к записи, а не к файлу — при переносе между хранилищами не пересчитывается."""

    __tablename__ = "recording_waveforms"

    recording_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default="processing", server_default="processing", nullable=False)   # processing | ready | failed
    bucket_ms: Mapped[int] = mapped_column(Integer, default=100, server_default="100", nullable=False)
    peaks: Mapped[bytes] = mapped_column(LargeBinary, default=b"", nullable=False)
    error: Mapped[str | None] = mapped_column(String(300))
    built_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Protocol(Base):
    """Протокол встречи: 'transcript' — полный текст по времени; 'summary' — краткий протокол от LLM."""

    __tablename__ = "protocols"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # transcript | summary
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending | ready | failed
    content: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict | None] = mapped_column(JSONType)  # модель, метрики обезличивания, путь экспорта
    created_by: Mapped[str | None] = mapped_column(String(300))
    instruction: Mapped[str | None] = mapped_column(Text)  # инструкция, с которой сформирован текст
    title: Mapped[str | None] = mapped_column(String(300))
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    edited_by: Mapped[str | None] = mapped_column(String(300))
    # состояние ВЫГРУЖЕННОГО файла (сам текст — в базе): ok | missing — файл удалён из хранилища
    file_state: Mapped[str] = mapped_column(String(12), default="ok", server_default="ok", nullable=False)
    file_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ConversationMap(Base):
    """Карта разговора одной встречи (тема → отрезки времени → участники → источники). Первичны ДАННЫЕ (`data`, проверенный JSON), а не HTML:
    страница и HTML-выгрузка строятся из них. Пользовательские правки (`edits`) хранятся отдельно и переживают пересоздание карты."""

    __tablename__ = "conversation_maps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)   # pending | running | ready | failed
    data: Mapped[dict | None] = mapped_column(JSONType)       # карта: темы, отрезки, участники, источники (см. services/conv_map.py)
    edits: Mapped[dict | None] = mapped_column(JSONType)      # правки пользователя: {topic_id: {title, category, note}} — отдельно от результата модели
    meta: Mapped[dict | None] = mapped_column(JSONType)       # модель, время этапов, чанки, повторы, токены, предупреждения
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class RoomMemory(Base):
    """Состояние «памяти комнаты»: какие карты встреч уже учтены, ручные привязки тем и отзывы на наблюдения. Одна строка на комнату."""

    __tablename__ = "room_memories"

    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default="idle", nullable=False)       # idle | running | failed
    error: Mapped[str | None] = mapped_column(String(500))
    processed: Mapped[dict | None] = mapped_column(JSONType)     # {meeting_id: время обновления карты, по которой учтена встреча}
    overrides: Mapped[dict | None] = mapped_column(JSONType)     # {"<meeting_id>:<topic_id>": thread_id | "new"} — ручные привязки; анализ их не переопределяет
    feedback: Mapped[dict | None] = mapped_column(JSONType)      # {ключ наблюдения: {"status": "useful"|"dismissed", "by", "at"}}
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class RoomThread(Base):
    """Сквозная тема комнаты: одна проблема или идея, к которой возвращались на разных встречах. Состояние считается по событиям; поля user_* — правки людей."""

    __tablename__ = "room_threads"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(String(600))
    category: Mapped[str] = mapped_column(String(20), default="general", nullable=False)
    user_title: Mapped[str | None] = mapped_column(String(200))
    user_state: Mapped[str | None] = mapped_column(String(20))     # закрыта / в работе и т. п. — указал человек
    user_author: Mapped[str | None] = mapped_column(String(200))   # автор исходного предложения — указал человек
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class RoomThreadEvent(Base):
    """Событие сквозной темы на конкретной встрече: обсуждали, предложили, решили, поручили, спросили. Источник — карта встречи (у пунктов есть реплика-основание)."""

    __tablename__ = "room_thread_events"
    __table_args__ = (Index("ix_thread_events_room_at", "room_id", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("room_threads.id", ondelete="CASCADE"), index=True, nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    topic_id: Mapped[str] = mapped_column(String(40), nullable=False)     # тема в карте встречи
    source_gone: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)   # до поля text: оно перекрывает text() в теле класса
    kind: Mapped[str] = mapped_column(String(12), nullable=False)         # mention | proposal | decision | task | question
    text: Mapped[str] = mapped_column(String(600), nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    sec: Mapped[int | None] = mapped_column(Integer)
    speaker: Mapped[str | None] = mapped_column(String(200))
    quote: Mapped[str | None] = mapped_column(String(300))
    assignee: Mapped[str | None] = mapped_column(String(200))
    deadline: Mapped[str | None] = mapped_column(String(100))
    segment_id: Mapped[int | None] = mapped_column(Integer)


class MailTemplate(Base):
    """Шаблон письма с материалами встречи (тема, текст, подпись, материалы по умолчанию); переменные {{meeting_title}} и др. подставляются при отправке."""

    __tablename__ = "mail_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[str | None] = mapped_column(Text)
    materials: Mapped[list | None] = mapped_column(JSONType)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ProtocolTemplate(Base):
    """Сохранённая инструкция для протокола: общая (admin) или личная."""

    __tablename__ = "protocol_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="any", nullable=False)  # summary | protocol | any
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(String(10), nullable=False)  # global | user
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class MeetingGrant(Base):
    """Явное разрешение пользователю смотреть завершённую встречу (выдаёт администратор)."""

    __tablename__ = "meeting_grants"
    __table_args__ = (UniqueConstraint("meeting_id", "user_id", name="uq_meeting_grant"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    granted_by: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship(lazy="joined")


class ApiProfile(Base):
    """Именованный API внешнего сервиса: языковой модели (kind=llm) или обезличивания (kind=anonymizer). Несколько на тип;
    один — по умолчанию, комната может выбрать свой. Секрет (токен/ключ) хранится зашифрованным."""

    __tablename__ = "api_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)  # поля настроек без секрета
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("kind", "name", name="uq_api_profile_name"),)


class EventLog(Base):
    """Журнал событий для диагностики: входы, подключения, ошибки устройств, сеть, действия. Хранится N дней (по умолчанию 30),
    очищается автоматически; опционально дублируется во внешнее хранилище. Содержимое разговоров и секреты сюда не попадают."""

    __tablename__ = "event_log"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    level: Mapped[str] = mapped_column(String(8), index=True, default="info", nullable=False)  # debug|info|warn|error
    category: Mapped[str] = mapped_column(String(24), index=True, nullable=False)  # auth|room|client|device|network|admin|llm|storage|asr|system
    event: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(300), index=True)
    room: Mapped[str | None] = mapped_column(String(200), index=True)
    meeting_id: Mapped[str | None] = mapped_column(String(40))
    ip: Mapped[str | None] = mapped_column(String(64))
    client: Mapped[str | None] = mapped_column(String(160))   # «Chrome 130 · Windows 11» — браузер и ОС
    message: Mapped[str | None] = mapped_column(String(600))
    data: Mapped[dict | None] = mapped_column(JSONType)
    request_id: Mapped[str | None] = mapped_column(String(64))


class LdapProfile(Base):
    """Подключение к каталогу (LDAPS), настраиваемое из веб-интерфейса. Пароль сервисной учётной записи — зашифрован."""

    __tablename__ = "ldap_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    host: Mapped[str] = mapped_column(String(253), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=636, nullable=False)
    protocol: Mapped[str] = mapped_column(String(10), default="ldaps", server_default="ldaps", nullable=False)   # ldaps | starttls
    base_dn: Mapped[str] = mapped_column(String(500), nullable=False)
    upn_suffix: Mapped[str] = mapped_column(String(253), default="", server_default="", nullable=False)
    netbios_domain: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    timeout_s: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    bind_dn: Mapped[str] = mapped_column(String(500), nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    login_attribute: Mapped[str] = mapped_column(String(64), default="sAMAccountName", server_default="sAMAccountName", nullable=False)
    display_name_attribute: Mapped[str] = mapped_column(String(64), default="displayName", server_default="displayName", nullable=False)
    email_attribute: Mapped[str] = mapped_column(String(64), default="mail", server_default="mail", nullable=False)
    use_for_users: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    use_for_admins: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class CaCertificate(Base):
    """Корневой/промежуточный сертификат удостоверяющего центра для проверки LDAPS (и, по желанию, SMTP). Закрытых ключей здесь нет."""

    __tablename__ = "ca_certificates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    subject: Mapped[str] = mapped_column(String(1000), nullable=False)
    issuer: Mapped[str] = mapped_column(String(1000), nullable=False)
    serial: Mapped[str] = mapped_column(String(100), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    not_before: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    not_after: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    is_ca: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    self_signed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pem: Mapped[str] = mapped_column(Text, nullable=False)
    added_by: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class MailProfile(Base):
    """Профиль исходящей почты (SMTP). Пароль — зашифрован. Активен один профиль (`is_active`)."""

    __tablename__ = "mail_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    host: Mapped[str] = mapped_column(String(253), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    security: Mapped[str] = mapped_column(String(10), default="starttls", server_default="starttls", nullable=False)   # none | starttls | ssl
    auth_type: Mapped[str] = mapped_column(String(10), default="none", server_default="none", nullable=False)         # none | login
    username: Mapped[str] = mapped_column(String(320), default="", server_default="", nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    from_address: Mapped[str] = mapped_column(String(320), nullable=False)
    from_name: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    timeout_s: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    verify_cert: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class MailMessage(Base):
    """Письмо в очереди. Тела писем и документы в таблице НЕ хранятся — собираются из данных встречи в момент отправки."""

    __tablename__ = "mail_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("meetings.id", ondelete="SET NULL"), index=True)
    room_name: Mapped[str | None] = mapped_column(String(200))
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    kinds: Mapped[list | None] = mapped_column(JSONType)        # какие материалы: protocol | summary | transcript …
    options: Mapped[dict | None] = mapped_column(JSONType)      # {"archive": true} — одним архивом (zip)
    trigger: Mapped[str] = mapped_column(String(10), default="auto", nullable=False)   # auto | manual | test
    requested_by: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(10), default="queued", index=True, nullable=False)   # queued | sending | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(600))
    delivery: Mapped[str | None] = mapped_column(String(10))     # attachment | link — как доставлены материалы
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    sending_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class StorageTransfer(Base):
    """Задание переноса записей между локальным диском и внешним хранилищем (фоновое, возобновляемое)."""

    __tablename__ = "storage_transfers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    direction: Mapped[str] = mapped_column(String(12), nullable=False)               # to_external | to_local
    scope: Mapped[str] = mapped_column(String(10), default="all", server_default="all", nullable=False)   # all | meeting
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("meetings.id", ondelete="SET NULL"))
    state: Mapped[str] = mapped_column(String(12), default="queued", server_default="queued", index=True, nullable=False)   # queued | running | done | failed | cancelled
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    bytes_total: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    bytes_done: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class StorageTransferItem(Base):
    """Один файл задания переноса: его состояние хранится в базе, поэтому после перезапуска сервера перенос продолжается с оставшихся."""

    __tablename__ = "storage_transfer_items"
    __table_args__ = (Index("ix_storage_transfer_items_state", "transfer_id", "state"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_transfers.id", ondelete="CASCADE"), index=True, nullable=False)
    recording_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    state: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending", nullable=False)   # pending | done | skipped | failed
    error: Mapped[str | None] = mapped_column(String(500))
    bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    # Файл-источник удаляется не сразу после переключения, а после «отсрочки» (пока не оборвутся уже идущие воспроизведения) и только если копия на месте
    cleanup_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class StorageMigration(Base):
    """Перенос данных между двумя профилями хранилищ: оценка → копирование с проверкой → переключение → отдельно подтверждаемая очистка источника.
    Состояние в базе: после перезапуска задание продолжается с оставшихся файлов."""

    __tablename__ = "storage_migrations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_name: Mapped[str] = mapped_column(String(120), default="", server_default="", nullable=False)
    target_name: Mapped[str] = mapped_column(String(120), default="", server_default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(10), default="full", server_default="full", nullable=False)     # full | selected
    groups: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)     # что переносится: audio, video, documents, chat_files, journal, backups, other
    state: Mapped[str] = mapped_column(String(14), default="scanning", server_default="scanning", index=True, nullable=False)
    resume_state: Mapped[str | None] = mapped_column(String(14))                     # куда вернуться из waiting
    total: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    done: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    failed: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    bytes_total: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    bytes_done: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    estimate: Mapped[dict | None] = mapped_column(JSONType)                          # разбивка, свободное место, ожидаемая длительность
    switched: Mapped[dict | None] = mapped_column(JSONType)                          # что было до переключения: для отката и отчёта
    report: Mapped[dict | None] = mapped_column(JSONType)
    events: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)     # журнал задания, последние записи
    error: Mapped[str | None] = mapped_column(String(500))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    created_by: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    copy_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    switched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class StorageMigrationItem(Base):
    """Один файл переноса."""

    __tablename__ = "storage_migration_items"
    __table_args__ = (Index("ix_storage_migration_items_state", "migration_id", "state"), UniqueConstraint("migration_id", "path", name="uq_storage_migration_item_path"))

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    migration_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_migrations.id", ondelete="CASCADE"), nullable=False)
    path: Mapped[str] = mapped_column(String(1500), nullable=False)                  # относительно корня профиля, раскладка на обоих хранилищах одинакова
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    mtime: Mapped[float] = mapped_column(Float, default=0.0, server_default="0", nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending", nullable=False)   # pending | done | failed | gone | cleaned | kept
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    overwrite: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    error: Mapped[str | None] = mapped_column(String(500))


class StorageSyncRun(Base):
    """Запуск сверки метаданных базы с реальным содержимым хранилищ (отчёт для администратора)."""

    __tablename__ = "storage_sync_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trigger: Mapped[str] = mapped_column(String(10), nullable=False)    # manual | auto
    actor: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="running", nullable=False)   # running | ok | partial | unavailable | failed
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missing: Mapped[int] = mapped_column(Integer, default=0, nullable=False)       # впервые обнаружены отсутствующими
    restored: Mapped[int] = mapped_column(Integer, default=0, nullable=False)      # снова на месте
    orphans: Mapped[int] = mapped_column(Integer, default=0, nullable=False)       # неизвестные файлы (не импортируются)
    unavailable: Mapped[int] = mapped_column(Integer, default=0, nullable=False)   # не удалось проверить (хранилище недоступно)
    details: Mapped[dict | None] = mapped_column(JSONType)


class StorageMaterialArchive(Base):
    """Ссылка на материал выведенного из работы хранилища, исключённая из сверки (services/material_archive.py). Партия отменяется целиком;
    info: identity — [ключ хранилища, каталог, имя] на момент архивации, previous — прежнее состояние файла, profile — выведенное хранилище."""

    __tablename__ = "storage_material_archive"

    kind: Mapped[str] = mapped_column(String(48), primary_key=True)          # recording | protocol | attachment | extra:<имя файла>
    object_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)          # предварительная проверка (или сверка), по которой составлена партия
    info: Mapped[dict] = mapped_column(JSONType, nullable=False)
    actor: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    undone_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    undone_by: Mapped[str | None] = mapped_column(String(300))


class StorageKey(Base):
    """Ключи данных для шифрования хранимых материалов. Здесь только обёртка (DEK под AES-GCM ключом, выведенным из APP_MASTER_KEY); сам ключ в базе не лежит."""

    __tablename__ = "storage_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wrapped: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class UserBackupCode(Base):
    """Резервный код входа при потере устройства: хранится только хэш, каждый код действует один раз."""

    __tablename__ = "user_backup_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ConfigBackupRun(Base):
    """История заданий резервного копирования настроек на сетевое хранилище: создание, проверка копии."""

    __tablename__ = "config_backup_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(10), default="backup", nullable=False)         # backup | verify
    trigger: Mapped[str] = mapped_column(String(10), nullable=False)                         # manual | auto
    actor: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="running", nullable=False)       # running | ok | failed
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    file_name: Mapped[str | None] = mapped_column(String(120))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str | None] = mapped_column(String(500))


class SipProfile(Base):
    """Профиль SIP-телефонии (транк к АТС или провайдеру): общий для LiveKit SIP; Asterisk/PJSIP — первый проверенный вариант, но не единственный.
    Пароль зашифрован (AES-GCM, ключ APP_MASTER_KEY) и обратно не отдаётся. Идентификаторы транков LiveKit хранятся для обновления и удаления."""

    __tablename__ = "sip_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), default="both", server_default="both", nullable=False)   # outbound | inbound | both
    host: Mapped[str] = mapped_column(String(253), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=5060, nullable=False)
    transport: Mapped[str] = mapped_column(String(8), default="udp", server_default="udp", nullable=False)       # udp | tcp | tls
    username: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    realm: Mapped[str] = mapped_column(String(253), default="", server_default="", nullable=False)             # домен/realm для входящей авторизации
    caller_id: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)           # номер, с которого звоним
    allowed_numbers: Mapped[list | None] = mapped_column(JSONType)       # шаблоны допустимых номеров назначения (префиксы)
    inbound_numbers: Mapped[list | None] = mapped_column(JSONType)       # номера, принимаемые входящим транком (пусто — любые)
    allowed_addresses: Mapped[list | None] = mapped_column(JSONType)     # адреса/подсети АТС, с которых принимаются входящие (IP allowlist)
    codecs: Mapped[list | None] = mapped_column(JSONType)                # допустимые кодеки; пусто — по умолчанию LiveKit
    media_encryption: Mapped[str] = mapped_column(String(10), default="disable", server_default="disable", nullable=False)   # disable | allow | require
    ring_timeout_s: Mapped[int] = mapped_column(Integer, default=45, server_default="45", nullable=False)
    lk_outbound_trunk_id: Mapped[str | None] = mapped_column(String(100))
    lk_inbound_trunk_id: Mapped[str | None] = mapped_column(String(100))
    last_check: Mapped[dict | None] = mapped_column(JSONType)            # итог последней проверки настроек/тестового вызова (без секретов)
    last_check_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ApiClient(Base):
    """Сервисная учётная запись публичного API (интеграция): права (scopes), область комнат и сетевые ограничения. Ключи — отдельно (ApiKey)."""

    __tablename__ = "api_clients"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    scopes: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    rooms: Mapped[list | None] = mapped_column(JSONType)         # None — все комнаты; иначе список id комнат (UUID строкой): переименование адреса комнаты доступ не меняет
    ip_allowlist: Mapped[list | None] = mapped_column(JSONType)  # None/пусто — без ограничения; иначе адреса и сети CIDR
    created_by: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    keys: Mapped[list["ApiKey"]] = relationship(back_populates="client", cascade="all, delete-orphan", lazy="selectin")


class ApiKey(Base):
    """Ключ публичного API. Секрет показывается один раз; в базе — только SHA-256 секрета и открытый идентификатор ключа."""

    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_clients.id", ondelete="CASCADE"), index=True, nullable=False)
    key_id: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)      # открытая часть: pgk_<key_id>_<секрет>
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120))
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # None — бессрочно; при ротации у старого ключа — конец «окна совместимости»
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_used_ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    client: Mapped[ApiClient] = relationship(back_populates="keys", lazy="joined")


class ApiRequestLog(Base):
    """Журнал обращений к публичному API (без заголовков и тел запросов). Пишется пачками в фоне, а не на каждый запрос."""

    __tablename__ = "api_request_log"
    __table_args__ = (Index("ix_api_request_log_client_at", "client_id", "at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    key_id: Mapped[str | None] = mapped_column(String(16))
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    path: Mapped[str] = mapped_column(String(200), nullable=False)    # шаблон маршрута, без идентификаторов
    status: Mapped[int] = mapped_column(Integer, nullable=False)
    ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(40))
    error_code: Mapped[str | None] = mapped_column(String(60))


class WebhookEndpoint(Base):
    """Подписка на события публичного API: адрес получателя, события, область комнат и секрет подписи (хранится зашифрованным)."""

    __tablename__ = "webhook_endpoints"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="active", server_default="active", nullable=False)     # active | degraded | disabled
    events: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)       # пусто — все события
    rooms: Mapped[list | None] = mapped_column(JSONType)                                # None — все комнаты; иначе id комнат (UUID строкой)
    secret_enc: Mapped[str | None] = mapped_column(Text)
    previous_secret_enc: Mapped[str | None] = mapped_column(Text)                       # прежний секрет действует до previous_until (подписываем обоими)
    previous_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_failure_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(300))
    disabled_reason: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class WebhookDelivery(Base):
    """Одна доставка события одному получателю: очередь с повторами (экспоненциальная задержка) и история попыток."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), index=True, nullable=False)
    event_id: Mapped[str] = mapped_column(String(40), nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)   # pending | delivered | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    manual_retries: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    last_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String(300))
    attempt_log: Mapped[list | None] = mapped_column(JSONType)       # последние попытки: [{at, status, ms, error}]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ApiJob(Base):
    """Долгая операция публичного API (формирование протокола, резюме, карты): queued → processing → completed | failed | cancelled."""

    __tablename__ = "api_jobs"
    __table_args__ = (Index("ix_api_jobs_client_created", "client_id", "created_at"), Index("ix_api_jobs_status_created", "status", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_clients.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)                  # protocol | summary | map
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="queued", nullable=False)
    params: Mapped[dict | None] = mapped_column(JSONType)
    result: Mapped[dict | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ApiIdempotency(Base):
    """Ключи идемпотентности (`Idempotency-Key`): повтор того же запроса возвращает прежний ответ, а не создаёт дубль."""

    __tablename__ = "api_idempotency"
    __table_args__ = (UniqueConstraint("client_id", "key", name="uq_api_idempotency_client_key"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_clients.id", ondelete="CASCADE"), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(12), default="in_progress", nullable=False)     # in_progress | done
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)


class LegalDocument(Base):
    """Документ организации (политика ПДн, согласие, соглашение, правила): черновик и опубликованная редакция. Текст и необходимость согласия определяет организация."""

    __tablename__ = "legal_documents"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    draft_md: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    content_md: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)       # опубликованный текст
    published_title: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)  # номер действующей редакции; 0 — не публиковался
    published: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    require_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(300))


class LegalRevision(Base):
    """Опубликованная редакция документа — остаётся навсегда: видно, какой текст действовал ранее."""

    __tablename__ = "legal_revisions"
    __table_args__ = (Index("ix_legal_revisions_kind_version", "kind", "version"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    published_by: Mapped[str | None] = mapped_column(String(300))
    unpublished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class LegalConsent(Base):
    """Подтверждение документа: кто (пользователь или гость), какая версия, когда. Посещение сайта согласием не считается."""

    __tablename__ = "legal_consents"
    __table_args__ = (Index("ix_legal_consents_subject", "subject_type", "subject_id", "kind"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type: Mapped[str] = mapped_column(String(8), nullable=False)          # user | guest
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_name: Mapped[str | None] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


class SipCall(Base):
    """Журнал телефонных вызовов (SIP): дата, направление, комната, инициатор, номер (по политике маскирования), длительность, результат и технический идентификатор.
    Хранит только то, что видит приложение: входящий вызов, отклонённый до попадания в LiveKit (АТС, правила, адрес не в списке), здесь не появится."""

    __tablename__ = "sip_calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)                    # out | in | test
    room_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    room_name: Mapped[str | None] = mapped_column(String(200))
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    guest_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)                 # телефонный участник встречи (для закрытия записи)
    initiator: Mapped[str | None] = mapped_column(String(200))
    initiator_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    number: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)   # уже с учётом маскирования
    profile_name: Mapped[str | None] = mapped_column(String(120))
    result: Mapped[str] = mapped_column(String(12), default="dialing", server_default="dialing", nullable=False)   # dialing | answered | failed | denied
    sip_status: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(300))
    tech_id: Mapped[str | None] = mapped_column(String(160))                             # идентификатор участника LiveKit (identity)
    answered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_s: Mapped[int | None] = mapped_column(Integer)
    end_reason: Mapped[str | None] = mapped_column(String(20))                           # hangup | remote | meeting_end | limit | lost


# Встреча для проверки доступа и частых запросов (чат, стенограмма, вход, выход, подписка на события): комната с ACL и руководителями — одним запросом
# вместо трёх, список участников не загружается (их бывают сотни, а обращается каждый; обращение к нему при такой загрузке — ошибка, а не скрытый запрос).
_MEETING_ROOM = (raiseload(Meeting.participants), joinedload(Meeting.room).joinedload(Room.acl), joinedload(Meeting.room).joinedload(Room.moderators),
                 joinedload(Meeting.room).joinedload(Room.group_managers))
# запреты и списки группы нужны только правилу входа (acl_allows) — на частых путях их не грузим; кому нужно правило — MEETING_ACL
MEETING_LITE = (*_MEETING_ROOM, joinedload(Meeting.room).raiseload(Room.deny), joinedload(Meeting.room).raiseload(Room.group_access))
MEETING_ACL = (*_MEETING_ROOM, joinedload(Meeting.room).selectinload(Room.deny), joinedload(Meeting.room).selectinload(Room.group_access))


class CalendarLink(Base):
    """Согласие сотрудника на показ и ведение его календаря Outlook в Peregovorka. Без этой записи сервер календарь сотрудника не читает и не изменяет,
    даже если серверная учётная запись имеет такую возможность. Пароля и токенов здесь нет: доступ к ящику даёт серверное подключение администратора."""

    __tablename__ = "calendar_links"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)        # ящик, который сотрудник подтвердил как свой (адрес из каталога на момент согласия)
    consented_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(300))


class CalendarCreateRequest(Base):
    """Ключ операции календаря и подтверждение Exchange переживают перезапуск и очистку Redis."""

    __tablename__ = "calendar_create_requests"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(70), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(12), nullable=False)  # sending | uncertain | done
    data: Mapped[dict] = mapped_column(JSONType, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(700))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class RestoreJob(Base):
    """Сканирование хранилищ и восстановление материалов встреч после переноса (Администрирование → Хранилища → «Восстановление материалов»).
    `kind=scan` — поиск паспортов и каталогов с материалами; `kind=restore` — применение выбранного результата сканирования (повторный запуск безопасен: уже восстановленное пропускается)."""

    __tablename__ = "restore_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)                  # scan | restore
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)                      # для restore — сканирование, по которому идёт восстановление
    status: Mapped[str] = mapped_column(String(12), default="running", nullable=False)    # running | done | cancelled | failed
    params: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    progress: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    result: Mapped[dict | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(String(500))
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    started_by_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)



class Broadcast(Base):
    """Один прямой эфир комнаты: процесс Egress (MP4 + HLS + RTMP), каталог HLS, состояние. Строка остаётся как история; каталог HLS удаляется уборщиком."""

    __tablename__ = "broadcasts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False)
    # starting — Egress запущен, плейлист ещё не готов; live — идёт; ending — остановлен, дописывается; ended — завершён; failed — не удался или Egress пропал
    status: Mapped[str] = mapped_column(String(10), default="starting", server_default="starting", nullable=False, index=True)
    egress_id: Mapped[str | None] = mapped_column(String(64), index=True)
    hls_dir: Mapped[str | None] = mapped_column(String(40))                      # каталог HLS в томе /live/b/<hls_dir>; пусто — собственный HLS не нужен
    quality: Mapped[str] = mapped_column(String(8), default="720p", server_default="720p", nullable=False)
    started_by: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    live_at: Mapped[datetime | None] = mapped_column(UTCDateTime)                # когда появился плейлист (эфир виден зрителям)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String(300))
    peak_viewers: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    hls_cleaned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Ссылка и параметры ЭТОГО эфира (снимок настроек комнаты при запуске; дальнейшие изменения комнаты их не трогают). Ссылка /live/<view_token> показывает эфир,
    # пока он идёт, и его запись после окончания — до access_until, если запись разрешена и доступ не закрыт досрочно.
    view_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    replay: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    download: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    link_days: Mapped[int] = mapped_column(Integer, default=5, server_default="5", nullable=False)
    access_until: Mapped[datetime | None] = mapped_column(UTCDateTime)          # конец доступа к записи по ссылке: фактическое окончание эфира + link_days
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)            # доступ закрыт досрочно (владелец или администратор)
    recording_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)                # запись этого эфира (recordings.id); сама запись живёт по общей политике хранения
    diag_summary: Mapped[dict | None] = mapped_column(JSONType)                     # итог диагностики эфира (для истории и сравнения): остаётся и после удаления показателей по сроку


class LiveDiagEvent(Base):
    """Журнал эфира: что случилось, когда, в каком компоненте, и показатели в этот момент (`details.snapshot`). Без секретов, адресов с ключами и содержимого разговоров."""

    __tablename__ = "live_diag_events"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    broadcast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("broadcasts.id", ondelete="CASCADE"), index=True, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True, nullable=False)
    component: Mapped[str] = mapped_column(String(16), nullable=False)          # server | livekit | egress | hls | rtmp | delivery | viewer | source | broadcast | …
    level: Mapped[str] = mapped_column(String(8), default="info", nullable=False)         # info | warn | error
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    message: Mapped[str] = mapped_column(String(400), nullable=False)
    cause: Mapped[str | None] = mapped_column(String(400))
    cause_kind: Mapped[str | None] = mapped_column(String(10))                  # confirmed — подтверждено показателями; assumed — предположение; unknown — данных недостаточно
    details: Mapped[dict | None] = mapped_column(JSONType)


class LiveDiagSample(Base):
    """Показатели эфира раз в 15 с: для графиков, сравнения и отчёта. Хранение ограничено сроком и числом строк (services/live_diag.py)."""

    __tablename__ = "live_diag_samples"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    broadcast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("broadcasts.id", ondelete="CASCADE"), index=True, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    data: Mapped[dict] = mapped_column(JSONType, nullable=False)


class LiveViewer(Base):
    """Зритель собственной страницы эфира (/live/<токен>): имя (обязательно), почта и согласие на материалы (необязательно). Не пользователь и не участник LiveKit."""

    __tablename__ = "live_viewers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    broadcast_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("broadcasts.id", ondelete="SET NULL"), index=True)   # эфир, который зритель смотрел последним
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254))
    materials_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class LiveQuestion(Base):
    """Вопрос зрителя к идущему эфиру: привязан к эфиру (удаляется вместе с ним и встречей по срокам хранения). new — новый, done — обработан, hidden — скрыт ведущим."""

    __tablename__ = "live_questions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    broadcast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("broadcasts.id", ondelete="CASCADE"), index=True, nullable=False)
    viewer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("live_viewers.id", ondelete="SET NULL"), index=True)
    author_name: Mapped[str] = mapped_column(String(120), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(8), default="new", server_default="new", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    handled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    handled_by: Mapped[str | None] = mapped_column(String(200))
    seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)               # ведущий открыл ленту с этим вопросом — зритель видит «Получен ведущим»


class LiveDestination(Base):
    """Внешняя площадка прямого эфира комнаты (RTMP/RTMPS): адрес сервера и ключ потока. Ключ хранится зашифрованным и наружу не отдаётся."""

    __tablename__ = "live_destinations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(10), nullable=False)               # rutube | vk | youtube | twitch | custom
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    server_url: Mapped[str] = mapped_column(String(400), nullable=False)             # rtmp(s)://хост[:порт]/приложение — без ключа
    key_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    channel: Mapped[str | None] = mapped_column(String(160))                         # название канала на площадке (для списка)
    watch_url: Mapped[str | None] = mapped_column(String(400))                       # ссылка зрителя на самой площадке
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="idle", server_default="idle", nullable=False)   # idle | connecting | live | failed | finished
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime)                 # когда площадка последний раз приняла поток
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class CdnNode(Base):
    """Узел CDN Peregovorka: отдельный сервер с nginx, который кеширует и раздаёт HLS эфиров зрителям. Подключается по SSH из администрирования
    (или ставится скриптом вручную); дальше основной сервер управляет им только ключом pgcdn (принудительная команда pgcdn-ctl).
    Секреты (ключ управления, токен статистики, ключ доступа к источнику) — зашифрованы SecretBox с привязкой к строке."""

    __tablename__ = "cdn_nodes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    public_name: Mapped[str] = mapped_column(String(253), unique=True, nullable=False)      # имя для зрителей: https://<public_name>/hls/…
    region: Mapped[str | None] = mapped_column(String(60))
    weight: Mapped[int] = mapped_column(Integer, default=100, server_default="100", nullable=False)     # доля зрителей относительно других узлов
    capacity: Mapped[int | None] = mapped_column(Integer)                                # зрителей, на которых рассчитан узел (оценка по проверке сервера)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    state: Mapped[str] = mapped_column(String(12), default="new", server_default="new", nullable=False)   # new | checked | installing | ready | error | removing
    ssh_host: Mapped[str] = mapped_column(String(253), nullable=False)
    ssh_port: Mapped[int] = mapped_column(Integer, default=22, server_default="22", nullable=False)
    ssh_user: Mapped[str] = mapped_column(String(64), nullable=False)                    # учётная запись первоначальной установки (для сведения)
    host_key: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)   # открытый ключ сервера SSH, подтверждённый администратором
    host_fp: Mapped[str] = mapped_column(String(80), default="", server_default="", nullable=False)
    mgmt_key_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    api_token_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    pull_key_enc: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    tls_mode: Mapped[str] = mapped_column(String(12), default="acme", server_default="acme", nullable=False)   # acme | files | selfsigned
    acme_email: Mapped[str | None] = mapped_column(String(200))
    facts: Mapped[dict | None] = mapped_column(JSONType)                 # сведения о сервере из предварительной проверки
    assessment: Mapped[dict | None] = mapped_column(JSONType)            # оценка пригодности: зрителей, ограничения, замечания
    stages: Mapped[list | None] = mapped_column(JSONType)                # этапы последней установки/проверки
    diag: Mapped[str | None] = mapped_column(Text)                       # журнал последней операции (без секретов)
    last_error: Mapped[str | None] = mapped_column(String(500))
    health: Mapped[str] = mapped_column(String(8), default="unknown", server_default="unknown", nullable=False)   # unknown | up | down
    fails: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    oks: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_check_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    stats: Mapped[dict | None] = mapped_column(JSONType)                 # последние показатели узла (с расчётом скоростей)
    version: Mapped[str | None] = mapped_column(String(20))
    generation: Mapped[str | None] = mapped_column(String(16))           # поколение применённых настроек (sha256 node.json, 12 знаков)
    installed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
