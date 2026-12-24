"""Исходящая почта: профили SMTP, отправка и пошаговая диагностика.

Минимальный современный набор для SMTP-relay (Exchange и обычные серверы): адрес и порт, защита None / STARTTLS / SSL-TLS, аутентификация
(нет / логин и пароль / Windows NTLM для Microsoft Exchange), адрес и имя отправителя, таймаут. Пароль хранится зашифрованно (как остальные служебные пароли) и обратно не отдаётся.
Проверка сертификата сервера почты — по системным CA и по набору CA из раздела «Сертификаты (CA)»; отключить её можно только явной настройкой профиля.

NTLM (SMTP AUTH NTLM): только NTLMv2 и только по защищённому каналу (STARTTLS или SSL/TLS); реализация — pyspnego (чистый Python, уже в проекте для EWS),
готовое сообщение проверяется до отправки: NTLMv1 не отправляется никогда, даже если окружение понизило уровень совместимости. Данные обмена в журнал не пишутся.

Ошибки классифицируются по этапам: dns → connect → tls/certificate → auth → sender/recipient → data. Текст ошибки не содержит секретов.
"""
from __future__ import annotations

import base64
import email.utils
import logging
import re
import smtplib
import socket
import ssl
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MailProfile, utcnow
from .ca_bundle import CaBundleService
from .settings import SettingsError, SettingsService

log = logging.getLogger("app.mail")
logging.getLogger("spnego").setLevel(logging.WARNING)   # библиотека пишет в DEBUG содержимое NTLM-сообщений; здесь и в logging_setup.configure_logging это закрыто

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.[A-Za-z]{2,63}$|^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]{1,63}$")
SECURITY = ("none", "starttls", "ssl")
AUTH_TYPES = ("none", "login", "ntlm")
LOGIN_MECHANISMS = ("CRAM-MD5", "PLAIN", "LOGIN")       # то, что умеет smtplib.login()
DEFAULT_PORTS = {"none": 25, "starttls": 587, "ssl": 465}


def valid_email(addr: str) -> bool:
    addr = (addr or "").strip()
    return 3 <= len(addr) <= 320 and "\n" not in addr and "\r" not in addr and bool(EMAIL_RE.match(addr))


class MailError(Exception):
    """Ошибка отправки: stage — этап, transient — стоит ли повторять."""

    def __init__(self, stage: str, message: str, transient: bool = False):
        super().__init__(message)
        self.stage, self.message, self.transient = stage, message, transient

    def short(self) -> str:
        return f"{self.stage}: {self.message}"[:600]


@dataclass
class SmtpConfig:
    host: str
    port: int
    security: str
    auth_type: str
    username: str
    password: str = field(default="", repr=False)
    from_address: str = ""
    from_name: str = ""
    timeout: int = 15
    verify_cert: bool = True
    ca_file: str = ""


def server_text(raw, cfg: SmtpConfig | None = None, limit: int = 300) -> str:
    """Безопасно декодированный текст ответа SMTP-сервера (smtp_error / response): например, «5.7.60 SMTP; Client does not have permissions to send as this sender».
    Именно он объясняет отказ — одного кода 550 недостаточно. Управляющие символы убираются, пробелы сворачиваются, длина ограничена; пароль подключения
    (на случай, если сервер повторил его в ответе) вырезается. Тело и вложения письма сюда не попадают никогда."""
    if raw is None:
        return ""
    if isinstance(raw, (bytes, bytearray)):
        for enc in ("utf-8", "cp1251"):
            try:
                text = bytes(raw).decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = bytes(raw).decode("latin-1", "replace")
    else:
        text = str(raw)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if cfg is not None and len(cfg.password) >= 4:
        text = text.replace(cfg.password, "***")
    return text[:limit]


def _with_reply(base: str, code, raw, cfg: SmtpConfig) -> str:
    reply = server_text(raw, cfg)
    # ответ сервера обычно уже начинается с расширенного кода («5.7.60 …»); код SMTP показываем перед ним
    return f"{base} Ответ сервера: {code} {reply}." if reply else f"{base} (код {code})."


