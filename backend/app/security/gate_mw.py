"""Защитный слой запросов (чистый ASGI, один на весь backend): ограничение по доверенным подсетям → блокировки адресов для анонимных запросов → лёгкий WAF (security/waf.py).

Принципы: проверка на критическом пути без обращения к базе (снимки политик в памяти процесса), WebSocket и потоковые запросы не читаются и не буферизуются (проверяются только
заголовок запроса), внутренний трафик контейнеров (без заголовка web) ограничениям не подвержен, ответ отказа нейтральный и без подробностей. Сбой защитного слоя не должен ронять приложение:
исключения внутри проверок глотаются и пишутся в журнал, запрос обслуживается дальше (кроме явных отказов)."""
from __future__ import annotations

import logging
import time

from starlette.requests import HTTPConnection
from starlette.responses import HTMLResponse, JSONResponse

from ..services.outlook import principal as outlook_principal
from . import waf
from .allownets import ALWAYS_OPEN, GUEST_MEETING, MESSAGE, exempt_path, is_internal
from .ipres import in_nets, ip_key

log = logging.getLogger("app.security.gate")

_PAGE = ("<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Доступ ограничен</title>"
         "<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:linear-gradient(180deg,#f4f8ff,#e8f0fb);font:16px/1.5 system-ui,sans-serif;color:#0f1b3d}"
         "main{max-width:460px;margin:24px;padding:32px 28px;border-radius:20px;background:#fff;border:1px solid #d8e3f3;box-shadow:0 14px 32px -18px rgba(20,50,120,.3);text-align:center}"
         "h1{font-size:22px;margin:0 0 10px}p{margin:0;color:#4c5c7a}</style></head><body><main><h1>Доступ ограничен</h1><p>" + MESSAGE + "</p></main></body></html>")
_HEAD = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def denied_response(path: str):
    """403 без подробностей: не раскрывает ни списка сетей, ни настроек. Для API — JSON с кодом (по нему интерфейс показывает нейтральную страницу)."""
    if path.startswith("/api/"):
        return JSONResponse({"detail": {"code": "access_restricted", "message": MESSAGE}}, status_code=403, headers=_HEAD)
    return HTMLResponse(_PAGE, status_code=403, headers=_HEAD)


# Здесь заголовок Authorization проверяет сам обработчик (ключ API, токен агента подписи), а входа по паролю нет — подбирать нечего
BEARER_PATHS = ("/api/public/", "/api/v1/signing/agent/poll", "/api/v1/signing/agent/jobs/")


async def _guest_valid(st, token: str) -> bool:
    g = await st.guest_sessions.get(token)
    return g is not None and not await st.redis.exists(f"guest:revoked:{g.guest_id}")


async def _has_credentials(st, request: HTTPConnection, path: str) -> bool:
    """Действуют ли учётные данные запроса: само наличие заголовка или cookie ничего не значит, их подставит кто угодно.
    Обращается к Redis, поэтому вызывается, только когда без учётных данных запрос был бы отклонён."""
    h = request.headers
    bearer = h.get("authorization", "")
    if bearer and path.startswith(BEARER_PATHS):
        return True
    if await st.sessions.get(request.cookies.get(st.settings.cookie_name), touch=False) or await _guest_valid(st, h.get("x-guest-token", "")):
        return True
    return path.startswith("/api/v1/outlook/") and await outlook_principal(st.redis, bearer[7:].strip()) is not None


async def _guest_in_meeting(app, scope, request: HTTPConnection, path: str) -> bool:
    """Гость во встрече извне при «гости и зрители не ограничиваются». WebSocket `/api/v1/ws?guest=1` принимает только гостевой токен (первым сообщением).
    HTTP — только запросы встречи с действующим неотозванным гостевым токеном; cookie сотрудника из такого запроса убирается: гостевой токен не открывает
    учётную запись сотрудника снаружи разрешённых сетей."""
    if scope["type"] == "websocket":
        return path == "/api/v1/ws" and request.query_params.get("guest") == "1"
    token = request.headers.get("x-guest-token", "")
    if not token or not path.startswith(GUEST_MEETING) or not await _guest_valid(app.state, token):
        return False
    scope["headers"] = [(k, v) for k, v in scope["headers"] if k != b"cookie"]
    return True


