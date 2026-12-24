"""Глобальные настройки из админки (таблица app_settings).

Группы типизированы pydantic-моделями; секретные поля (пароль SMB, токен обезличивателя, API-ключ LLM)
хранятся зашифрованными (SecretBox, AES-256-GCM, ключ APP_MASTER_KEY) и наружу не отдаются —
только флаг «значение задано». Пустая строка в PUT очищает секрет, отсутствие поля — не меняет.
"""
from __future__ import annotations

import json
import ntpath
import posixpath
import base64
import re
import time
from typing import Any, ClassVar, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AppSetting, utcnow
from ..security.secretbox import SecretBox, SecretBoxError


class SettingsError(Exception):
    pass


class _Group(BaseModel):
    SECRETS: ClassVar[tuple[str, ...]] = ()
    model_config = {"extra": "forbid"}

    @classmethod
    def derived_fields(cls, patch: dict) -> tuple[str, ...]:
        """Поля, которые `merge_hint` вычисляет из присланных (их тоже нужно сохранить). По умолчанию таких нет."""
        return ()

    @classmethod
    def merge_hint(cls, merged: dict, patch: dict, current: dict | None = None) -> None:
        """Поправка слияния «текущие значения + patch» до проверки (для групп с выводимыми полями). По умолчанию ничего не делает."""