def classify(exc: Exception, cfg: SmtpConfig) -> MailError:
    """Понятная причина по типу исключения smtplib/ssl/socket. Секреты в сообщение не попадают."""
    if isinstance(exc, MailError):
        return exc
    if isinstance(exc, socket.gaierror):
        return MailError("dns", f"имя «{cfg.host}» не найдено в DNS. Проверьте адрес сервера почты и DNS на сервере приложения.", True)
    if isinstance(exc, ssl.SSLCertVerificationError):
        reason = (getattr(exc, "verify_message", "") or str(exc)).lower()
        hint = ("имя сервера не совпадает с сертификатом" if "hostname" in reason or "match" in reason else "сертификат просрочен" if "expired" in reason
                else "цепочка не доверена — загрузите корневой сертификат CA в разделе «Сертификаты (CA)»")
        return MailError("certificate", f"проверка сертификата сервера почты не пройдена: {hint}.")
    if isinstance(exc, ssl.SSLError):
        return MailError("tls", f"не удалось установить защищённое соединение ({type(exc).__name__}). Проверьте режим защиты и порт: SSL/TLS — обычно 465, STARTTLS — 587 или 25.")
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return MailError("auth", _with_reply("сервер отклонил логин или пароль.", exc.smtp_code, exc.smtp_error, cfg))
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return MailError("tls" if "starttls" in str(exc).lower() else "auth", f"сервер не поддерживает требуемую возможность: {str(exc)[:120]}.")
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MailError("sender_rejected", _with_reply(f"адрес отправителя отклонён сервером. Разрешите этому узлу отправку от {cfg.from_address}.", exc.smtp_code, exc.smtp_error, cfg), exc.smtp_code < 500)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = sorted({v[0] for v in exc.recipients.values()})
        replies = list(dict.fromkeys(server_text(v[1], cfg, 200) for v in exc.recipients.values() if len(v) > 1 and v[1]))   # адреса получателей в сообщение не включаем
        text = _with_reply("адрес получателя отклонён сервером. Проверьте адрес и правила relay.", codes[0] if codes else "?", replies[0] if replies else None, cfg)
        if len(replies) > 1:
            text += " Другие ответы: " + "; ".join(replies[1:3]) + "."
        return MailError("recipient_rejected", text, bool(codes) and max(codes) < 500)
    if isinstance(exc, smtplib.SMTPDataError):
        return MailError("data", _with_reply("сервер не принял письмо.", exc.smtp_code, exc.smtp_error, cfg), exc.smtp_code < 500)
    if isinstance(exc, smtplib.SMTPResponseException):
        return MailError("smtp", _with_reply("сервер вернул ошибку.", exc.smtp_code, exc.smtp_error, cfg), exc.smtp_code < 500)
    if isinstance(exc, (smtplib.SMTPServerDisconnected, ConnectionError)):
        return MailError("connect", "сервер закрыл соединение. Проверьте режим защиты (SSL/TLS и STARTTLS путают чаще всего) и порт.", True)
    if isinstance(exc, smtplib.SMTPException):
        # SMTPException — подкласс OSError: без этой ветки «No suitable authentication method found» превращалась в «нет соединения с сервером»
        if "authentication" in str(exc).lower() or "auth" in str(exc).lower().split():
            return MailError("auth", "сервер не предлагает ни одного способа входа, который поддерживает выбранная аутентификация. Откройте проверку соединения: там перечислены способы, объявленные сервером.")
        return MailError("smtp", f"ошибка SMTP ({type(exc).__name__}).", True)
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return MailError("connect", f"сервер {cfg.host}:{cfg.port} не ответил за {cfg.timeout} с. Проверьте порт и межсетевой экран.", True)
    if isinstance(exc, OSError):
        return MailError("connect", f"нет соединения с {cfg.host}:{cfg.port} ({exc.strerror or type(exc).__name__}). Проверьте порт и межсетевой экран.", True)
    return MailError("smtp", f"{type(exc).__name__}", True)


def _context(cfg: SmtpConfig) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if cfg.ca_file:
        try:
            ctx.load_verify_locations(cafile=cfg.ca_file)
        except (OSError, ssl.SSLError):
            pass
    if not cfg.verify_cert:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def auth_methods(server) -> list[str] | None:
    """Способы входа, объявленные сервером в последнем EHLO (верхний регистр); [] — AUTH не объявлен; None — узнать нельзя (подмена в тестах)."""
    feats = getattr(server, "esmtp_features", None)
    if not isinstance(feats, dict):
        return None
    return [m.upper() for m in str(feats.get("auth", "")).split()]


