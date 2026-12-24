"""Вход с подтверждением через MULTIFACTOR: возврат с токеном, страница согласия в другом браузере, получение сеанса. Устройство обмена — services/multifactor.py."""
from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import client_ip, get_db
from ..auth.devices import device_label
from ..auth.service import AuthError
from ..config import origin_allowed
from ..services.audit import audit_now
from ..services.journal import parse_client
from ..services.multifactor import CALLBACK_PATH, MultifactorError
from .auth import _open_session

router = APIRouter(tags=["auth"])
_NO_STORE = {"Cache-Control": "no-store"}
MAX_FORM = 16_384


def _same_site(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is not None and not origin_allowed(origin, request.app.state.settings, request.headers.get("host")):
        raise HTTPException(status_code=403, detail="Недопустимый Origin")


async def _failed(request: Request, code: str, why: str, login: str = "") -> None:
    ip = client_ip(request)
    await audit_now(request.app, actor_user_id=None, actor_name=login or "(MULTIFACTOR)", action="auth.multifactor_failed", target_type="user", target_id=(login or "-")[:80], ip=ip,
                    result="denied" if code in ("mfa_denied", "mfa_used") else "failure", details={"code": code, "reason": why[:300]})
    request.app.state.journal.emit("auth", "multifactor_failed", level="warn", user=login or None, ip=ip, client=parse_client(request.headers.get("user-agent")), message=why[:300], data={"code": code})


@router.api_route(CALLBACK_PATH.removeprefix("/api/v1"), methods=["GET", "POST"], include_in_schema=False)
async def callback(request: Request, db: AsyncSession = Depends(get_db)):
    """Сюда MULTIFACTOR возвращает браузер. Её страница отправляет токен формой (POST с чужого сайта, поэтому cookie здесь нет и Origin чужой), документация допускает и параметр адреса.
    Сеанса этот адрес не открывает: только гасит токен и передаёт странице одноразовый код — в части адреса после «#», которая не попадает в журналы прокси."""
    token = request.query_params.get("accessToken") or ""
    if request.method == "POST":
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_FORM:
                raise HTTPException(status_code=413, detail="Слишком большой ответ")
        token = (parse_qs(raw.decode("utf-8", "replace")).get("accessToken") or [""])[0]
    try:
        if not token:
            raise MultifactorError("mfa_denied", "", 403, detail="возврат без подтверждения")
        cfg = await request.app.state.settings_svc.get(db, "multifactor")
        await db.commit()
        req, code = await request.app.state.multifactor.accept(cfg, token)
    except MultifactorError as exc:
        if exc.code in ("mfa_bad_token", "mfa_used", "mfa_unavailable"):      # запрос наш, а ответ негоден; мусор и чужие номера может слать кто угодно — в аудит они не пишутся
            await _failed(request, exc.code, exc.detail or exc.message)
        return RedirectResponse(f"/mfa#error={exc.code}", status_code=303, headers=_NO_STORE)
    return RedirectResponse("/mfa#test" if req["kind"] == "test" else f"/mfa#code={code}", status_code=303, headers=_NO_STORE)


class CodeIn(BaseModel):
    code: str = Field(min_length=20, max_length=100)


class DecideIn(CodeIn):
    approve: bool


class FinishIn(BaseModel):
    challenge: str = Field(min_length=20, max_length=100)
    code: str | None = Field(default=None, max_length=100)


@router.post("/auth/multifactor/info")
async def info(body: CodeIn, request: Request):
    """Какой вход подтверждается: показывается, если страница MULTIFACTOR открылась не в том браузере, где вводили пароль."""
    _same_site(request)
    try:
        req = await request.app.state.multifactor.by_code(body.code)
    except MultifactorError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from None
    d = req["data"]
    return JSONResponse({"login": d.get("login"), "device": device_label(d.get("ua")), "ip": d.get("ip"), "at": req["at"]}, headers=_NO_STORE)


@router.post("/auth/multifactor/decide", status_code=204)
async def decide(body: DecideIn, request: Request):
    _same_site(request)
    try:
        req = await request.app.state.multifactor.decide(body.code, body.approve)
    except MultifactorError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from None
    if not body.approve:
        await _failed(request, "mfa_denied", "человек ответил, что входит не он", req["data"].get("login") or "")
    return Response(status_code=204, headers=_NO_STORE)


@router.post("/auth/login/multifactor")
async def finish(body: FinishIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Второй шаг входа: `{"pending": true}`, пока подтверждения нет, иначе — сеанс (как у /auth/login)."""
    _same_site(request)
    ip = client_ip(request)
    try:
        result = await request.app.state.auth.complete_multifactor(db, body.challenge, body.code)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message, **exc.extra}) from None
    if result is None:
        return JSONResponse({"pending": True}, headers=_NO_STORE)
    return await _open_session(request, response, db, result, ip=ip, ua=parse_client(request.headers.get("user-agent")), second_factor="multifactor")


@router.post("/auth/multifactor/cancel", status_code=204)
async def cancel(body: FinishIn, request: Request):
    """«Отмена» в окне ожидания: запоздавшее подтверждение уже ничего не откроет."""
    _same_site(request)
    await request.app.state.multifactor.cancel(body.challenge)
    return Response(status_code=204)