class SecurityGate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        app = scope.get("app")
        if app is None:
            await self.app(scope, receive, send)
            return
        st = app.state
        allow = getattr(st, "allownets", None)
        pol = getattr(st, "policies", None)
        restricting = allow is not None and allow.policy.enabled
        inspecting = pol is not None and (pol.waf.mode != "off" or bool(pol.blocked))
        if not restricting and not inspecting:
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        action: tuple = ("pass",)
        try:
            action = await self._decide(app, scope, st, allow, pol, restricting, path)
        except Exception:  # noqa: BLE001 — защитный слой не должен ронять приложение
            log.warning("Сбой защитного слоя запросов (запрос обслужен без проверки)", exc_info=True)
        # само приложение и отправка ответа — ВНЕ try: исключение приложения не должно приводить к повторному запуску обработчика
        if action[0] == "deny":
            await action[1](scope, receive, send)
        elif action[0] == "probe":
            await self._probe(app, scope, receive, send, *action[1:])
        else:
            await self.app(scope, receive, send)

    async def _decide(self, app, scope, st, allow, pol, restricting: bool, path: str) -> tuple:
        """Решение по запросу без вызова приложения: ("pass",) | ("deny", отправитель ответа) | ("probe", ip, ipk, path, политика WAF, запрос)."""
        kind = scope["type"]
        request = HTTPConnection(scope)                       # и для http, и для websocket (Request на websocket-области падает)
        tcp = request.client.host if request.client else None
        accept = list(st.netcfg.cfg.accept_from) if getattr(st, "netcfg", None) else []
        if is_internal({"x-pg-peer": request.headers.get("x-pg-peer", "")}, tcp, accept):
            return ("pass",)
        from ..auth.deps import client_ip  # noqa: PLC0415

        ip = client_ip(request)
        ipk = ip_key(ip)
        # 1. доверенные подсети
        if restricting and not path.startswith(ALWAYS_OPEN) and not exempt_path(path, allow.policy) and not allow.allowed(ip) \
                and not (allow.policy.exempt_guests and await _guest_in_meeting(app, scope, request, path)):
            return await self._deny(app, scope, ip, path, "access_denied_net", "allowed_networks", "адрес вне разрешённых подсетей")
        # 2. заблокированный адрес: анонимные запросы не принимаются (вошедших пользователей не отключаем)
        if pol is not None and pol.is_blocked(ipk) and not path.startswith(ALWAYS_OPEN) and not await _has_credentials(st, request, path):
            return await self._deny(app, scope, ip, path, "blocked_ip_request", "ip_block", "адрес временно заблокирован", status=429)
        # 3. WAF
        if pol is not None and pol.waf.mode != "off" and kind == "http" and path.startswith("/api/") and not path.startswith(ALWAYS_OPEN):
            w = pol.waf
            if not (any(path.startswith(p) for p in w.exclude_paths) or in_nets(ip, list(w.exclude_nets))):
                hits = waf.inspect(scope["method"], path, scope.get("query_string", b""), request.headers.get("user-agent", ""))
                block = None
                for h in hits:
                    act = w.action(h.rule)
                    if act == "none":
                        continue
                    blocked = act == "block" and not await _has_credentials(st, request, path)
                    await self._record(app, h, ip, path, scope, "blocked" if blocked else "observed", w)
                    if blocked and block is None:
                        block = h
                if block is not None:
                    scope["pg_gate_denied"] = True
                    resp = JSONResponse({"detail": {"code": "request_blocked", "message": "Запрос отклонён."}}, status_code=403, headers=_HEAD)
                    return ("deny", resp)
                if w.action("api_probe") != "none":                  # частота 404/405: считается по ответу
                    return ("probe", ip, ipk, path, w, request)
        return ("pass",)

    async def _probe(self, app, scope, receive, send, ip, ipk, path, w, request) -> None:
        status = {"code": 0}

        async def wrap(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        await self.app(scope, receive, wrap)
        if status["code"] in (404, 405):
            try:
                r = app.state.redis
                key = f"sec:probe:{ipk}"
                n = await r.incr(key)
                if n == 1:
                    await r.expire(key, 60)
                if n == w.probe_threshold:
                    blocked = w.action("api_probe") == "block" and not await _has_credentials(app.state, request, path)
                    await self._record(app, waf.Hit("api_probe", f"{n} ответов 404/405 за минуту"), ip, path, scope, "blocked" if blocked else "observed", w)
                    if blocked:
                        g = app.state.login_guard
                        lp, _ = await g.cfg()
                        if not await g.is_shared(ipk, lp, time.time()):
                            await g.block_ip(ip, w.probe_block_minutes, "перебор путей (много ответов 404/405)", rule="waf_api_probe")
                            await app.state.secevents.emit("ip_blocked", ip=ip, result="blocked", rule="waf:api_probe", reason="перебор путей", component="waf", details={"minutes": w.probe_block_minutes})
            except Exception:  # noqa: BLE001
                pass

    async def _record(self, app, hit: waf.Hit, ip: str, path: str, scope, result: str, w) -> None:
        try:
            r = app.state.redis
            hk = waf.hour_key()
            p = r.pipeline()
            p.hincrby(f"sec:stats:waf:{hit.rule}:{result}", hk, 1)
            p.expire(f"sec:stats:waf:{hit.rule}:{result}", 3 * 86400)
            p.set(f"sec:stats:waf_last:{hit.rule}", int(time.time()), ex=30 * 86400)
            await p.execute()
            key = f"sec:waf:{ip_key(ip)}:{hit.rule}"
            n = await r.incr(key)
            if n == 1:
                await r.expire(key, 60)
            if n == 1:                                                # событие — не чаще раза в минуту на адрес и правило
                await app.state.secevents.emit("waf_hit", ip=ip, result=result, rule=f"waf:{hit.rule}", reason=waf.RULES[hit.rule]["title"], component="waf",
                                               details={"path": path[:120], "method": scope.get("method", ""), "sample": hit.detail[:120]})
        except Exception:  # noqa: BLE001
            pass

    async def _deny(self, app, scope, ip: str, path: str, kind: str, rule: str, reason: str, status: int = 403) -> tuple:
        scope["pg_gate_denied"] = True                      # отказ защитного слоя уже записан как своё событие: «ошибку прав» для него не дублируем
        # событие — не чаще раза в минуту на адрес: сканирование не заполнит журнал
        try:
            r = app.state.redis
            key = f"sec:deny:{rule}:{ip_key(ip)}"
            n = await r.incr(key)
            if n == 1:
                await r.expire(key, 60)
                await app.state.secevents.emit(kind, ip=ip, result="denied", rule=rule, reason=reason, component="gate", details={"path": path[:120], "method": scope.get("method", "WS")})
            if rule == "allowed_networks":
                await r.hincrby("sec:stats:denied_net", time.strftime("%Y%m%d%H", time.gmtime()), 1)
                await r.expire("sec:stats:denied_net", 3 * 86400)
        except Exception:  # noqa: BLE001
            pass
        if scope["type"] == "websocket":
            async def close(scope, receive, send):
                await receive()
                await send({"type": "websocket.close", "code": 4403})
            return ("deny", close)
        if status == 429:
            return ("deny", JSONResponse({"detail": {"code": "throttled", "message": "Слишком много запросов. Повторите позже."}}, status_code=429, headers={**_HEAD, "Retry-After": "60"}))
        return ("deny", denied_response(path))