def _methods_text(methods: list[str] | None) -> str:
    return "не объявлены" if not methods else ", ".join(methods)


def _auth_hint(cfg: SmtpConfig, offered: list[str], starttls_offered: bool) -> str:
    """Что делать, если сервер не предлагает нужного способа входа."""
    parts = []
    if "NTLM" in offered and cfg.auth_type != "ntlm":
        parts.append("Для Microsoft Exchange выберите способ «Windows NTLM (Microsoft Exchange)».")
    if cfg.security == "none" and starttls_offered:
        parts.append("Включите защиту STARTTLS: многие серверы (в том числе Exchange) предлагают логин и пароль только после перехода на TLS.")
    elif not offered:
        parts.append("Проверьте, что на этом порту и в этом режиме защиты на сервере включена аутентификация (для Exchange — соответствующий коннектор приёма).")
    return " ".join(parts)


def _require_login_mechanism(server, cfg: SmtpConfig) -> None:
    offered = auth_methods(server)
    if offered is None or any(m in offered for m in LOGIN_MECHANISMS):
        return
    hint = _auth_hint(cfg, offered, "starttls" in (getattr(server, "esmtp_features", None) or {}))
    raise MailError("auth", f"способы входа, объявленные сервером: {_methods_text(offered)}; «Логин и пароль» работает с PLAIN, LOGIN и CRAM-MD5. {hint}".strip())


def ntlm_message_type(token: bytes) -> int | None:
    return int.from_bytes(token[8:12], "little") if len(token) >= 12 and token[:8] == b"NTLMSSP\x00" else None


def ntlm_is_v2_authenticate(token: bytes) -> bool:
    """True, если сообщение Authenticate (Type 3) содержит ответ NTLMv2: NT-ответ длиннее 24 байт и начинается блоком версии 0x0101 после NTProofStr (16 байт).
    NTLMv1 — это ровно 24 байта; такое сообщение не отправляется никогда (понижение уровня совместимости, LM_COMPAT_LEVEL < 3, подмена сервера и т. п.)."""
    if ntlm_message_type(token) != 3 or len(token) < 28:
        return False
    nt_len = int.from_bytes(token[20:22], "little")
    nt_off = int.from_bytes(token[24:28], "little")
    blob = token[nt_off:nt_off + nt_len] if nt_off + nt_len <= len(token) else b""
    return nt_len > 24 and len(blob) == nt_len and blob[16:18] == b"\x01\x01"


def _ntlm_login(server, cfg: SmtpConfig) -> None:
    """SMTP AUTH NTLM: AUTH NTLM → 334 → Type 1 → 334 Type 2 → Type 3 → 235. Только NTLMv2; данные обмена не логируются и в текст ошибок не попадают."""
    offered = auth_methods(server)
    if offered is not None and "NTLM" not in offered:
        hint = _auth_hint(cfg, offered, False)
        raise MailError("auth", f"сервер не предлагает NTLM; способы входа, объявленные сервером: {_methods_text(offered)}. {hint}".strip())
    if not cfg.username or not cfg.password:
        raise MailError("auth", "для NTLM укажите имя пользователя (ДОМЕН\\логин или логин@домен) и пароль.")
    try:
        import spnego  # noqa: PLC0415 — pyspnego входит в проект (EWS, SMB)
        ctx = spnego.client(cfg.username, cfg.password, hostname=cfg.host, service="SMTP", protocol="ntlm", options=spnego.NegotiateOptions.use_ntlm)
        type1 = ctx.step()
    except Exception as exc:  # noqa: BLE001
        raise MailError("auth", f"не удалось начать NTLM-обмен ({type(exc).__name__}). Проверьте имя пользователя: ДОМЕН\\логин или логин@домен.") from None

    def expect(step: str, got: tuple[int, bytes], codes: tuple[int, ...]) -> bytes:
        code, resp = got
        if code in codes:
            return resp
        if code in (535, 530, 534, 454) or (code == 501 and step == "Authenticate"):
            raise MailError("auth", _with_reply("сервер отклонил учётные данные NTLM. Проверьте имя пользователя (ДОМЕН\\логин или логин@домен), пароль и права учётной записи на отправку.", code, resp, cfg))
        raise MailError("auth", _with_reply(f"сервер не принял шаг NTLM «{step}».", code, resp, cfg), code < 500)

    expect("AUTH NTLM", server.docmd("AUTH", "NTLM"), (334,))
    resp = expect("Negotiate", server.docmd(base64.b64encode(type1 or b"").decode("ascii")), (334,))
    try:
        challenge = base64.b64decode(resp.strip(), validate=True)
    except ValueError:
        raise MailError("auth", "сервер прислал некорректный ответ NTLM.") from None
    if ntlm_message_type(challenge) != 2:
        raise MailError("auth", "сервер прислал ответ, который не является NTLM-вызовом (Type 2).")
    try:
        type3 = ctx.step(challenge)
    except Exception as exc:  # noqa: BLE001
        raise MailError("auth", f"не удалось выполнить NTLM-обмен ({type(exc).__name__}).") from None
    if not type3 or not ntlm_is_v2_authenticate(type3):
        raise MailError("auth", "NTLM-ответ не является NTLMv2 (сервер или настройки окружения требуют устаревший NTLMv1). NTLMv1 небезопасен и не используется; "
                                "включите NTLMv2 на стороне сервера почты.")
    expect("Authenticate", server.docmd(base64.b64encode(type3).decode("ascii")), (235,))