class _StorageTarget(_Group):
    """Куда писать файлы: локальный каталог (внутри смонтированного тома) или сетевой ресурс SMB."""

    SECRETS: ClassVar[tuple[str, ...]] = ("smb_password",)
    enabled: bool = False
    profile_id: str = ""            # профиль хранилища (services/filestore.py); пусто — старый вариант: адрес ниже, прямо в этой группе
    mode: Literal["local", "smb"] = "local"
    local_path: str = "/data/exports"
    smb_server: str = ""
    smb_share: str = ""
    smb_base_path: str = ""
    smb_username: str = ""
    smb_domain: str = ""
    smb_password: str = ""

    @field_validator("smb_server")
    @classmethod
    def _server(cls, v: str) -> str:
        host, separator, port = v.partition(":")
        if v and (
            host in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]{1,253}", host)
            or (separator and (not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535))
        ):
            raise ValueError("smb_server: укажите адрес сетевой папки с именем сервера или IP и допустимым портом")
        return v

    @field_validator("smb_share")
    @classmethod
    def _share(cls, v: str) -> str:
        if v and not re.fullmatch(r"[^\\/:*?\"<>|]{1,80}", v):
            raise ValueError("smb_share: имя ресурса без слэшей")
        return v

    @field_validator("smb_base_path")
    @classmethod
    def _base(cls, v: str) -> str:
        v = v.strip().strip("/\\")
        if ".." in re.split(r"[\\/]", v):
            raise ValueError("smb_base_path: «..» запрещено")
        return v

    @field_validator("local_path")
    @classmethod
    def _local(cls, v: str) -> str:
        v = v.strip()
        if not (posixpath.isabs(v) or ntpath.isabs(v)) or ".." in re.split(r"[\\/]", v):
            raise ValueError("local_path: абсолютный путь без «..»")
        return v.rstrip("/\\") or v

    @field_validator("profile_id")
    @classmethod
    def _profile(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.fullmatch(r"[0-9a-fA-F-]{32,36}", v):
            raise ValueError("profile_id: идентификатор хранилища")
        return v.lower()

    @model_validator(mode="after")
    def _smb_required(self):
        if self.enabled and not self.profile_id and self.mode == "smb" and not (self.smb_server and self.smb_share):
            raise ValueError("Для SMB укажите сервер и общий ресурс")
        return self


class StorageSettings(_StorageTarget):
    """Хранилище ПРОТОКОЛОВ (текст)."""

    export_transcript: bool = True
    export_summary: bool = True


class AudioStorageSettings(_StorageTarget):
    """Хранилище ЗАПИСЕЙ аудио. Если выключено — записи остаются на локальном томе приложения.
    При недоступности хранилища запись не теряется: остаётся локально и выгружается повторно."""

    local_path: str = "/data/exports/audio"
    keep_local_copy: bool = True


FORBIDDEN_EXTENSIONS = frozenset({"exe", "bat", "cmd", "com", "scr", "msi", "dll", "ps1", "vbs", "js", "jar", "sh", "html", "htm", "svg", "xhtml", "php", "lnk"})
# В чатах — только изображения (в том числе вставленные снимки экрана) и документы, не больше 3 МБ на файл: видео, звук, архивы и исполняемые файлы передают
# почтой или через файлообменник. Администратор может сузить список и предел, но не расширить. Хранилища записей и материалов встреч живут по своим правилам.
CHAT_MAX_MB = 3
CHAT_TYPES = ("png", "jpg", "jpeg", "gif", "webp", "pdf", "txt", "md", "csv", "docx", "xlsx", "pptx", "odt", "ods", "odp", "drawio")
DEFAULT_ATTACHMENT_TYPES = ",".join(CHAT_TYPES)


class ChatFilesSettings(_Group):
    """Вложения чата. Файлы лежат в выбранном хранилище (подпапка Chat/files) или, если оно не выбрано, на локальном диске приложения;
    в базе — только метаданные. Исполняемые и «активные» типы (exe, js, html, svg …) запрещены всегда."""

    enabled: bool = True
    profile_id: str = ""
    max_size_mb: int = Field(default=CHAT_MAX_MB, ge=1, le=CHAT_MAX_MB)
    max_files_per_message: int = Field(default=5, ge=1, le=20)
    allowed_extensions: str = DEFAULT_ATTACHMENT_TYPES   # через запятую, без точек

    @field_validator("max_size_mb", mode="before")
    @classmethod
    def _cap(cls, v):
        try:
            return max(1, min(int(v), CHAT_MAX_MB))       # сохранённое до 0.64 значение (по умолчанию было 25 МБ) приводится к пределу, а не ломает настройки
        except (TypeError, ValueError):
            return CHAT_MAX_MB

    @field_validator("profile_id")
    @classmethod
    def _profile(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.fullmatch(r"[0-9a-fA-F-]{32,36}", v):
            raise ValueError("profile_id: идентификатор хранилища")
        return v.lower()

    @field_validator("allowed_extensions")
    @classmethod
    def _ext(cls, v: str) -> str:
        items = [e.strip().lower().lstrip(".") for e in re.split(r"[,\s;]+", v or "") if e.strip()]
        for e in items:
            if not re.fullmatch(r"[a-z0-9]{1,10}", e):
                raise ValueError(f"allowed_extensions: «{e}» — расширение латиницей и цифрами")
        bad = sorted(set(items) & FORBIDDEN_EXTENSIONS)
        if bad:
            raise ValueError("Эти типы запрещены по соображениям безопасности: " + ", ".join(bad))
        return ",".join(e for e in dict.fromkeys(items) if e in CHAT_TYPES)     # видео, звук, архивы и прочее в чатах не разрешаются (прежние значения отбрасываются)

    def extensions(self) -> set[str]:
        return {e for e in self.allowed_extensions.split(",") if e in CHAT_TYPES}


class AnonymizerSettings(_Group):
    """Обезличивание материалов встреч перед отправкой в языковую модель — встроенная подсистема на Python (app/privacy), работает на этом сервере,
    текст никуда не отправляет. Пароли, токены и ключи маскируются ВСЕГДА, независимо от этих настроек (app/privacy/guard.py)."""

    enabled: bool = True                     # руководители комнат могут включить обезличивание в своей комнате
    required: bool = False                   # обязательно для всех комнат: комната не может его выключить
    default_profile: Literal["basic", "strict", "custom"] = "basic"
    allowed_profiles: list[Literal["basic", "strict", "custom"]] = Field(default_factory=lambda: ["basic", "strict", "custom"])
    # «Настраиваемый» профиль: действие по категории (keep — оставить, mask — метка «[телефон]», pseudonym — согласованное обозначение «[сервер 2]»)
    custom_actions: dict[str, Literal["keep", "mask", "pseudonym"]] = Field(default_factory=dict)
    custom_person_format: Literal["short", "role"] = "short"       # «Иван И.» | «Участник 2»
    custom_org_scope: Literal["legal", "all"] = "legal"             # организации: только с правовой формой и из словаря | все, найденные в тексте
    terms: list[dict] = Field(default_factory=list)                 # словарь: [{term, category, replacement}] — клиенты, проекты, внутренние системы, свои термины
    exceptions: list[str] = Field(default_factory=list)             # никогда не заменять (кроме секретов): своя компания, общеизвестные названия
    internal_domains: list[str] = Field(default_factory=list)       # внутренние домены: адреса и имена серверов в них заменяются (*.local, *.corp — всегда)
    lab_max_mb: int = Field(default=20, ge=1, le=100)               # лаборатория: наибольший размер загружаемого файла
    lab_max_chars: int = Field(default=300_000, ge=1000, le=2_000_000)   # лаборатория: наибольший объём текста для одной проверки

    @field_validator("custom_actions")
    @classmethod
    def _actions(cls, v: dict) -> dict:
        from ..privacy.engine import CATEGORIES  # noqa: PLC0415

        bad = [k for k in v if k not in CATEGORIES or k == "secret"]
        if bad:
            raise ValueError("Неизвестные категории: " + ", ".join(bad))
        return v

    @field_validator("terms")
    @classmethod
    def _terms(cls, v: list) -> list:
        cats = {"project", "organization", "custom", "host", "person", "location"}
        out = []
        for i, t in enumerate(v):
            if not isinstance(t, dict) or not str(t.get("term") or "").strip():
                raise ValueError(f"Словарь, строка {i + 1}: нужен термин")
            term, cat, rep = str(t["term"]).strip(), str(t.get("category") or "custom"), str(t.get("replacement") or "").strip()
            if cat not in cats or len(term) > 200 or len(rep) > 100:
                raise ValueError(f"Словарь, строка {i + 1}: категория из {', '.join(sorted(cats))}, термин до 200 знаков, замена до 100")
            if term.startswith("re:"):
                try:
                    re.compile(term[3:])
                except re.error as exc:
                    raise ValueError(f"Словарь, строка {i + 1}: шаблон «re:» с ошибкой ({exc})") from None
            out.append({"term": term, "category": cat, "replacement": rep})
        if len(out) > 5000:
            raise ValueError("Словарь: не больше 5000 терминов")
        return out

    @field_validator("exceptions", "internal_domains")
    @classmethod
    def _lines(cls, v: list) -> list:
        items = [str(x).strip() for x in v if str(x).strip()]
        if len(items) > 5000 or any(len(x) > 200 for x in items):
            raise ValueError("Не больше 5000 строк, каждая до 200 знаков")
        return list(dict.fromkeys(items))

    @model_validator(mode="after")
    def _profiles(self):
        if not self.allowed_profiles:
            raise ValueError("Разрешите хотя бы один профиль")
        if self.default_profile not in self.allowed_profiles:
            raise ValueError("Профиль по умолчанию должен быть среди разрешённых")
        return self


def merge_secret_headers(old: dict, new: dict) -> dict[str, str]:
    """Секретные заголовки: значение None — оставить прежнее (клиент его не знает), имени нет в новом списке — заголовок удаляется."""
    res: dict[str, str] = {}
    for k, v in (new or {}).items():
        k = _header_name(k)
        val = old.get(k) if v is None else _header_value(str(v))
        if val:
            res[k] = val
    return res


# Предельная длина ответа ПО УМОЛЧАНИЮ для задач (глобально, «Языковая модель → Параметры генерации»). Это запрошенный предел, а не гарантия: модель может
# поддерживать меньше — тогда фактический предел и причина видны в диагностике задания. Пустое значение в настройках = значение по умолчанию.
DEFAULT_MAX_SUMMARY = 40_000
DEFAULT_MAX_PROTOCOL = 60_000
DEFAULT_MAX_MAP = 60_000
TASK_LIMIT_DEFAULTS = {"protocol": DEFAULT_MAX_PROTOCOL, "summary": DEFAULT_MAX_SUMMARY, "map": DEFAULT_MAX_MAP}
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
_FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "content-type"}


def _header_name(name: str) -> str:
    name = str(name).strip()
    if not _HEADER_NAME.match(name):
        raise ValueError("Имя заголовка: латиница, цифры и «-», до 64 знаков")
    if name.lower() in _FORBIDDEN_HEADERS:
        raise ValueError(f"Заголовок {name} задавать нельзя")
    return name


def _header_value(value: str) -> str:
    value = str(value).strip()
    if len(value) > 2000 or re.search(r"[\r\n\x00]", value):
        raise ValueError("Значение заголовка: одна строка до 2000 знаков")
    return value


class LlmSettings(_Group):
    """Языковая модель по API (внешняя или развёрнутая внутри организации): адрес, модель, токен. Пароли и ключи в запросы не попадают никогда;
    персональные данные — по настройке обезличивания комнаты."""

    SECRETS: ClassVar[tuple[str, ...]] = ("api_key", "secret_headers")
    enabled: bool = False
    # Режим: external — модель по API (внешний сервис или сервер внутри организации) по полям ниже; off — выключена.
    # None (настройки до 0.5.0): external, если включена (enabled), иначе off. Прежний «local» (встроенная Qwen, удалена в 0.56.0) переводит миграция 0056.
    provider: Literal["external", "off"] | None = None
    # Модель для КРАТКОГО РЕЗЮМЕ: same — такая же, как для протокола; external — своё подключение; off — резюме не формируются.
    summary_provider: Literal["same", "external", "off"] = "same"
    # Модель для КАРТЫ РАЗГОВОРА (отдельное назначение): same — как для протокола; external — своё подключение; off — карты не формируются.
    map_provider: Literal["same", "external", "off"] = "same"
    # Какое ВНЕШНЕЕ подключение использует каждая задача (когда для неё выбран режим «внешняя»): идентификатор профиля из «Внешние API» ("main" — прежние общие настройки).
    # Пусто — профиль по умолчанию (как в прежних версиях); у задач «как протокол» — профиль протокола.
    protocol_profile: str | None = None
    summary_profile: str | None = None
    map_profile: str | None = None
    # Потолок длины ответа ПО ЗАДАЧЕ (системный): итоговый предел = min(потолок задачи, предел подключения, свободное окно контекста). Пусто — без потолка задачи.
    limit_protocol: int | None = Field(default=DEFAULT_MAX_PROTOCOL, ge=64, le=200000)
    limit_summary: int | None = Field(default=DEFAULT_MAX_SUMMARY, ge=64, le=200000)
    limit_map: int | None = Field(default=DEFAULT_MAX_MAP, ge=64, le=200000)
    max_tokens_map: int | None = Field(default=None, ge=64, le=200000)
    # Что делать, если выбранная для комнаты/встречи модель недоступна (профиль удалён, локальная модель не загружена):
    # system — использовать системную модель по умолчанию (с пометкой); unavailable — оставить состояние «модель недоступна».
    on_missing: Literal["system", "unavailable"] = "system"
    # Тип API: openai — OpenAI; anthropic — Anthropic Messages; openai_compatible — шлюз с OpenAI-совместимым /chat/completions
    # (указывается base_url); custom — «свой» OpenAI-подобный сервис: любой адрес, дополнительные заголовки, возможности включаются вручную.
    type: Literal["openai", "anthropic", "openai_compatible", "custom"] = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    # Максимальная длина ответа раздельно: для резюме достаточно ~2 000 токенов, для часового протокола нужно больше. Пусто — значение по умолчанию.
    # Прежняя единая настройка max_tokens (4 000) для протокола больше не используется, если не менялась вручную.
    max_tokens: int = Field(default=4000, ge=64, le=64000)
    max_tokens_summary: int | None = Field(default=None, ge=64, le=200000)
    max_tokens_protocol: int | None = Field(default=None, ge=64, le=200000)
    # Окно контекста модели (вход + ответ) в токенах; 0 — неизвестно. Если задано, длина ответа ограничивается им.
    context_window: int = Field(default=0, ge=0, le=4_000_000)
    temperature: float = Field(default=0.0, ge=0, le=2)     # для протоколов и резюме — 0 (воспроизводимый, не «творческий» ответ)
    timeout: int = Field(default=180, ge=5, le=1800)
    stream_response: bool = True      # ответ потоком (SSE): время ожидания считается между кусками, длинный документ не обрывается шлюзом; провайдер без потока — обычный ответ автоматически
    # Рассуждения модели («thinking»): для протокола по готовой стенограмме они не нужны, а тратят тот же лимит ответа, время (на длинной встрече 268 с против 40 с) и деньги.
    # off — по умолчанию отключаем (шлюзу уходит reasoning.effort=none; не принял параметр — запрос повторяется без него); auto — не трогаем, но если лимит ушёл на рассуждения (текста нет),
    # отключаем их на время документа; model — никогда не передавать параметр. Параметр шлют только OpenAI-совместимые шлюзы и «свой» сервис.
    reasoning: Literal["off", "auto", "model"] = "off"
    # Возможности провайдера: параметр передаётся, только если провайдер его принимает (часть API отвергает temperature или даёт узкий диапазон).
    send_temperature: bool = True
    supports_system: bool = True        # отдельное системное сообщение; иначе инструкция вставляется в начало сообщения пользователя
    supports_streaming: bool = False    # справочно: сервис ответы по частям пока не использует
    supports_json: bool = True          # режим JSON-схемы (response_format); нужен структурному извлечению внешней модели
    extra_headers: dict[str, str] = Field(default_factory=dict)       # дополнительные заголовки запроса (не секретные значения)
    secret_header_names: list[str] = Field(default_factory=list)      # имена заголовков с секретными значениями (сами значения — в secret_headers)
    secret_headers: str = ""            # JSON {имя: значение}: секретные заголовки, шифруются, наружу не отдаются
    use_corporate_ca: bool = True
    allow_http: bool = False
    routing_provider: str = ""  # для шлюзов вида LLM-шлюз: provider.only

    @field_validator("limit_protocol", "limit_summary", "limit_map", mode="before")
    @classmethod
    def _task_limit(cls, v, info):
        # настройки, сохранённые до 0.46.0, хранят здесь null («не задано»): это значение по умолчанию, а не «без потолка»; заданное администратором число не меняется
        return TASK_LIMIT_DEFAULTS[info.field_name.removeprefix("limit_")] if v in (None, "") else v

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https?://[^\s/]+", v):
            raise ValueError("base_url: http(s)://хост[:порт][/путь]")
        return v.rstrip("/")

    @classmethod
    def derived_fields(cls, patch: dict) -> tuple[str, ...]:
        return ("secret_header_names",) if patch.get("secret_headers") is not None else ()

    @field_validator("extra_headers")
    @classmethod
    def _headers(cls, v: dict[str, str]) -> dict[str, str]:
        return {_header_name(k): _header_value(x) for k, x in v.items()}

    @field_validator("secret_header_names")
    @classmethod
    def _secret_names(cls, v: list[str]) -> list[str]:
        out = []
        for n in v:
            n = _header_name(n)
            if n.lower() not in {x.lower() for x in out}:
                out.append(n)
        return out

    def secret_header_map(self) -> dict[str, str]:
        try:
            d = json.loads(self.secret_headers) if self.secret_headers else {}
        except ValueError:
            return {}
        return {str(k): str(x) for k, x in d.items()} if isinstance(d, dict) else {}

    def all_headers(self) -> dict[str, str]:
        """Дополнительные заголовки запроса: обычные + секретные (только для серверного использования)."""
        return {**self.extra_headers, **self.secret_header_map()}

    def output_limit(self, purpose: str = "protocol") -> tuple[int, str]:
        """(токены, примечание) — длина ответа, которая реально уйдёт в запрос: настройка задачи, не больше окна контекста."""
        summary = purpose == "summary"
        want = self.max_tokens_summary if summary else (self.max_tokens_map if purpose == "map" else self.max_tokens_protocol)
        if want is None:
            want = DEFAULT_MAX_SUMMARY if summary else (DEFAULT_MAX_MAP if purpose == "map" else (self.max_tokens if self.max_tokens != 4000 else DEFAULT_MAX_PROTOCOL))
        if self.context_window:
            cap = max(256, self.context_window - 2048) if self.context_window > 4096 else max(64, self.context_window // 2)
            if want > cap:
                return cap, f"ограничено окном контекста модели ({self.context_window} токенов)"
        return want, ""

    @classmethod
    def merge_hint(cls, merged: dict, patch: dict, current: dict | None = None) -> None:
        # секретные заголовки приходят как JSON {имя: значение|null}: null — оставить прежнее значение, отсутствие имени — удалить
        if "secret_headers" in patch and patch["secret_headers"] is not None:
            old = {}
            try:
                old = json.loads((current or {}).get("secret_headers") or "{}")
            except ValueError:
                pass
            try:
                new = json.loads(patch["secret_headers"] or "{}") if isinstance(patch["secret_headers"], str) else dict(patch["secret_headers"])
            except ValueError:
                raise ValueError("secret_headers: ожидается JSON-объект {имя: значение}") from None
            res = merge_secret_headers(old, new)
            merged["secret_headers"] = json.dumps(res, ensure_ascii=False) if res else ""
            merged["secret_header_names"] = sorted(res, key=str.lower)
        # клиент прежней версии меняет только флаг «включена» — режим выводится из него заново, а не берётся из ранее выведенного значения
        if "enabled" in patch and "provider" not in patch:
            merged["provider"] = None

    @property
    def effective_provider(self) -> str:
        return self.provider or ("external" if self.enabled else "off")

    @model_validator(mode="after")
    def _check(self):
        # режим — единственный источник правды; флаг enabled выводится из него (старые настройки без режима: включена → внешняя, иначе выключена)
        if self.provider is None:
            self.provider = "external" if self.enabled else "off"
        self.enabled = self.provider != "off"
        if self.provider == "off":
            return self                      # поля подключения не обязательны
        if any((self.protocol_profile, self.summary_profile, self.map_profile)) and not self.model:
            return self                      # подключение выбрано в «Назначениях» (отдельный профиль): прежние общие поля подключения заполнять не нужно
        if self.enabled or self.provider == "external":
            if not self.model:
                raise ValueError("Укажите модель")
            if self.type == "openai_compatible" and not self.base_url:
                raise ValueError("Для OpenAI-совместимого API укажите base_url")
            if self.base_url.startswith("http://") and not self.allow_http:
                raise ValueError("Разрешён только https:// (http — лишь при явном «allow_http»)")
        return self


class JournalSettings(_StorageTarget):
    """Журнал событий (входы, подключения, ошибки устройств и сети, действия). Хранится `retention_days` дней и очищается автоматически.
    `enabled` + `mode`/путь — ДУБЛИРОВАНИЕ во внешнее хранилище (каталог или SMB): так журнал не занимает место на сервере.
    `keep_local=False` — в базе сервера события не хранятся вовсе (смотреть можно только во внешних файлах); оба выключены — журнал не ведётся."""

    local_path: str = "/data/exports/logs"
    retention_days: int = Field(default=30, ge=1, le=3650)
    audit_retention_days: int = Field(default=0, ge=0, le=36500)   # журнал аудита: 0 — не удалять никогда (по умолчанию), иначе записи старше срока удаляются
    keep_local: bool = True
    min_level: Literal["debug", "info", "warn", "error"] = "info"
    external_flush_seconds: int = Field(default=60, ge=5, le=3600)


DEFAULT_PROTOCOL_INSTRUCTION = (
    "Сформировать официальный протокол совещания. Выделить тему, участников, обсуждавшиеся вопросы, принятые решения, "
    "поручения, ответственных и сроки. Не придумывать отсутствующие сведения."
)
DEFAULT_SUMMARY_INSTRUCTION = (
    "Кратко (не более 10 строк) изложить суть встречи: о чём говорили, ключевые решения и поручения. Не придумывать отсутствующие сведения."
)


class ProtocolSettings(_Group):
    instructions: str = Field(default=DEFAULT_PROTOCOL_INSTRUCTION, max_length=20000)
    summary_instructions: str = Field(default=DEFAULT_SUMMARY_INSTRUCTION, max_length=20000)
    auto_generate: bool = False
    auto_summary: bool = False
    # Как модель формирует протокол и резюме: free — по инструкции пользователя, ответ — Markdown; structured — узкие запросы,
    # JSON по схеме, таблицы и оформление собирает система (один и тот же документ у любой модели).
    external_mode: Literal["free", "structured"] = "free"
    auto_map: bool = False          # формировать «Карту разговора» после каждой встречи (по умолчанию выключено: карта тратит время и процессор); комната может переопределить
    max_input_chars: int = Field(default=60000, ge=2000, le=1_000_000)
    job_limit_s: int = Field(default=600, ge=60, le=7200)         # жёсткий предел одного задания (протокол, резюме): по истечении запросы отменяются, документ не выдаётся за готовый


class ScreenSettings(_Group):
    """Профиль демонстрации экрана по умолчанию для всех комнат."""

    profile: Literal["sharp", "balanced", "motion", "eco"] = "sharp"  # sharp: текст/слайды; motion: видео/анимация; eco: «Экономный 720p» (1280×720, 10 к/с)
    eco_bitrate_kbps: int = Field(default=800, ge=500, le=900)         # цель битрейта профиля «Экономный 720p», кбит/с
    share_audio: bool = False
    one_sharer_at_a_time: bool = False


# Модели распознавания, снятые с вооружения: сохранённый ранее выбор молча заменяется штатной моделью (пустой выбор = модель по умолчанию).
RETIRED_ASR_MODELS = frozenset({"gigaam-v3-e2e-rnnt-q5_k_m"})


class AsrModelSettings(_Group):
    """Какая модель распознавания активна. Пусто — модель по умолчанию из .env (ASR_MODEL_ID). Список моделей ведёт сам ASR (каталог)."""

    active_model: str = ""
    # Параметры VAD (деление речи на реплики). Пусто — значение из .env (ASR_VAD_*). Применяются к НОВЫМ трекам без перезапуска ASR.
    vad_threshold: float | None = Field(default=None, gt=0, lt=1)
    vad_end_silence_ms: int | None = Field(default=None, ge=100, le=5000)
    vad_min_speech_ms: int | None = Field(default=None, ge=32, le=5000)
    vad_pad_ms: int | None = Field(default=None, ge=0, le=1000)
    vad_max_segment_seconds: float | None = Field(default=None, ge=3.0, le=25.0)

    @field_validator("active_model")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip().lower()
        if v and not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", v):
            raise ValueError("active_model: идентификатор модели из каталога (латиница, цифры, . _ -)")
        return v


class GeneralSettings(_Group):
    timezone: str = "UTC"  # для имён папок протоколов и подписей времени
    post_meeting_access_minutes: int = Field(default=120, ge=1, le=1440)  # сколько участник, оставшийся на странице завершённой встречи, сохраняет доступ
    # Общие сроки хранения материалов встреч (комнаты наследуют их, если у комнаты не задан свой срок). None — бессрочно; 0 — удалять сразу после обработки.
    default_text_retention_days: int | None = Field(default=None, ge=0, le=36500)      # стенограммы, протоколы, чат, доска
    default_audio_retention_days: int | None = Field(default=60, ge=0, le=36500)
    default_video_retention_days: int | None = Field(default=30, ge=0, le=36500)       # видеозаписи, в том числе записи эфиров
    retention_cleanup_from: str = Field(default="", max_length=40)                     # ISO-время: до него общие (унаследованные) сроки ничего не удаляют — запас после смены политики
    # Временные переговорки: пользователь создаёт комнату на одну встречу; закрывается сама, материалы остаются в истории.
    temp_rooms_enabled: bool = True
    temp_room_max_per_user: int = Field(default=2, ge=1, le=50)           # активных временных комнат у одного пользователя
    temp_room_max_total: int = Field(default=30, ge=1, le=1000)          # активных временных комнат во всей системе
    temp_room_grace_minutes: int = Field(default=5, ge=1, le=240)        # сколько ждать возврата, когда все вышли
    temp_room_idle_minutes: int = Field(default=30, ge=5, le=1440)       # комната, в которую так никто и не вошёл
    temp_room_max_hours: int = Field(default=12, ge=1, le=168)           # предельная жизнь, если встреча осталась без корректного завершения
    temp_room_allow_guest_link: bool = False
    # Забытая встреча: человек остался в комнате один и ничего не делает — страница предупреждает и через 2 минуты завершает встречу (записи закрываются штатно).
    # Сколько минут ждать — настройка комнаты (Room.idle_end_minutes, по умолчанию 30). standard — по настройке комнаты; off — нигде не завершать.
    # careful — значение до 0.61 (тогда 30 и 30 минут), читается как standard.
    idle_end_mode: str = Field(default="standard", pattern="^(standard|careful|off)$")

    @field_validator("idle_end_mode")
    @classmethod
    def _idle_mode(cls, v: str) -> str:
        return "standard" if v == "careful" else v
    # Временные равноправные комнаты (создаются по ссылке /p/<код> или кнопкой; без обязательного ведущего). По умолчанию выключены.
    encrypt_new_rooms: bool = False                                       # новые комнаты создаются с шифрованием хранимых чата и стенограмм
    peer_rooms_enabled: bool = False
    peer_create_on_link: bool = True                                       # первый переход по новой ссылке создаёт комнату (иначе — только кнопкой)
    peer_room_max_per_user: int = Field(default=3, ge=1, le=50)
    peer_room_max_total: int = Field(default=50, ge=1, le=2000)
    peer_create_per_hour: int = Field(default=10, ge=1, le=200)           # новых комнат в час у одного пользователя
    peer_room_ttl_hours: int = Field(default=24, ge=1, le=168)            # срок жизни комнаты, в которую так никто и не вошёл (затем она закрывается)
    peer_room_max_extend_hours: int = Field(default=24, ge=1, le=168)     # на сколько часов владелец может продлить за раз
    # Карточка участника во встрече: какие контактные данные показывать другим сотрудникам (ФИО, должность, подразделение показываются всегда)
    card_show_email: bool = True
    card_show_phone: bool = False                             # можно ли владельцу временной комнаты выпускать гостевую ссылку

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Неизвестный часовой пояс (пример: Europe/Moscow)") from None
        return v


def _clean_dn_list(v: list[str], what: str) -> list[str]:
    out: list[str] = []
    for item in v or []:
        item = str(item).strip()
        if not item:
            continue
        if len(item) > 600 or "=" not in item:
            raise ValueError(f"{what}: нужен DN группы (например, CN=Admins,OU=Groups,DC=example,DC=local)")
        if item.lower() not in [x.lower() for x in out]:
            out.append(item)
    if len(out) > 50:
        raise ValueError(f"{what}: не больше 50 групп")
    return out


class AccessSettings(_Group):
    """Кто входит в систему из каталога: группы администраторов и (необязательно) группы, которым разрешён вход. Локальный администратор от этого не зависит."""

    admin_groups: list[str] = Field(default_factory=list)
    user_groups: list[str] = Field(default_factory=list)   # пусто — вход разрешён всем доменным пользователям подключений

    @field_validator("admin_groups")
    @classmethod
    def _admin(cls, v: list[str]) -> list[str]:
        return _clean_dn_list(v, "Группы администраторов")

    @field_validator("user_groups")
    @classmethod
    def _users(cls, v: list[str]) -> list[str]:
        return _clean_dn_list(v, "Группы доступа")


class SetupSettings(_Group):
    """Мастер первоначальной настройки: после завершения или пропуска больше не показывается автоматически."""

    completed: bool = False
    skipped: list[str] = Field(default_factory=list)


class MailPolicySettings(_Group):
    """Глобальные правила отправки материалов встреч (SMTP-реквизиты — в профилях почты). Руководитель комнаты выбирает только «что и кому»."""

    max_attachment_mb: int = Field(default=10, ge=1, le=50)       # крупнее — вместо вложения ссылка на материал в приложении
    attach_format: Literal["docx", "pdf", "html", "txt", "md"] = "docx"
    allowed_domains: str = ""                                      # через запятую; пусто — любые адреса
    max_attempts: int = Field(default=4, ge=1, le=10)
    retry_minutes: int = Field(default=5, ge=1, le=240)            # задержка до первого повтора (дальше удваивается)
    keep_days: int = Field(default=90, ge=1, le=3650)              # сколько хранить записи об отправке
    subject_prefix: str = Field(default="", max_length=60)
    link_base: str = Field(default="", max_length=200)             # адрес сайта в ссылках писем (https://имя); пусто — адрес приложения из настройки сервера

    @field_validator("link_base")
    @classmethod
    def _link_base(cls, v: str) -> str:
        v = (v or "").strip().rstrip("/")
        if v and not re.fullmatch(r"https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?", v):
            raise ValueError("Адрес сайта в ссылках: https://имя-сервера (без пути и пробелов), например https://meet.example.org")
        return v

    @field_validator("allowed_domains")
    @classmethod
    def _domains(cls, v: str) -> str:
        items = [d.strip().lower().lstrip("@") for d in re.split(r"[,\s;]+", v or "") if d.strip()]
        for d in items:
            if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", d):
                raise ValueError(f"Домен «{d}»: латиница, цифры, точка и дефис (например, example.local)")
        return ",".join(dict.fromkeys(items))

    def domains(self) -> list[str]:
        return [d for d in self.allowed_domains.split(",") if d]


class StorageSyncSettings(_Group):
    """Периодическая сверка метаданных базы с реальным содержимым хранилищ (в фоне, пакетами)."""

    enabled: bool = True
    interval_hours: int = Field(default=12, ge=1, le=168)
    batch_size: int = Field(default=500, ge=50, le=5000)         # объектов за один проход перед паузой
    guard_percent: int = Field(default=95, ge=50, le=100)        # если «пропало» не меньше стольких процентов (и не менее 10 файлов) — похоже на сбой, не применять без подтверждения


class AutoUpdateSettings(_Group):
    """Автоматическое обновление: раз в сутки в заданное время. Идущие встречи не прерываются (обновление ждёт окна без встреч в пределах `window_hours`)."""

    enabled: bool = False
    time: str = "00:00"                                       # HH:MM по часовому поясу из «Общих настроек»
    window_hours: int = Field(default=6, ge=1, le=23)         # сколько часов после назначенного времени ждать окна без встреч

    @field_validator("time")
    @classmethod
    def _time(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("Время запуска: ЧЧ:ММ, например 00:00 или 03:30")
        return v


class AutoBackupSettings(_Group):
    """Автоматическая копия настроек на сетевое хранилище: шифруется до отправки, ключ хранится только здесь (в зашифрованном виде) и на копию не попадает."""

    SECRETS: ClassVar[tuple[str, ...]] = ("archive_key",)
    enabled: bool = False
    profile_id: str = ""                                      # профиль хранилища (SMB или папка), подпапка ConfigBackups
    time: str = "02:00"                                       # ЧЧ:ММ по часовому поясу из «Общих настроек»
    every_days: int = Field(default=1, ge=1, le=30)           # 1 — ежедневно, 7 — раз в неделю
    keep: int = Field(default=14, ge=1, le=365)               # сколько последних копий хранить
    stale_hours: int = Field(default=48, ge=1, le=720)        # через сколько часов без успешной копии показывать предупреждение
    archive_key: str = ""                                     # пароль шифрования копий (показывается один раз при создании)

    @field_validator("time")
    @classmethod
    def _time(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("Время копирования: ЧЧ:ММ, например 02:00")
        return v


class AuthSecuritySettings(_Group):
    """Двухфакторная аутентификация (TOTP). Политика: off — не предлагается; optional — каждый включает сам; admins — обязательна администраторам;
    all — всем; groups — участникам указанных групп каталога (DN через запятую) и, если отмечено totp_local, локальному администратору.
    Гостям и зрителям трансляций второй фактор не нужен никогда: учётной записи у них нет, они не входят через /auth."""

    totp_policy: str = "optional"
    totp_groups: str = ""
    totp_local: bool = False                                       # при политике groups — обязательна и локальному администратору (вход без каталога; сброс с консоли — admin-reset.sh)
    totp_issuer: str = Field(default="Peregovorka", max_length=60)
    max_sessions: int = Field(default=5, ge=0, le=100)             # одновременных входов одной учётной записи (разные устройства и браузеры); 0 — без ограничения. Шестой вход не выбрасывает прежние — предлагает завершить одну сессию
    desktop_trust_days: int = Field(default=30, ge=0, le=90)       # приложение Windows помнит вход столько дней от входа паролем (токен устройства, не пароль); 0 — не помнит

    @field_validator("totp_policy")
    @classmethod
    def _policy(cls, v: str) -> str:
        if v not in ("off", "optional", "admins", "all", "groups"):
            raise ValueError("Политика 2FA: off, optional, admins, all или groups")
        return v

    @field_validator("totp_groups")
    @classmethod
    def _groups(cls, v: str) -> str:
        return ";".join(dict.fromkeys(x.strip().lower() for x in v.replace("\n", ";").split(";") if x.strip()))      # DN содержат запятые: разделитель — перевод строки или «;»

    def group_set(self) -> set[str]:
        return {g for g in self.totp_groups.split(";") if g}


class MultifactorSettings(_Group):
    """Второй фактор через MULTIFACTOR (services/multifactor.py): для выбранных сотрудников заменяет встроенные коды. По умолчанию выключен.
    Полноту настроек проверяет `problem()` при сохранении, а НЕ валидатор модели: иначе потерянный секрет превращал бы сохранённое enabled=True в значение по умолчанию,
    то есть молча снимал бы второй фактор."""

    SECRETS: ClassVar[tuple[str, ...]] = ("api_secret",)
    enabled: bool = False
    api_url: str = "https://api.multifactor.ru"
    api_key: str = Field(default="", max_length=200)
    api_secret: str = Field(default="", max_length=500)
    identity: Literal["login", "upn", "email"] = "login"           # как человек назван в MULTIFACTOR
    netbios: str = ""                                              # для identity=login: домен перед логином (CORP\\ivanov); пусто — только логин
    scope: Literal["selected", "all"] = "selected"
    members: list[dict[str, str]] = Field(default_factory=list, max_length=500)       # scope=selected: {subject_type: group|user, subject_ref: DN|objectGUID, display_name}
    local_admin: bool = False                                      # и локальному администратору; снимается admin-reset.sh

    @field_validator("api_url")
    @classmethod
    def _api(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if "://" not in v:                      # адрес со схемой в теле запроса WAF принимает за чужую ссылку (931130), имя сервера — нет
            v = f"https://{v}"
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d{1,5})?", v):
            raise ValueError("Адрес API: https:// и имя сервера без пути, например https://api.multifactor.ru")
        return v

    @field_validator("api_key", "api_secret")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("netbios")
    @classmethod
    def _netbios(cls, v: str) -> str:
        v = v.strip().rstrip("\\")
        if v and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", v):
            raise ValueError("Домен перед логином: латинские буквы и цифры, например CORP")
        return v

    @field_validator("members")
    @classmethod
    def _members(cls, v: list[dict[str, str]]) -> list[dict[str, str]]:
        out: dict[tuple[str, str], dict[str, str]] = {}
        for m in v:
            kind, ref = m.get("subject_type"), str(m.get("subject_ref") or "").strip()
            if kind not in ("group", "user") or not ref or len(ref) > 1000:
                raise ValueError("Список сотрудников и групп: у каждой записи нужен вид (group или user) и ссылка на объект каталога")
            out[(kind, ref.lower())] = {"subject_type": kind, "subject_ref": ref, "display_name": str(m.get("display_name") or "")[:300]}
        return list(out.values())

    def problem(self) -> str:
        """Почему интеграцию с такими настройками нельзя включить; пусто — можно."""
        return "Чтобы включить MULTIFACTOR, укажите API Key и API Secret ресурса." if self.enabled and not (self.api_key and self.api_secret) else ""


class CaptchaSettings(_Group):
    """CAPTCHA (локальная, без внешних сервисов): вход, вход гостя по ссылке, создание временной переговорки.
    kind: image — пользователь видит картинку и вводит символы (основной режим); pow — браузер молча решает вычислительную задачу (слабая защита: её решает и бот)."""

    mode: str = "after_failures"                                  # off | after_failures | always
    kind: str = "image"                                           # image | pow
    failures: int = Field(default=5, ge=1, le=1000)               # неудачных попыток (по IP, по учётной записи или по их паре) до обязательной проверки
    window_minutes: int = Field(default=15, ge=1, le=1440)        # за какой срок считаются неудачи
    difficulty: int = Field(default=50000, ge=1000, le=2000000)   # для kind=pow: верхняя граница подбираемого числа
    ttl_seconds: int = Field(default=180, ge=30, le=3600)         # срок жизни задачи: после него нужно получить новую
    length: int = Field(default=5, ge=4, le=8)                    # для kind=image: число символов на картинке

    @field_validator("mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in ("off", "after_failures", "always"):
            raise ValueError("Режим CAPTCHA: off, after_failures или always")
        return v

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in ("image", "pow"):
            raise ValueError("Вид CAPTCHA: image или pow")
        return v


class LoginProtectionSettings(_Group):
    """Защита входа от перебора: независимые серверные счётчики по учётной записи, по IP-адресу, по их паре и по общей интенсивности. Состояние хранится в Redis,
    поэтому не зависит от браузера, cookie, User-Agent, перезапуска и числа экземпляров backend. Пороги CAPTCHA — в разделе «CAPTCHA»."""

    enabled: bool = True
    window_minutes: int = Field(default=15, ge=1, le=1440)         # окно подсчёта неудач для блокировок
    slowdown_after: int = Field(default=4, ge=0, le=1000)          # с какой неудачи с одного IP ответ замедляется (0 — не замедлять)
    slowdown_step_ms: int = Field(default=400, ge=0, le=5000)      # на сколько замедляется каждая следующая неудача
    slowdown_max_ms: int = Field(default=3000, ge=0, le=10000)
    account_guard_failures: int = Field(default=10, ge=1, le=1000) # неудач по учётной записи, после которых попытки с НЕИЗВЕСТНЫХ адресов не доходят до каталога (защита от блокировки учётки в AD)
    ip_block_failures: int = Field(default=25, ge=1, le=10000)     # неудач с одного IP до временной блокировки адреса
    spray_accounts: int = Field(default=8, ge=2, le=1000)          # разных учётных записей, на которые с одного IP не удалось войти, — признак подбора по списку
    ip_block_minutes: int = Field(default=15, ge=1, le=1440)       # длительность первой блокировки
    ip_block_max_minutes: int = Field(default=1440, ge=1, le=10080)  # потолок при повторах (каждый повтор — вдвое дольше)
    escalation_days: int = Field(default=7, ge=1, le=90)           # как долго помнить прежние блокировки адреса
    rate_ip_per_minute: int = Field(default=120, ge=5, le=100000)  # запросов к входу с одного IP в минуту (для общих адресов — в 10 раз больше: утро в офисе за NAT)
    rate_global_per_minute: int = Field(default=600, ge=10, le=10_000_000)   # запросов к входу в минуту со всех адресов: выше — CAPTCHA для всех
    shared_ip_accounts: int = Field(default=5, ge=2, le=1000)      # столько разных учётных записей успешно вошло с адреса — он считается общим (NAT, прокси): жёстко не блокируется, только CAPTCHA
    nat_addresses: str = ""                                        # адреса и подсети общих выходов (NAT, VPN), которые никогда не блокируются целиком
    unknown_device_rule: bool = True                               # применять «защиту каталога» только к адресам, с которых этот логин ещё не входил успешно

    @field_validator("nat_addresses")
    @classmethod
    def _nat(cls, v: str) -> str:
        return _cidr_list(v, "Общие адреса")


def _cidr_list(v: str, what: str) -> str:
    import ipaddress  # noqa: PLC0415

    out = []
    for part in re.split(r"[,\s;]+", v or ""):
        if not part:
            continue
        try:
            out.append(str(ipaddress.ip_network(part, strict=False)))
        except ValueError:
            raise ValueError(f"{what}: «{part[:60]}» — не адрес и не подсеть (пример: 192.0.2.10 или 192.0.2.0/24 или 2001:db8::/32)") from None
    return "\n".join(dict.fromkeys(out))


class IpAccessSettings(_Group):
    """Доверенные подсети: ограничение доступа к Peregovorka разрешёнными IP-адресами и подсетями (список — таблица allowed_networks). По умолчанию выключено."""

    enabled: bool = False
    exempt_guests: bool = True           # не ограничивать гостей и зрителей трансляций (приходят из любых сетей, учётной записи у них нет)
    exempt_public_api: bool = False      # не ограничивать публичный API (у ключей свои списки адресов)
    trial_minutes: int = Field(default=5, ge=1, le=60)            # пробный срок после включения: подтвердить из разрешённой сети, иначе откат
    pending_until: str | None = None     # ISO-время конца пробного срока (служебное)
    confirmed_at: str | None = None
    activated_by: str = ""


class WafSettings(_Group):
    """Лёгкий встроенный WAF: режим, режимы отдельных правил, порог перебора путей, исключения."""

    mode: str = "observe"                # off | observe | protect
    rules: dict[str, str] = Field(default_factory=dict)           # правило → inherit | off | observe | block
    probe_threshold: int = Field(default=40, ge=10, le=10000)    # ответов 404/405 с одного адреса в минуту до срабатывания «перебора путей»
    probe_block_minutes: int = Field(default=10, ge=1, le=1440)
    exclude_paths: str = Field(default="", max_length=4000)      # начала путей, которые не проверяются (по одному в строке)
    exclude_ips: str = ""                # адреса и подсети, которые не проверяются

    @field_validator("mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in ("off", "observe", "protect"):
            raise ValueError("Режим WAF: off, observe или protect")
        return v

    @field_validator("rules")
    @classmethod
    def _rules(cls, v: dict) -> dict:
        from ..security.waf import RULES  # noqa: PLC0415

        out = {}
        for k, m in v.items():
            if k not in RULES:
                raise ValueError(f"Неизвестное правило WAF: {k[:40]}")
            if m not in ("inherit", "off", "observe", "block"):
                raise ValueError("Режим правила: inherit, off, observe или block")
            if m != "inherit":
                out[k] = m
        return out

    @field_validator("exclude_paths")
    @classmethod
    def _paths(cls, v: str) -> str:
        lines = [x.strip() for x in v.replace("\r", "").split("\n") if x.strip()]
        if any(not x.startswith("/") or len(x) > 200 or " " in x for x in lines):
            raise ValueError("Пути исключений: каждый с «/», без пробелов, по одному в строке")
        return "\n".join(dict.fromkeys(lines))

    @field_validator("exclude_ips")
    @classmethod
    def _ips(cls, v: str) -> str:
        return _cidr_list(v, "Исключения по адресам")


class SecurityLogSettings(_Group):
    """Хранение событий безопасности."""

    retention_days: int = Field(default=30, ge=1, le=365)
    max_rows: int = Field(default=200_000, ge=1000, le=5_000_000)


class VideoSettings(_Group):
    """Видеозапись встреч (служба LiveKit Egress). Выключена, пока администратор не включит; сама служба ставится отдельно (профиль `video` в compose)."""

    enabled: bool = False
    max_concurrent: int = Field(default=2, ge=1, le=20)           # одновременных записей на весь сервер: каждая — отдельный браузер внутри Egress, ≈ 2–4 ядра процессора
    min_free_gb: int = Field(default=10, ge=1, le=10_000)         # меньше свободного места на томе записей — новая запись не начинается; идущие останавливает LiveService._disk_guard по своему запасу, не по этому порогу
    max_hours: int = Field(default=6, ge=1, le=24)                # предел одной записи; длиннее — файл закрывается и запись продолжается следующим фрагментом
    default_quality: str = Field(default="720p", pattern="^(720p|1080p)$")
    quota_gb: int = Field(default=0, ge=0, le=1_000_000)          # общий объём видеозаписей; 0 — без предела. При превышении новые записи не начинаются, старые не удаляются
    retention_days: int = Field(default=0, ge=0, le=3650)         # 0 — хранить, пока администратор не удалит; иначе видеофайлы старше срока удаляются (стенограмма и протокол остаются)
    template_url: str = Field(default="", max_length=500)         # свой шаблон раскладки (веб-страница Egress, https://…); пусто — встроенная раскладка «speaker» (экран — основное место, остальные — миниатюры)
    # Где хранить готовые видеозаписи (services/filestore.py → video_backend): «audio» — там же, где аудиозаписи (подпапка Video/ того же хранилища);
    # «profile» — выбранное файловое хранилище (подпапка Video/); «local» — только на диске сервера. Файл сначала дописывается локально (Egress пишет
    # на том записей), затем переносится; локальный исходник удаляется только после проверки размера и SHA-256 в хранилище (если не оставлять копию).
    storage: Literal["audio", "profile", "local"] = "audio"
    profile_id: str = ""
    keep_local_copy: bool = True
    # Запись общей сцены встречи: показ экрана, доска (правки и «Показать всем») и участники — страницей-рекордером приложения вместо встроенной раскладки Egress.
    # Выключить, если Egress не видит приложение по внутреннему адресу (RECORDER_BASE_URL) — тогда пишется встроенная раскладка «speaker» без доски.
    scene_template: bool = True

    @field_validator("profile_id")
    @classmethod
    def _profile(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.fullmatch(r"[0-9a-fA-F-]{32,36}", v):
            raise ValueError("profile_id: идентификатор хранилища")
        return v.lower()

    @field_validator("template_url")
    @classmethod
    def _template_url(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.match(r"^https://[^\s/]+(/\S*)?$", v):
            raise ValueError("Адрес шаблона должен начинаться с https:// и не содержать пробелов")
        return v


class LiveSettings(_Group):
    """Трансляции (LiveKit Egress → HLS и внешние площадки). Выключены, пока администратор не включит; служба Egress общая с видеозаписью (профиль `video`)."""

    enabled: bool = False
    max_concurrent: int = Field(default=1, ge=1, le=10)           # одновременных эфиров на весь сервер: каждый — браузер внутри Egress (≈ 2–4 ядра) и исходящий поток; сначала 1, увеличивать после замеров
    min_free_gb: int = Field(default=10, ge=1, le=10_000)         # меньше свободного места на томе трансляций — эфир не начинается; идущий останавливает LiveService._disk_guard по своему запасу, не по этому порогу
    max_hours: int = Field(default=12, ge=1, le=48)               # предел одного эфира; длиннее — эфир останавливается (чтобы забытая трансляция не шла сутками)
    default_quality: str = Field(default="1080p", pattern="^(360p|720p|1080p|1440p)$")
    segment_keep_min: int = Field(default=15, ge=3, le=240)       # сегменты HLS старше этого срока во время эфира удаляются: диск не растёт на всё время эфира (перемотки назад нет)
    after_end_keep_min: int = Field(default=30, ge=0, le=1440)    # через сколько минут после конца эфира удаляется весь каталог HLS (запись остаётся в MP4)
    view_link_ttl_s: int = Field(default=900, ge=120, le=7200)    # срок действия подписи, которую получает плеер страницы зрителя; плеер продлевает её сам. Это же — задержка, с которой пароль и отзыв «доходят» до уже смотрящих
    stream_link_days: int = Field(default=30, ge=1, le=3650)      # срок подписи ссылки на поток (владелец копирует её во внешние плееры); отзывается досрочно
    max_destinations: int = Field(default=5, ge=0, le=20)         # внешних площадок на комнату; 0 — внешние площадки запрещены
    allow_private_destinations: bool = False                      # разрешить серверы RTMP во внутренней сети (по умолчанию только адреса в интернете: защита от обращений сервера к внутренним службам)
    allow_rutube: bool = True
    allow_vk: bool = True
    allow_youtube: bool = True
    allow_twitch: bool = True
    allow_custom: bool = True
    max_cpu_load: int = Field(default=85, ge=10, le=100)          # нагрузка Egress (по его health-порту), при которой новые эфиры не начинаются: обычные конференции важнее
    ll_hls: bool = True                                           # низкая задержка (LL-HLS через MediaMTX) для зрителей с этого сервера; CDN и Safari остаются на обычном HLS
    rtc_viewers_max: int = Field(default=0, ge=0, le=1000)        # сколько зрителей смотрит напрямую по WebRTC (задержка меньше секунды); 0 — никто. Каждому нужен выход UDP к серверу звонков
    adaptive_viewers: bool = True            # зритель сам переходит на «только звук» при плохом приёме и возвращается к видео (нужны служба ретрансляции и MediaMTX)
    ll_viewers_max: int = Field(default=300, ge=0, le=5000)       # сверх этого числа новые зрители идут на обычный HLS: каждый зритель LL-HLS — несколько запросов в секунду
    egress_health_url: str = Field(default="http://livekit-egress:8082/", max_length=300)     # адрес health-порта Egress внутри сети проекта (нагрузка процессора); пусто — не проверять
    cdn_enabled: bool = False                                     # раздавать HLS через CDN: плеер берёт поток прямо с CDN, а не с этого сервера
    cdn_base_url: str = Field(default="", max_length=300)         # публичный адрес доставки CDN, https://cdn.example.org (CDN забирает файлы с этого сервера по тем же путям /hls/…)
    cdn_nodes_enabled: bool = False                               # свои узлы CDN Peregovorka (Администрирование → Трансляции → Узлы CDN): плеер берёт поток с узла
    cdn_origin_url: str = Field(default="", max_length=300)       # откуда узлы забирают HLS (этот сервер для них): https://meet.example.org; пусто — публичный адрес сервера
    cdn_origin_tls_verify: bool = True                            # узел проверяет сертификат источника (выключать только для испытательного стенда)
    cdn_fallback_origin: bool = True                              # все узлы недоступны — зрители смотрят прямо с этого сервера (иначе — «эфир временно недоступен»)
    cdn_key_gen: int = Field(default=1, ge=1, le=1_000_000)       # поколение ключа подписи ссылок узлов (ES256 из главного ключа); узлы знают текущее и предыдущее
    direct_viewers_warn: int = Field(default=150, ge=10, le=100_000)   # при таком числе зрителей с основного сервера администратор видит предупреждение: для больших аудиторий нужна CDN
    replay_days_max: int = Field(default=30, ge=1, le=365)        # предел, который владелец комнаты может задать сроку ссылки зрителя на запись эфира (по умолчанию в комнате — 5 дней)
    diag_enabled: bool = True                                     # диагностика эфиров: показатели, журнал эфира, поиск узких мест
    diag_keep_days: int = Field(default=30, ge=1, le=365)         # сколько дней хранить журнал и показатели эфира; итог эфира для сравнения остаётся
    diag_net_mbps: int = Field(default=0, ge=0, le=1_000_000)     # пропускная способность канала сервера, Мбит/с: приложение не может узнать её само; 0 — не проверять упор в канал

    @field_validator("cdn_base_url")
    @classmethod
    def _cdn_base(cls, v: str) -> str:
        v = (v or "").strip().rstrip("/")
        if v and not re.match(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?$", v):
            raise ValueError("Адрес CDN: https://домен (без пути, параметров и пробелов)")
        return v

    @field_validator("cdn_origin_url")
    @classmethod
    def _cdn_origin(cls, v: str) -> str:
        v = (v or "").strip().rstrip("/")
        if v and not re.match(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?$", v):
            raise ValueError("Адрес источника для узлов CDN: https://домен[:порт] (без пути)")
        return v

    @field_validator("egress_health_url")
    @classmethod
    def _health(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.match(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?(/\S*)?$", v):
            raise ValueError("Адрес health-порта Egress: http://хост:порт/")
        return v


class NetTrustSettings(_Group):
    """Как определяется адрес клиента. Доверенные прокси — узлы, которым разрешено сообщать настоящий адрес клиента (в заголовках). Это НЕ список разрешённых клиентских сетей.
    Заголовки принимаются только от узлов, которые подключились к web с доверенного адреса; прямое подключение к backend или от недоверенного узла заголовки не меняет."""

    mode: str = "auto"                 # auto | xff | x_real_ip | forwarded | header | peer
    header_name: str = ""              # для mode=header: имя заголовка, который выставляет ваш WAF/CDN (например CF-Connecting-IP)
    trusted_proxies: str = ""          # адреса и подсети доверенных прокси; пусто — значение TRUSTED_PROXY_CIDRS из .env
    proxy_hops: int | None = Field(default=None, ge=0, le=10)    # сколько ещё прокси перед web не описано сетями; пусто — TRUSTED_PROXY_HOPS из .env
    accept_from: str = ""              # откуда backend вообще принимает заголовки (сеть контейнеров). Пусто — частные и локальные адреса

    @field_validator("mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in ("auto", "xff", "x_real_ip", "forwarded", "header", "peer"):
            raise ValueError("Источник адреса: auto, xff, x_real_ip, forwarded, header или peer")
        return v

    @field_validator("header_name")
    @classmethod
    def _hn(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{1,63}", v):
            raise ValueError("Имя заголовка: латинские буквы, цифры и дефис")
        return v

    @field_validator("trusted_proxies")
    @classmethod
    def _tp(cls, v: str) -> str:
        return _cidr_list(v, "Доверенные прокси")

    @field_validator("accept_from")
    @classmethod
    def _af(cls, v: str) -> str:
        return _cidr_list(v, "Источники заголовков")


class ProfilePolicySettings(_Group):
    """Какие поля личного кабинета пользователь может править сам. Правка пользователя сильнее данных каталога: синхронизация её не перезаписывает,
    а «Восстановить из LDAP» возвращает значение каталога. Поля: display_name, email, title, department, phone."""

    editable_fields: str = "title,department,phone"

    @field_validator("editable_fields")
    @classmethod
    def _fields(cls, v: str) -> str:
        known = ("display_name", "email", "title", "department", "phone")
        items = [x.strip() for x in v.replace("\n", ",").split(",") if x.strip()]
        bad = [x for x in items if x not in known]
        if bad:
            raise ValueError(f"Неизвестные поля: {', '.join(bad)}. Допустимы: {', '.join(known)}")
        return ",".join(dict.fromkeys(items))


class OutlookSettings(_Group):
    """Надстройка Outlook (Office.js): запланированные временные комнаты из календаря. По умолчанию выключено."""

    SECRETS: ClassVar[tuple[str, ...]] = ("graph_client_secret", "ews_password")
    enabled: bool = False
    public_url: str = ""                                                  # адрес, который попадёт в манифест и ссылки (пусто — публичный адрес приложения)
    allowed_groups: str = ""                                              # DN групп каталога через запятую, кому можно создавать; пусто — любому сотруднику
    early_minutes: int = Field(default=10, ge=0, le=240)                  # за сколько минут до начала можно войти
    after_end_minutes: int = Field(default=120, ge=5, le=1440)            # сколько после планового окончания комната остаётся открытой, если встреча не шла
    closed_retention_days: int = Field(default=30, ge=1, le=3650)         # сколько хранить завершённые комнаты без встреч (затем удаляются; со встречами — остаются навсегда)
    token_ttl_hours: int = Field(default=168, ge=1, le=720)               # срок действия токена надстройки (потом — повторный вход в окне Outlook)
    max_active_per_user: int = Field(default=100, ge=1, le=1000)
    guest_links: bool = False                                             # пускать по ссылке гостей без учётной записи (в открывшееся окно входа)
    tls_mode: str = "auto"                                                # где завершается HTTPS: auto (по признакам установки и proxy-заголовкам) | local (сам сервер) | proxy (reverse proxy) | gateway (WAF/балансировщик); локальный сертификат не требуется
    mail_kind: str = "exchange"                                           # exchange (локальный Exchange) | m365 (Exchange Online) — подсказки и инструкции; на работу не влияет
    officejs_source: Literal["local", "cdn", "cdn_only"] = "local"        # откуда страницы надстройки берут Office.js: local (с этого сервера) | cdn (Office.js с CDN Microsoft, MicrosoftAjax.js с сервера) | cdn_only (всё с CDN, как до 0.40.1)
    sync_on_send: bool = False                                            # манифест подписывает надстройку на отправку приглашения (Smart Alerts): время и тема уходят на сервер. Нужен Mailbox 1.12
    sync_mode: str = "off"                                                # серверная сверка календаря: off | graph | ews
    sync_interval_minutes: int = Field(default=10, ge=1, le=1440)
    graph_tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: str = ""                                         # секрет приложения Entra ID (только чтение календарей)
    ews_url: str = ""                                                     # https://mail.example.org/EWS/Exchange.asmx
    ews_auth: str = "auto"                                                # способ входа в EWS: auto (по предложению сервера: Basic → NTLM → Negotiate) | basic | ntlm | negotiate | kerberos
    ews_domain: str = ""                                                  # домен для NTLM/Kerberos, если логин без домена (необязательно)
    ews_access: str = "auto"                                              # доступ к календарям организаторов: auto | impersonation (ApplicationImpersonation) | delegate («Рецензент»)
    ews_kerberos_realm: str = ""                                          # область Kerberos, если её нельзя найти по DNS (необязательно)
    ews_kdc: str = ""                                                     # адрес KDC (необязательно; обычно находится по DNS)
    calendar_enabled: bool = False                                        # раздел «Календарь» в Peregovorka: события Outlook сотрудника (нужна настроенная серверная сверка и согласие самого сотрудника)
    calendar_write: bool = False                                          # создание и изменение встреч в календарях сотрудников (Graph: Calendars.ReadWrite; EWS: ApplicationImpersonation)
    calendar_groups: str = ""                                             # группы каталога, которым доступен календарь; пусто — всем сотрудникам (каждый всё равно подключает его сам)
    ews_user: str = ""                                                    # учётная запись сверки (роль ApplicationImpersonation либо доступ «Рецензент» к календарям)
    ews_password: str = ""

    @field_validator("tls_mode")
    @classmethod
    def _tls_mode(cls, v: str) -> str:
        if v not in ("auto", "local", "proxy", "gateway", "direct"):
            raise ValueError("Режим HTTPS: auto, local, proxy или gateway")
        return v

    @field_validator("public_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and not re.match(r"^https://[^\s/]+(/[^\s]*)?$", v):
            raise ValueError("Публичный адрес надстройки: https://адрес (Outlook принимает только HTTPS)")
        return v

    @field_validator("allowed_groups")
    @classmethod
    def _groups(cls, v: str) -> str:
        return ";".join(dict.fromkeys(x.strip().lower() for x in v.replace("\n", ";").split(";") if x.strip()))

    @field_validator("calendar_groups")
    @classmethod
    def _cal_groups(cls, v: str) -> str:
        return ";".join(dict.fromkeys(x.strip().lower() for x in v.replace("\n", ";").split(";") if x.strip()))

    @field_validator("mail_kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in ("exchange", "exchange_se", "m365"):
            raise ValueError("Почтовая инфраструктура: локальный Exchange (2016/2019), Exchange Subscription Edition или Microsoft 365")
        return v

    @property
    def effective_sync_on_send(self) -> bool:
        """Подписка на отправку (Smart Alerts) требует Mailbox 1.12; локальный Exchange поддерживает Mailbox API не выше 1.5 — там она не включается (вместо неё серверная сверка EWS)."""
        return bool(self.sync_on_send and self.mail_kind == "m365")

    @field_validator("ews_auth")
    @classmethod
    def _ews_auth(cls, v: str) -> str:
        if v not in ("auto", "basic", "ntlm", "negotiate", "kerberos"):
            raise ValueError("Способ входа в EWS: auto, basic, ntlm, negotiate или kerberos")
        return v

    @field_validator("ews_access")
    @classmethod
    def _ews_access(cls, v: str) -> str:
        if v not in ("auto", "impersonation", "delegate"):
            raise ValueError("Доступ к календарям: auto, impersonation или delegate")
        return v

    @field_validator("ews_kerberos_realm", "ews_kdc")
    @classmethod
    def _krb(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"[A-Za-z0-9.\-:]+", v):
            raise ValueError("Область Kerberos и KDC: только буквы, цифры, точки, дефисы и двоеточие (порт)")
        return v

    @field_validator("ews_url")
    @classmethod
    def _ews_url(cls, v: str) -> str:
        """Один или несколько адресов EWS (по одному в строке): `mail.example.org` → https://mail.example.org/EWS/Exchange.asmx; только HTTPS."""
        from .ews_auth import normalize_urls  # noqa: PLC0415

        return "\n".join(normalize_urls(v))

    @field_validator("sync_mode")
    @classmethod
    def _sync(cls, v: str) -> str:
        if v not in ("off", "graph", "ews"):
            raise ValueError("Серверная сверка: выключена, Microsoft Graph или EWS")
        return v


class SipPolicySettings(_Group):
    """Политика телефонии: ограничения исходящих звонков и журнал вызовов. Профили и порты — в разделе «SIP-телефония»."""

    max_concurrent: int = Field(default=10, ge=0, le=500)                 # одновременных телефонных вызовов на весь сервер (0 — без ограничения)
    max_call_minutes: int = Field(default=120, ge=0, le=1440)             # предельная длительность одного вызова (0 — без ограничения)
    blocked_prefixes: str = Field(default="", max_length=2000)            # запрещённые направления: префиксы через запятую (международные, платные)
    outbound_scope: str = "leaders"                                       # кто может звонить из комнат: leaders | admins
    fail_limit: int = Field(default=5, ge=0, le=100)                      # неудачных вызовов за окно, после которых пользователь блокируется (0 — без защиты)
    fail_window_minutes: int = Field(default=10, ge=1, le=1440)
    mask_numbers: bool = True                                             # в журнале вызовов скрывать середину номера
    call_log_days: int = Field(default=365, ge=1, le=3650)

    @field_validator("outbound_scope")
    @classmethod
    def _scope(cls, v: str) -> str:
        if v not in ("leaders", "admins"):
            raise ValueError("Кто может звонить: руководители комнат или только администраторы")
        return v

    @field_validator("blocked_prefixes")
    @classmethod
    def _blocked(cls, v: str) -> str:
        items = [x.strip() for x in re.split(r"[\s,;]+", v) if x.strip()]
        for x in items:
            if not re.match(r"^[0-9+*#]{1,32}$", x):
                raise ValueError(f"«{x[:40]}»: префикс из цифр и символов + * #")
        return ",".join(dict.fromkeys(items))


class PrivacySettings(_Group):
    """Тексты уведомления о cookie и страницы «Обработка данных» (открывается без входа). Заполняет администратор: юридический текст в приложении не зашит.
    Сервис использует только технические cookie (сессия, защита от подделки запросов); категорий «маркетинг/реклама» нет."""

    cookie_text: str = Field(default="Сервис использует технические cookie, необходимые для авторизации и работы системы. При использовании сервиса обрабатываются данные, "
                                     "необходимые для организации видеовстреч и работы корпоративной системы.", max_length=1000)
    operator: str = Field(default="", max_length=500)           # оператор / организация
    purpose: str = Field(default="", max_length=4000)           # назначение системы
    data_types: str = Field(default="", max_length=4000)        # какие типы информации обрабатываются
    cookies: str = Field(default="Используются только технические cookie: идентификатор сессии и защита от подделки запросов. Аналитические и рекламные cookie не применяются.", max_length=2000)
    retention: str = Field(default="", max_length=4000)         # сроки хранения
    contact: str = Field(default="", max_length=1000)           # контакт для вопросов
    policy_url: str = Field(default="", max_length=500)         # внутренняя политика / положение

    @field_validator("policy_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https?://[^\s]+$", v, re.I):
            raise ValueError("Ссылка на политику: адрес вида https://… (или оставьте пустым)")
        return v


class SiteSettings(_Group):
    """Оформление и сведения конкретной установки: название, цвета, организация, поддержка, тексты. Хранится в базе (переживает обновления и пересоздание контейнеров);
    чистая установка использует стандартное оформление Peregovorka. Публично отдаются только опубликованные значения (api/site.py). Не конструктор CSS: безопасный набор параметров."""

    name: str = Field(default="Peregovorka", min_length=1, max_length=60)
    short_name: str = Field(default="", max_length=24)             # пусто — как название
    subtitle: str = Field(default="Видеовстречи с автоматической стенограммой и протоколом", max_length=160)
    description: str = Field(default="", max_length=400)
    primary_color: str = Field(default="", max_length=7)           # пусто — стандартный акцент
    accent2_color: str = Field(default="", max_length=7)
    theme: str = Field(default="system", pattern="^(system|light|dark)$")
    logo_v: str = Field(default="", max_length=16)                  # версии загруженных изображений (служебные: меняются при загрузке/удалении)
    logo_compact_v: str = Field(default="", max_length=16)
    favicon_v: str = Field(default="", max_length=16)
    org_full: str = Field(default="", max_length=300)
    org_short: str = Field(default="", max_length=80)
    org_url: str = Field(default="", max_length=300)
    org_unit: str = Field(default="", max_length=300)
    org_legal_name: str = Field(default="", max_length=300)
    org_address: str = Field(default="", max_length=500)
    footer_text: str = Field(default="", max_length=500)
    support_mode: str = Field(default="all", pattern="^(all|auth|off)$")       # кому показывать контакты поддержки
    support_email: str = Field(default="", max_length=200)
    support_phone: str = Field(default="", max_length=60)
    support_url: str = Field(default="", max_length=300)
    portal_url: str = Field(default="", max_length=300)
    support_text: str = Field(default="", max_length=2000)
    welcome_text: str = Field(default="", max_length=1000)         # страница входа / личный кабинет
    guest_text: str = Field(default="", max_length=2000)           # перед подключением гостя
    recording_text: str = Field(default="", max_length=1000)       # справочный текст о записи и транскрипции (индикаторы остаются фактическими)

    @field_validator("primary_color", "accent2_color")
    @classmethod
    def _color(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^#[0-9a-fA-F]{6}$", v):
            raise ValueError("Цвет: вид #1a56db (шесть шестнадцатеричных цифр) или пусто — стандартный")
        return v.lower()

    @field_validator("org_url", "support_url", "portal_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https?://[^\s<>\"']+$", v, re.I):
            raise ValueError("Ссылка: адрес вида https://… (или оставьте пустым)")
        return v

    @field_validator("support_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$", v):
            raise ValueError("Адрес поддержки: вид name@example.com (или пусто). Это не адрес отправителя почты")
        return v

    @field_validator("support_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^[0-9+()\-\s,.доб]{3,60}$", v):
            raise ValueError("Телефон: цифры, пробелы и знаки + ( ) -")
        return v

    @field_validator("logo_v", "logo_compact_v", "favicon_v")
    @classmethod
    def _ver(cls, v: str) -> str:
        if v and not re.match(r"^[0-9a-f]{1,16}$", v):
            raise ValueError("служебное поле")
        return v


class Bitrix24Settings(_Group):
    """Bitrix24 как ДОПОЛНИТЕЛЬНЫЙ источник профиля (должность, подразделение, телефон, фото). Каталог (AD) остаётся основой входа; недоступность портала на вход и комнату не влияет.
    Адрес webhook содержит секрет — хранится зашифрованным. Приоритеты — списки источников через запятую из: local, ad, bitrix."""

    SECRETS: ClassVar[tuple[str, ...]] = ("webhook_url",)
    enabled: bool = False
    portal_url: str = ""
    webhook_url: str = ""
    allow_http: bool = False
    timeout: int = Field(default=5, ge=1, le=30)
    verify_tls: bool = True
    use_corporate_ca: bool = True
    use_title: bool = True
    use_department: bool = True
    use_phone: bool = True
    use_photos: bool = True
    cache_hours: int = Field(default=24, ge=1, le=24 * 30)       # как часто обновлять данные одного человека при входах
    priority_display_name: str = "ad, bitrix, local"
    priority_email: str = "ad, bitrix, local"
    priority_title: str = "bitrix, ad, local"
    priority_department: str = "bitrix, ad, local"
    priority_phone: str = "bitrix, ad, local"
    priority_avatar: str = "local, bitrix, ad"

    @field_validator("portal_url")
    @classmethod
    def _portal(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @field_validator("priority_display_name", "priority_email", "priority_title", "priority_department", "priority_phone", "priority_avatar")
    @classmethod
    def _prio(cls, v: str) -> str:
        parts = [p.strip().lower() for p in (v or "").replace(";", ",").split(",") if p.strip()]
        bad = [p for p in parts if p not in ("local", "ad", "bitrix")]
        if bad or not parts:
            raise ValueError("Приоритет: источники через запятую из «local, ad, bitrix»")
        return ", ".join(dict.fromkeys(parts))

    @model_validator(mode="after")
    def _enabled_needs_addresses(self) -> "Bitrix24Settings":
        if self.enabled:
            from ..profiles.bitrix import webhook_ok  # noqa: PLC0415

            if not self.portal_url or not self.webhook_url:
                raise ValueError("Для включения укажите адрес портала и webhook")
            if self.portal_url.startswith("http://") and not self.allow_http:
                raise ValueError("Разрешён только https:// (http — лишь при явном «allow_http»)")
            problem = webhook_ok(self.portal_url, self.webhook_url)
            if problem:
                raise ValueError(problem)
        return self


class ApiSettings(_Group):
    """Публичный API для интеграций (`/api/public/v1`): выключен, пока администратор его не включит; ограничения частоты — запросов в минуту на сервисную учётную запись."""

    enabled: bool = False
    rate_read: int = Field(default=600, ge=1, le=100000)          # чтение (GET)
    rate_write: int = Field(default=120, ge=1, le=100000)         # изменения (POST/PATCH/DELETE)
    rate_ai: int = Field(default=10, ge=1, le=10000)              # запуск генерации протоколов, резюме и карт
    rate_download: int = Field(default=30, ge=1, le=10000)        # выдача ссылок и скачивание файлов
    log_retention_days: int = Field(default=30, ge=1, le=3650)
    max_page_size: int = Field(default=200, ge=10, le=1000)
    # события (webhooks)
    webhook_max_attempts: int = Field(default=8, ge=1, le=20)             # попыток доставки одного события, затем «не доставлено» (вручную можно повторить)
    webhook_timeout_s: int = Field(default=10, ge=1, le=60)
    webhook_degraded_after: int = Field(default=5, ge=1, le=100)          # подряд неудачных попыток → статус «деградация»
    webhook_disable_after: int = Field(default=20, ge=2, le=1000)         # подряд неудачных попыток → получатель отключается до ручного включения
    webhook_use_corporate_ca: bool = False                                # проверять сертификат получателя по корпоративному УЦ (LDAP_CA_FILE), если получатель во внутренней сети
    webhook_allow_http: bool = False                                      # http:// у получателя (только для изолированных сетей)
    webhook_allow_hosts: str = Field(default="", max_length=2000)         # политика on-prem: узлы и сети через запятую, куда внутренние адреса всё же разрешены (по умолчанию внутренние запрещены)
    webhook_retention_days: int = Field(default=14, ge=1, le=365)
    # задачи, ссылки, идемпотентность
    jobs_concurrency: int = Field(default=1, ge=1, le=4)                  # одновременно выполняемых задач генерации (нагрузка на языковую модель)
    download_url_ttl_s: int = Field(default=300, ge=30, le=3600)
    idempotency_ttl_hours: int = Field(default=24, ge=1, le=168)

    @field_validator("webhook_allow_hosts")
    @classmethod
    def _allow_hosts(cls, v: str) -> str:
        from ..publicapi.ssrf import parse_allow  # noqa: PLC0415

        parse_allow(v)                    # некорректная запись — ошибка сохранения, а не молчаливый пропуск
        return v.strip()

    @model_validator(mode="after")
    def _thresholds(self) -> "ApiSettings":
        if self.webhook_disable_after <= self.webhook_degraded_after:
            raise ValueError("Отключение получателя должно наступать позже, чем «деградация»: увеличьте порог отключения")
        return self


class ChatSettings(_Group):
    """Корпоративные чаты (вкладка «Чаты» в верхнем меню): сроки хранения переписки, пределы, присутствие «в сети» и голосовая диктовка через ASR.
    Вложения подчиняются общим правилам «Вложения чата» (размер, типы, хранилище)."""

    enabled: bool = True
    retention_days: int = Field(default=0, ge=0, le=3650)            # 0 — хранить без срока; иначе сообщения и файлы старше удаляются
    max_message_chars: int = Field(default=4000, ge=200, le=20000)
    max_group_members: int = Field(default=300, ge=3, le=2000)
    messages_per_minute: int = Field(default=40, ge=5, le=600)       # на одного пользователя по всем чатам
    presence_enabled: bool = True                                    # показывать «в сети» (каждый может скрыть свой статус в настройках чатов)
    dictation_enabled: bool = True
    dictation_max_seconds: int = Field(default=120, ge=10, le=600)   # одна диктовка
    dictation_max_concurrent: int = Field(default=4, ge=1, le=50)    # одновременно на сервер: распознавание встреч важнее


class DesktopChannelSettings(_Group):
    """Корпоративный канал обновлений приложения Windows: откуда брать подписанные выпуски издателя и каким ключом проверять их подпись.
    Ключ — ОТКРЫТЫЙ (Ed25519, base64; при смене ключа — старый и новый через запятую); закрытый ключ обновлений сюда не вводится никогда."""

    feed_url: str = "https://github.com/calleograph/peregovorka/releases/download/desktop-channel/update.json"
    pubkeys: str = ""

    @field_validator("feed_url")
    @classmethod
    def _feed(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"https://[^\s]+", v):
            raise ValueError("Адрес канала издателя — https://…/update.json")
        return v

    @field_validator("pubkeys")
    @classmethod
    def _keys(cls, v: str) -> str:
        keys = [k for k in re.split(r"[\s,]+", v.strip()) if k]
        for k in keys:
            try:
                ok = len(base64.b64decode(k, validate=True)) == 32
            except ValueError:
                ok = False
            if not ok:
                raise ValueError("Открытый ключ обновлений — 32 байта Ed25519 в base64 (как DESKTOP_UPDATE_PUBKEY)")
        return ",".join(keys)


GROUPS: dict[str, type[_Group]] = {
    "desktop_channel": DesktopChannelSettings,
    "chats": ChatSettings,
    "api": ApiSettings,
    "bitrix24": Bitrix24Settings,
    "privacy": PrivacySettings,
    "site": SiteSettings,
    "storage": StorageSettings,
    "audio_storage": AudioStorageSettings,
    "chat_files": ChatFilesSettings,
    "anonymizer": AnonymizerSettings,
    "llm": LlmSettings,
    "protocol": ProtocolSettings,
    "screen": ScreenSettings,
    "general": GeneralSettings,
    "asr": AsrModelSettings,
    "journal": JournalSettings,
    "access": AccessSettings,
    "setup": SetupSettings,
    "mail_policy": MailPolicySettings,
    "storage_sync": StorageSyncSettings,
    "autoupdate": AutoUpdateSettings,
    "auto_backup": AutoBackupSettings,
    "auth_security": AuthSecuritySettings,
    "multifactor": MultifactorSettings,
    "captcha": CaptchaSettings,
    "login_protection": LoginProtectionSettings,
    "net_trust": NetTrustSettings,
    "ip_access": IpAccessSettings,
    "waf": WafSettings,
    "security_log": SecurityLogSettings,
    "profile_policy": ProfilePolicySettings,
    "outlook": OutlookSettings,
    "sip_policy": SipPolicySettings,
    "video": VideoSettings,
    "live": LiveSettings,
}


class SettingsService:
    """Настройки читаются почти в каждом запросе: расшифрованные значения групп кэшируются в памяти процесса на `ttl` секунд (по умолчанию 3) и сбрасываются при любой записи
    в этом процессе. Другие экземпляры backend видят изменение не позже чем через `ttl`. Кэш снимает с PostgreSQL и процессора по 3–5 запросов на каждый HTTP-запрос."""

    def __init__(self, secretbox: SecretBox | None, ttl: float = 3.0):
        self._box = secretbox
        self._ttl = max(0.0, ttl)
        self._cache: dict[str, tuple[float, dict]] = {}

    def invalidate(self, group: str | None = None) -> None:
        if group is None:
            self._cache.clear()
        else:
            self._cache.pop(group, None)

    @property
    def box(self) -> SecretBox | None:
        return self._box

    # ----------------------------------------------------------------- низкий уровень
    async def _rows(self, db: AsyncSession, group: str) -> dict[str, AppSetting]:
        rows = (await db.execute(select(AppSetting).where(AppSetting.key.like(f"{group}.%")))).scalars().all()
        return {r.key[len(group) + 1:]: r for r in rows}

    def _decode(self, row: AppSetting) -> Any:
        if row.is_secret:
            if not row.value:
                return ""
            if self._box is None:
                raise SettingsError("APP_MASTER_KEY не задан — секреты недоступны")
            try:
                return self._box.decrypt(row.value, aad=row.key.encode())
            except SecretBoxError as exc:
                raise SettingsError(f"Не удалось расшифровать {row.key}: {exc}") from None
        return json.loads(row.value)

    # --------------------------------------------------------------------- чтение
    async def get(self, db: AsyncSession, group: str) -> _Group:
        """Группа целиком, СЕКРЕТЫ В ОТКРЫТОМ ВИДЕ — только для серверного использования."""
        model = GROUPS[group]
        hit = self._cache.get(group)
        if hit is not None and self._ttl and time.monotonic() - hit[0] < self._ttl:
            data = dict(hit[1])
        else:
            rows = await self._rows(db, group)
            data = {}
            for name, row in rows.items():
                if name in model.model_fields:
                    try:
                        data[name] = self._decode(row)
                    except SettingsError:
                        if name in model.SECRETS:
                            data[name] = ""
                        else:
                            raise
            if self._ttl:
                self._cache[group] = (time.monotonic(), dict(data))
        try:
            return model(**data)
        except ValueError:
            # сохранённые значения устарели относительно схемы — берём допустимые по одному
            ok = {}
            for k, v in data.items():
                try:
                    model(**{k: v})
                    ok[k] = v
                except ValueError:
                    continue
            return model.model_construct(**{**model().model_dump(), **ok})

    async def public(self, db: AsyncSession, group: str) -> dict:
        """Для админки/UI: секреты заменены на {name}_set: bool."""
        model = GROUPS[group]
        obj = await self.get(db, group)
        out = obj.model_dump()
        for name in model.SECRETS:
            out[f"{name}_set"] = bool(out.pop(name, ""))
        return out

    # --------------------------------------------------------------------- запись
    async def preview(self, db: AsyncSession, group: str, patch: dict) -> _Group:
        """Результат применения patch с валидацией — БЕЗ сохранения."""
        model = GROUPS[group]
        unknown = [k for k in patch if k not in model.model_fields]
        if unknown:
            raise SettingsError(f"Неизвестные поля: {', '.join(unknown)}")
        current = (await self.get(db, group)).model_dump()
        merged = dict(current)
        for k, v in patch.items():
            if k in model.SECRETS and v is None:
                continue  # None = «не менять»
            merged[k] = v
        try:
            model.merge_hint(merged, patch, current)
            return model(**merged)
        except ValueError as exc:
            raise SettingsError(_first_error(exc)) from None

    async def update(self, db: AsyncSession, group: str, patch: dict, *, actor: str) -> list[str]:
        """Применяет частичное обновление, валидируя группу целиком. Возвращает имена изменённых полей."""
        model = GROUPS[group]
        new = await self.preview(db, group, patch)
        rows = await self._rows(db, group)
        changed: list[str] = []
        for name, raw in [*patch.items(), *((n, True) for n in model.derived_fields(patch) if n not in patch)]:
            if name in model.SECRETS and raw is None:
                continue
            val = getattr(new, name)
            key = f"{group}.{name}"
            is_secret = name in model.SECRETS
            if is_secret and val and self._box is None:
                raise SettingsError("APP_MASTER_KEY не задан — секреты сохранить нельзя")
            row = rows.get(name)
            if is_secret:
                stored = self._box.encrypt(val, aad=key.encode()) if val else ""
                same = row is not None and val == self._safe_secret(row)
            else:
                stored = json.dumps(val, ensure_ascii=False)
                same = row is not None and row.value == stored
            if same:
                continue
            if row is None:
                db.add(AppSetting(key=key, value=stored, is_secret=is_secret, updated_by=actor))
            else:
                row.value, row.updated_by, row.updated_at = stored, actor, utcnow()
            changed.append(name)
        await db.commit()
        self.invalidate(group)
        return changed

    def _safe_secret(self, row: AppSetting) -> str:
        try:
            return self._decode(row) if row.value else ""
        except SettingsError:
            return "\0"


def _first_error(exc: ValueError) -> str:
    errs = getattr(exc, "errors", None)
    if callable(errs):
        e = errs()[0]
        msg = str(e.get("msg", "")).removeprefix("Value error, ")
        loc = ".".join(str(x) for x in e.get("loc", ()))
        return msg if (not loc or msg.startswith(f"{loc}:")) else f"{loc}: {msg}"
    return str(exc)
