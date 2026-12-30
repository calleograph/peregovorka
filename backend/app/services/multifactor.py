"""MULTIFACTOR (multifactor.ru) — внешний второй фактор вместо встроенных кодов для выбранных сотрудников.

Порядок: пароль проверен → POST /access/requests → человек подтверждает вход на странице MULTIFACTOR → та возвращает браузер на `CALLBACK_PATH` с подписанным JWT →
токен проверен и погашен → сеанс получает ТОЛЬКО клиент, который вводил пароль (у него `challenge`).

Страница подтверждения может открыться не там, где вводили пароль: приложения Windows и Android открывают чужие адреса в браузере системы. Поэтому возврат с токеном сам сеанс не
открывает. Тот же браузер предъявляет `challenge` вместе с одноразовым кодом возврата и входит сразу; в другом браузере человек сначала видит, какое устройство входит, и соглашается —
иначе ссылку, подсунутую жертве, хватило бы для входа чужого устройства.

Отказ всегда закрытый: MULTIFACTOR недоступен, ключи неверны, секрет не расшифрован — входа нет. Перехода на встроенные коды или пароль без фактора нет.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import ssl
import time
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from cryptography.hazmat.primitives.hashes import SHA256

log = logging.getLogger("app.multifactor")

CALLBACK_PATH = "/api/v1/auth/multifactor/callback"
WAIT_S = 600                    # сколько ждём подтверждения; первый вход в MULTIFACTOR с привязкой телефона занимает несколько минут
LEEWAY_S = 60                   # допустимое расхождение часов
JWKS_TTL_S, JWKS_RETRY_S = 3600, 60
USER_REQUESTS, USER_WINDOW_S = 10, 600          # запросов на человека за окно: украденный пароль не превращается в поток уведомлений на телефон
NAME = "multifactor"

UNAVAILABLE = "Служба подтверждения MULTIFACTOR не отвечает. Войти без подтверждения нельзя: повторите через минуту или обратитесь к администратору."
MISCONFIGURED = "Подтверждение через MULTIFACTOR настроено неверно. Обратитесь к администратору."
EXPIRED = "Время подтверждения истекло. Войдите заново."


class MultifactorError(Exception):
    def __init__(self, code: str, message: str, status: int = 503, detail: str = ""):
        super().__init__(code)
        self.code, self.message, self.status, self.detail = code, message, status, detail       # detail — для журнала и администратора, не для входящего


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def applies(cfg, *, ad_guid: str, groups, local: bool = False) -> bool:
    """Подтверждает ли этот человек вход через MULTIFACTOR. Локальный администратор — только по отдельной отметке: это запасной вход, он не должен зависеть от внешней службы незаметно."""
    if cfg is None or not cfg.enabled:
        return False
    if local:
        return bool(cfg.local_admin)
    if cfg.scope == "all":
        return True
    mine = {g.lower() for g in groups}
    return any(m["subject_ref"].lower() in mine if m["subject_type"] == "group" else m["subject_ref"].lower() == (ad_guid or "").lower() for m in cfg.members)


def identity_of(cfg, *, sam: str, upn: str | None, email: str | None, local: bool = False) -> str:
    """Имя человека в MULTIFACTOR. Нужного поля в каталоге нет — отказ: подставить другое значит спросить подтверждение у кого-то ещё."""
    if local or cfg.identity == "login":
        return f"{cfg.netbios}\\{sam}" if cfg.netbios and not local else sam
    value = (upn if cfg.identity == "upn" else email) or ""
    if not value.strip():
        raise MultifactorError("mfa_no_identity", f"В вашей учётной записи не заполнено поле «{'UPN' if cfg.identity == 'upn' else 'Электронная почта'}», по которому вас узнаёт MULTIFACTOR. "
                                                  "Обратитесь к администратору.", 403)
    return value.strip()


class Multifactor:
    def __init__(self, redis, *, transport: httpx.AsyncBaseTransport | None = None, ca_file: str | None = None):
        self._r = redis
        self._transport = transport
        self._ca = ca_file
        self._jwks: dict[str, tuple[float, dict[str, dict]]] = {}
        self._jwks_lock = asyncio.Lock()

    # ------------------------------------------------------------------ API
    def _client(self) -> httpx.AsyncClient:
        ctx = ssl.create_default_context()
        if self._ca:
            try:                                        # корпоративный шлюз с проверкой TLS: его сертификат — в дополнение к общеизвестным, а не вместо них
                ctx.load_verify_locations(self._ca)
            except (OSError, ssl.SSLError):
                log.warning("Не удалось прочитать файл корпоративных сертификатов для MULTIFACTOR")
        return httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), verify=ctx, follow_redirects=False, transport=self._transport)

    async def _call(self, cfg, method: str, path: str, body: dict | None = None, *, auth: bool = True) -> httpx.Response:
        try:
            async with self._client() as c:
                return await c.request(method, cfg.api_url + path, json=body, auth=httpx.BasicAuth(cfg.api_key, cfg.api_secret) if auth else None)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise MultifactorError("mfa_unavailable", UNAVAILABLE, detail=f"{type(exc).__name__}: {exc}"[:300]) from None

    @staticmethod
    def _json(r: httpx.Response) -> dict:
        try:
            d = r.json()
        except ValueError:
            d = None
        return d if isinstance(d, dict) else {}

    async def _create(self, cfg, identity: str, callback: str) -> tuple[str, str]:
        if not (cfg.api_key and cfg.api_secret):
            raise MultifactorError("mfa_misconfigured", MISCONFIGURED, detail="не заданы API Key или API Secret (или секрет не расшифрован)")
        r = await self._call(cfg, "POST", "/access/requests", {"identity": identity, "language": "ru", "callback": {"action": callback, "target": "_self"}})
        d = self._json(r)
        said = str(d.get("message") or "")[:200]
        if r.status_code in (401, 403):
            raise MultifactorError("mfa_misconfigured", MISCONFIGURED, detail=f"MULTIFACTOR не принял ключи ресурса (HTTP {r.status_code}) {said}".strip())
        if r.status_code >= 500 or r.status_code == 429:
            raise MultifactorError("mfa_unavailable", UNAVAILABLE, detail=f"HTTP {r.status_code} {said}".strip())
        m = d.get("model") if isinstance(d.get("model"), dict) else {}
        rid, url = str(m.get("id") or ""), str(m.get("url") or "")
        if r.status_code != 200 or not d.get("success"):
            raise MultifactorError("mfa_rejected", f"MULTIFACTOR отклонил запрос{f': {said}' if said else ''}. Обратитесь к администратору.", 403, detail=f"HTTP {r.status_code} {said}".strip())
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,128}", rid) or urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise MultifactorError("mfa_unavailable", UNAVAILABLE, detail="непонятный ответ на создание запроса доступа")
        return rid, url

    # ------------------------------------------------------------------ запрос и его состояния: wait → confirmed → approved | denied
    async def begin(self, cfg, *, kind: str, who: str, identity: str, callback: str, data: dict) -> dict:
        """Запрос подтверждения. Возвращает challenge — его знает только клиент, который вводил пароль."""
        k = f"mf:rate:{kind}:{who}"
        n = await self._r.incr(k)
        if await self._r.ttl(k) < 0:                          # и после сбоя между двумя командами: счётчик без срока закрыл бы вход навсегда
            await self._r.expire(k, USER_WINDOW_S)
        if n > USER_REQUESTS:
            raise MultifactorError("mfa_too_many", "Слишком много запросов подтверждения подряд. Повторите через несколько минут.", 429)
        rid, url = await self._create(cfg, identity, callback)
        challenge = secrets.token_urlsafe(32)
        await self._r.set(f"mf:req:{rid}", json.dumps({"kind": kind, "identity": identity, "status": "wait", "at": time.time(), "chal": _h(challenge), "data": data}, ensure_ascii=False), ex=WAIT_S)
        await self._r.set(f"mf:chal:{_h(challenge)}", rid, ex=WAIT_S)
        return {"challenge": challenge, "url": url, "expires_in": WAIT_S}

    async def _load(self, rid: str | None) -> dict | None:
        raw = await self._r.get(f"mf:req:{rid}") if rid else None
        return json.loads(raw) if raw else None

    async def _save(self, rid: str, req: dict) -> None:
        await self._r.set(f"mf:req:{rid}", json.dumps(req, ensure_ascii=False), xx=True, keepttl=True)

    async def accept(self, cfg, token: str) -> tuple[dict, str]:
        """Токен с адреса возврата: проверить, погасить и выдать одноразовый код возврата для страницы. Возвращает (запрос, код)."""
        parts = token.split(".")
        try:
            if len(parts) != 3 or len(token) > 8192:
                raise ValueError
            head, claims = json.loads(_b64(parts[0])), json.loads(_b64(parts[1]))
            rid = str(claims["jti"])
            sig = _b64(parts[2])
            exp, iat = float(claims["exp"]), float(claims["iat"])
            alg, kid = str(head["alg"]), str(head.get("kid") or "")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise MultifactorError("mfa_invalid", "Ответ MULTIFACTOR повреждён. Войдите заново.", 400, detail="не JWT") from None
        # Сначала — наш ли это запрос: иначе любой анонимный запрос заставлял бы сервер загружать ключи и считать подписи
        req = await self._load(rid)
        if req is None:
            raise MultifactorError("mfa_expired", EXPIRED, 401, detail="запрос не найден или истёк")
        await self._check_signature(cfg, alg, kid, f"{parts[0]}.{parts[1]}".encode(), sig)

        def bad(why: str) -> MultifactorError:
            return MultifactorError("mfa_bad_token", "Ответ MULTIFACTOR не прошёл проверку. Войдите заново; если повторится — обратитесь к администратору.", 400, detail=why)

        now = time.time()
        aud = claims.get("aud")
        if cfg.api_key not in (aud if isinstance(aud, list) else [aud]):
            raise bad("токен выдан другому ресурсу (aud)")
        if exp < now - LEEWAY_S:
            raise bad("срок токена истёк — сверьте часы сервера")
        if iat > now + LEEWAY_S or iat < float(req["at"]) - LEEWAY_S:
            raise bad("время выдачи токена не соответствует запросу — сверьте часы сервера")
        if str(claims.get("sub") or "").casefold() != req["identity"].casefold():
            raise bad("подтвердил другой пользователь (sub)")
        # `iss` не сверяется намеренно: подпись и aud уже определяют издателя, а собственный портал MULTIFACTOR эту проверку отключает.
        if not await self._r.set(f"mf:used:{rid}", "1", nx=True, ex=WAIT_S * 2):
            raise MultifactorError("mfa_used", "Это подтверждение уже использовано. Войдите заново.", 409, detail="повтор токена")
        code = secrets.token_urlsafe(32)
        req.update(status="confirmed", code=_h(code))
        await self._save(rid, req)
        await self._r.set(f"mf:code:{_h(code)}", rid, ex=WAIT_S)
        return req, code

    async def _check_signature(self, cfg, alg: str, kid: str, msg: bytes, sig: bytes) -> None:
        # Ключ определяется алгоритмом: публичный ключ RS256 никогда не попадает в HMAC, а «none» и прочее не принимаются
        ok = False
        if alg == "HS256" and cfg.api_secret:
            ok = hmac.compare_digest(hmac.new(cfg.api_secret.encode(), msg, hashlib.sha256).digest(), sig)
        elif alg == "RS256":
            key = (await self._keys(cfg, kid)).get(kid)
            if key:
                try:
                    RSAPublicNumbers(int.from_bytes(_b64(key["e"]), "big"), int.from_bytes(_b64(key["n"]), "big")).public_key().verify(sig, msg, PKCS1v15(), SHA256())
                    ok = True
                except (InvalidSignature, ValueError, KeyError):
                    ok = False
        if not ok:
            raise MultifactorError("mfa_bad_token", "Подпись ответа MULTIFACTOR неверна. Войдите заново; если повторится — обратитесь к администратору.", 400, detail=f"подпись не сошлась ({alg[:10]})")

    async def _keys(self, cfg, want: str = "") -> dict[str, dict]:
        """Публичные ключи MULTIFACTOR. Незнакомый kid — перечитать (ключи меняются), но не чаще раза в минуту."""
        async with self._jwks_lock:
            at, keys = self._jwks.get(cfg.api_url, (0.0, {}))
            age = time.monotonic() - at if at else None
            if age is None or age > JWKS_TTL_S or (want not in keys and age > JWKS_RETRY_S):
                r = await self._call(cfg, "GET", "/.well-known/jwks.json", auth=False)
                got = self._json(r).get("keys")
                if r.status_code != 200 or not isinstance(got, list):
                    raise MultifactorError("mfa_unavailable", UNAVAILABLE, detail=f"ключи подписи не получены (HTTP {r.status_code})")
                keys = {str(k.get("kid") or ""): k for k in got if isinstance(k, dict) and k.get("kty") == "RSA"}
                self._jwks[cfg.api_url] = (time.monotonic(), keys)
            return keys

    async def by_code(self, code: str) -> dict:
        """Что подтверждается (для страницы в другом браузере)."""
        req = await self._load(await self._r.get(f"mf:code:{_h(code)}"))
        if req is None:
            raise MultifactorError("mfa_expired", EXPIRED, 401)
        return req

    async def decide(self, code: str, approve: bool) -> dict:
        rid = await self._r.getdel(f"mf:code:{_h(code)}")
        req = await self._load(rid)
        if req is None or req["status"] != "confirmed":
            raise MultifactorError("mfa_expired", EXPIRED, 401)
        req["status"] = "approved" if approve else "denied"
        await self._save(rid, req)
        return req

    async def status(self, challenge: str) -> str:
        """Состояние без погашения (проверка администратором): wait | confirmed | approved | denied | expired."""
        req = await self._load(await self._r.get(f"mf:chal:{_h(challenge)}"))
        return req["status"] if req else "expired"

    async def finish(self, challenge: str, code: str | None, *, kind: str = "login") -> dict | None:
        """Клиент, вводивший пароль, забирает подтверждённый вход. None — ещё ждём. Успех возможен один раз."""
        key = f"mf:chal:{_h(challenge)}"
        rid = await self._r.get(key)
        req = await self._load(rid)
        if req is None or req["kind"] != kind:
            raise MultifactorError("mfa_expired", "Подтверждение не получено: время ожидания истекло. Войдите заново.", 401)
        if req["status"] == "denied":
            await self._r.delete(key, f"mf:req:{rid}")
            raise MultifactorError("mfa_denied", "Вход отклонён на странице подтверждения. Если это были не вы, смените пароль.", 403)
        ready = req["status"] == "approved" or (req["status"] == "confirmed" and bool(code) and hmac.compare_digest(_h(code or ""), req["code"]))
        if not ready:
            return None
        if await self._r.getdel(key) is None:                              # параллельный запрос успел раньше
            raise MultifactorError("mfa_expired", EXPIRED, 401)
        await self._r.delete(f"mf:req:{rid}", f"mf:code:{req['code']}")
        return req

    async def cancel(self, challenge: str) -> None:
        rid = await self._r.getdel(f"mf:chal:{_h(challenge)}")
        if rid:
            await self._r.delete(f"mf:req:{rid}")

    # ------------------------------------------------------------------ проверка подключения
    async def check(self, cfg) -> dict[str, Any]:
        t0 = time.monotonic()
        steps: list[dict] = []

        def add(name: str, ok: bool, message: str) -> bool:
            steps.append({"name": name, "ok": ok, "message": message})
            return ok

        async def run() -> None:
            try:
                r = await self._call(cfg, "GET", "/ping", auth=False)
            except MultifactorError as exc:
                add("Связь", False, f"сервер не соединился с {cfg.api_url}: {exc.detail}. Разрешите исходящие соединения HTTPS (443) к этому адресу.")
                return
            if not add("Связь", r.status_code == 200 and bool(self._json(r).get("success")), "адрес API отвечает" if r.status_code == 200 else f"адрес ответил HTTP {r.status_code}: проверьте адрес API"):
                return
            try:
                skew = abs(time.time() - parsedate_to_datetime(r.headers["date"]).timestamp())
                add("Часы сервера", skew <= LEEWAY_S, "совпадают" if skew <= LEEWAY_S else f"расходятся на {int(skew)} с: подтверждения будут отклоняться, настройте синхронизацию времени")
            except (KeyError, ValueError, TypeError):
                pass
            try:
                n = len(await self._keys(cfg))
                add("Ключи подписи", n > 0, f"получены ({n})" if n else "список ключей пуст")
            except MultifactorError as exc:
                add("Ключи подписи", False, exc.detail)
            if not (cfg.api_key and cfg.api_secret):
                add("Ключи ресурса", False, "сначала сохраните API Key и API Secret")
                return
            # Пустой запрос: без верных ключей MULTIFACTOR отвечает 401, а с верными отклоняет его за отсутствие пользователя — никого не беспокоя
            try:
                r = await self._call(cfg, "POST", "/access/requests", {})
            except MultifactorError as exc:
                add("Ключи ресурса", False, exc.detail)
                return
            if r.status_code in (401, 403):
                add("Ключи ресурса", False, "MULTIFACTOR не принял API Key и API Secret: скопируйте их из параметров ресурса")
            elif r.status_code >= 500 or r.status_code == 429:
                add("Ключи ресурса", False, f"MULTIFACTOR временно не отвечает (HTTP {r.status_code})")
            elif r.status_code in (200, 400) and isinstance(self._json(r).get("success"), bool):       # ответ самой службы на пустой запрос
                add("Ключи ресурса", True, "приняты")
            else:                                             # перенаправление, 404, страница прокси: это не подтверждает ключи
                add("Ключи ресурса", False, f"непонятный ответ (HTTP {r.status_code}): проверьте адрес API и не подменяет ли ответы прокси")

        await run()
        return {"ok": all(s["ok"] for s in steps), "steps": steps, "ms": int((time.monotonic() - t0) * 1000)}