def _open(cfg: SmtpConfig, steps: list[dict] | None = None) -> smtplib.SMTP:
    """Соединение, защита и вход. `steps` — для пошаговой проверки."""
    def mark(stage: str, ok: bool, message: str):
        if steps is not None:
            steps.append({"stage": stage, "ok": ok, "message": message})

    try:
        found = socket.getaddrinfo(cfg.host, cfg.port, type=socket.SOCK_STREAM)
        mark("dns", True, f"Имя «{cfg.host}» найдено: {', '.join(dict.fromkeys(str(a[4][0]) for a in found))}.")
    except OSError as exc:
        raise classify(exc, cfg) from None
    ctx = _context(cfg)
    try:
        server: smtplib.SMTP = (smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=cfg.timeout, context=ctx) if cfg.security == "ssl"
                                else smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout))
        mark("connect", True, f"Соединение с {cfg.host}:{cfg.port} установлено.")
        if cfg.security == "ssl":
            mark("tls", True, "SSL/TLS: сертификат сервера проверен." if cfg.verify_cert else "SSL/TLS: проверка сертификата отключена в настройках профиля.")
        server.ehlo()
        before = auth_methods(server)
        if cfg.security == "starttls":
            server.starttls(context=ctx)
            server.ehlo()
            mark("tls", True, "STARTTLS: сертификат сервера проверен." if cfg.verify_cert else "STARTTLS: проверка сертификата отключена в настройках профиля.")
        after = auth_methods(server)
        if cfg.auth_type != "none" and after is not None:
            # способы входа сервер нередко объявляет по-разному до и после перехода на TLS — показываем оба списка
            mark("auth_methods", True, f"Способы входа, объявленные сервером: {_methods_text(after)}" + (f" (до STARTTLS: {_methods_text(before)})" if cfg.security == "starttls" else "."))
        if cfg.auth_type == "login":
            _require_login_mechanism(server, cfg)
            server.login(cfg.username, cfg.password)
            mark("auth", True, "Вход выполнен.")
        elif cfg.auth_type == "ntlm":
            _ntlm_login(server, cfg)
            mark("auth", True, "Вход выполнен (Windows NTLMv2).")
        else:
            mark("auth", None, "Без аутентификации (relay по адресу).")  # type: ignore[arg-type]
        return server
    except Exception as exc:  # noqa: BLE001
        err = classify(exc, cfg)
        mark(err.stage, False, err.message)
        raise err from None


def check_connection(cfg: SmtpConfig) -> dict:
    steps: list[dict] = []
    try:
        s = _open(cfg, steps)
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "stages": steps}
    except MailError as err:
        return {"ok": False, "stages": steps, "stage": err.stage, "message": err.message}


def build_message(cfg: SmtpConfig, to: str, subject: str, text: str, attachments: list[tuple[str, str, bytes]] | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((cfg.from_name, cfg.from_address)) if cfg.from_name else cfg.from_address
    msg["To"] = to
    msg["Subject"] = subject.replace("\r", " ").replace("\n", " ")[:300]
    msg["Date"] = email.utils.formatdate(localtime=False)
    msg["Message-ID"] = email.utils.make_msgid(domain=(cfg.from_address.rsplit("@", 1)[-1] or "localhost"))
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(text)
    for name, mime, data in attachments or []:
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=name)
    return msg


def send(cfg: SmtpConfig, msg: EmailMessage) -> None:
    """Блокирующая отправка (вызывать в потоке)."""
    server = _open(cfg)
    try:
        server.send_message(msg, from_addr=cfg.from_address, to_addrs=[msg["To"]])
    except Exception as exc:  # noqa: BLE001
        raise classify(exc, cfg) from None
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            pass


class MailService:
    def __init__(self, svc: SettingsService, ca: CaBundleService):
        self._svc = svc
        self._ca = ca

    # ------------------------------------------------------------------------- секрет
    def _aad(self, pid) -> bytes:
        return f"mail_profile.{pid}".encode()

    def _encrypt(self, pid, secret: str) -> str:
        if not secret:
            return ""
        if self._svc.box is None:
            raise SettingsError("APP_MASTER_KEY не задан — пароль сохранить нельзя")
        return self._svc.box.encrypt(secret, aad=self._aad(pid))

    def _decrypt(self, r: MailProfile) -> str:
        if not r.secret_enc or self._svc.box is None:
            return ""
        try:
            return self._svc.box.decrypt(r.secret_enc, aad=self._aad(r.id))
        except Exception:  # noqa: BLE001
            return ""

    def config(self, r: MailProfile) -> SmtpConfig:
        return SmtpConfig(host=r.host, port=r.port, security=r.security, auth_type=r.auth_type, username=r.username, password=self._decrypt(r),
                          from_address=r.from_address, from_name=r.from_name, timeout=r.timeout_s, verify_cert=r.verify_cert, ca_file=self._ca.current_path())

    # ---------------------------------------------------------------------- проверка
    @staticmethod
    def _clean(data: dict, *, current: MailProfile | None, partial: bool) -> dict:
        g = lambda k, d=None: data[k] if k in data else (getattr(current, k) if current is not None else d)  # noqa: E731
        out: dict = {}
        if not partial or "name" in data:
            name = str(g("name", "")).strip()
            if not name or len(name) > 120:
                raise SettingsError("Название профиля: 1–120 символов")
            out["name"] = name
        if not partial or "host" in data:
            host = re.sub(r"^smtps?://", "", str(g("host", "")).strip(), flags=re.I).split("/")[0]
            if not _HOST.match(host):
                raise SettingsError("Сервер: имя или IP без схемы и слэшей (например, smtp.example.local)")
            out["host"] = host
        if not partial or "security" in data:
            sec = str(g("security", "starttls"))
            if sec not in SECURITY:
                raise SettingsError("Защита соединения: none, starttls или ssl")
            out["security"] = sec
        if not partial or "port" in data or "security" in data:
            sec = out.get("security", g("security", "starttls"))
            try:
                port = int(g("port", None) or DEFAULT_PORTS[sec])
            except (TypeError, ValueError):
                raise SettingsError("Порт: число от 1 до 65535") from None
            if not 1 <= port <= 65535:
                raise SettingsError("Порт: число от 1 до 65535")
            out["port"] = port
        if not partial or "auth_type" in data:
            at = str(g("auth_type", "none"))
            if at not in AUTH_TYPES:
                raise SettingsError("Аутентификация: none, login или ntlm")
            out["auth_type"] = at
        if not partial or "username" in data:
            out["username"] = str(g("username", "") or "").strip()[:320]
        if not partial or "from_address" in data:
            fa = str(g("from_address", "")).strip()
            if not valid_email(fa):
                raise SettingsError("Адрес отправителя: корректный email (например, noreply@example.local)")
            out["from_address"] = fa
        if not partial or "from_name" in data:
            fn = str(g("from_name", "") or "").strip()
            if len(fn) > 200 or re.search(r"[\r\n<>]", fn):
                raise SettingsError("Имя отправителя: до 200 символов, без переводов строки и <>")
            out["from_name"] = fn
        if not partial or "timeout_s" in data:
            try:
                t = int(g("timeout_s", 15))
            except (TypeError, ValueError):
                raise SettingsError("Таймаут: число секунд от 3 до 120") from None
            if not 3 <= t <= 120:
                raise SettingsError("Таймаут: от 3 до 120 секунд")
            out["timeout_s"] = t
        if not partial or "verify_cert" in data:
            out["verify_cert"] = bool(g("verify_cert", True))
        at_final = out.get("auth_type", g("auth_type", "none"))
        if at_final in ("login", "ntlm") and not out.get("username", g("username", "")):
            raise SettingsError("Для входа по логину укажите имя пользователя")
        if at_final == "ntlm" and out.get("security", g("security", "starttls")) == "none":
            # NTLM без шифрования канала открывает обмен для перехвата и ретрансляции: разрешается только по STARTTLS или SSL/TLS
            raise SettingsError("Windows NTLM допускается только при защите STARTTLS или SSL/TLS: выберите защиту соединения")
        return out

    def _public(self, r: MailProfile) -> dict:
        return {"id": str(r.id), "name": r.name, "host": r.host, "port": r.port, "security": r.security, "auth_type": r.auth_type, "username": r.username,
                "secret_set": bool(r.secret_enc), "from_address": r.from_address, "from_name": r.from_name, "timeout_s": r.timeout_s,
                "verify_cert": r.verify_cert, "is_active": r.is_active}

    # ------------------------------------------------------------------------- CRUD
    async def list(self, db: AsyncSession) -> list[dict]:
        rows = (await db.execute(select(MailProfile).order_by(MailProfile.name))).scalars().all()
        return [self._public(r) for r in rows]

    async def row(self, db: AsyncSession, pid: str) -> MailProfile:
        try:
            r = await db.get(MailProfile, uuid.UUID(str(pid)))
        except ValueError:
            r = None
        if r is None:
            raise SettingsError("Профиль почты не найден")
        return r

    async def active(self, db: AsyncSession) -> MailProfile | None:
        return (await db.execute(select(MailProfile).where(MailProfile.is_active.is_(True)))).scalars().first()

    async def create(self, db: AsyncSession, data: dict, secret: str) -> dict:
        clean = self._clean(data, current=None, partial=False)
        if clean["auth_type"] in ("login", "ntlm") and not secret:
            raise SettingsError("Для входа по логину укажите пароль")
        if (await db.execute(select(MailProfile.id).where(MailProfile.name == clean["name"]))).first():
            raise SettingsError("Профиль с таким названием уже есть")
        pid = uuid.uuid4()
        first = await self.active(db) is None
        r = MailProfile(id=pid, secret_enc=self._encrypt(pid, secret) if clean["auth_type"] in ("login", "ntlm") else "", is_active=first, **clean)
        db.add(r)
        await db.flush()
        return self._public(r)

    async def update(self, db: AsyncSession, pid: str, data: dict, secret: str | None) -> dict:
        r = await self.row(db, pid)
        clean = self._clean(data, current=r, partial=True)
        if "name" in clean and clean["name"] != r.name and (await db.execute(select(MailProfile.id).where(MailProfile.name == clean["name"]))).first():
            raise SettingsError("Профиль с таким названием уже есть")
        for k, v in clean.items():
            setattr(r, k, v)
        if r.auth_type == "none":
            r.secret_enc = ""
        elif secret is not None:
            if secret == "":
                raise SettingsError("Пароль нельзя оставить пустым. Чтобы не менять пароль, не заполняйте поле; чтобы удалить — выберите «без аутентификации»")
            r.secret_enc = self._encrypt(r.id, secret)
        elif not r.secret_enc:
            raise SettingsError("Для входа по логину укажите пароль")
        r.updated_at = utcnow()
        await db.flush()
        return self._public(r)

    async def delete(self, db: AsyncSession, pid: str) -> MailProfile:
        r = await self.row(db, pid)
        await db.delete(r)
        await db.flush()
        if r.is_active:   # активным становится любой оставшийся профиль, чтобы почта не отключилась молча
            nxt = (await db.execute(select(MailProfile).order_by(MailProfile.created_at))).scalars().first()
            if nxt is not None:
                nxt.is_active = True
        return r

    async def activate(self, db: AsyncSession, pid: str) -> dict:
        r = await self.row(db, pid)
        await db.execute(update(MailProfile).values(is_active=False))
        r.is_active = True
        await db.flush()
        return self._public(r)
