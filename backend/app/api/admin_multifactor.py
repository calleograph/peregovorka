"""MULTIFACTOR для администратора: проверка подключения и пробное подтверждение для выбранного человека (без входа). Проверяются СОХРАНЁННЫЕ настройки, включать интеграцию для этого не нужно."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db, require_admin
from ..auth.directory import DirectoryError, ldap_call
from ..models import User
from ..services import multifactor as mf
from ..services.audit import write_audit

router = APIRouter(prefix="/admin/multifactor", tags=["admin-access"])


class WhoIn(BaseModel):
    login: str = Field(min_length=1, max_length=256)


class TestIn(BaseModel):
    challenge: str = Field(min_length=20, max_length=100)


@router.post("/check")
async def check(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    cfg = await request.app.state.settings_svc.get(db, "multifactor")
    await db.commit()
    return await request.app.state.multifactor.check(cfg)


@router.post("/test")
async def test(body: WhoIn, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Настоящий запрос подтверждения. Ссылку открывает сам администратор или передаёт сотруднику; сеанс по ней не открывается."""
    cfg = await request.app.state.settings_svc.get(db, "multifactor")
    login = body.login.strip()
    local = (await db.execute(select(User).where(User.auth_source == "local", func.lower(User.sam_account_name) == login.lower()))).scalar_one_or_none()
    await db.commit()
    if local is not None:
        who = dict(sam=local.sam_account_name, upn=None, email=None, local=True)
        covered = mf.applies(cfg.model_copy(update={"enabled": True}), ad_guid=local.ad_guid, groups=(), local=True)
        name = local.display_name
    else:
        try:
            ident = await ldap_call(request.app.state.directory.lookup, login)
        except DirectoryError as exc:
            if exc.code in ("user_not_found", "ambiguous_user"):
                raise HTTPException(status_code=404, detail="В каталоге нет такого пользователя (или их несколько): укажите логин или UPN целиком.") from None
            raise HTTPException(status_code=503, detail=f"Каталог недоступен ({exc.code}).") from None
        who = dict(sam=ident.sam_account_name, upn=ident.upn, email=ident.email)
        covered = mf.applies(cfg.model_copy(update={"enabled": True}), ad_guid=ident.ad_guid, groups=ident.groups)
        name = ident.display_name
    try:
        identity = mf.identity_of(cfg, **who)
        site = request.headers.get("origin") or request.app.state.settings.app_public_url         # Origin уже проверен в require_user
        out = await request.app.state.multifactor.begin(cfg, kind="test", who=str(su.user_id), identity=identity, callback=site.rstrip("/") + mf.CALLBACK_PATH, data={"login": who["sam"]})
    except mf.MultifactorError as exc:
        # не 401/403: здесь отказывает внешняя служба, а не права администратора
        raise HTTPException(status_code=422, detail=f"{exc.message} {f'Подробности: {exc.detail}.' if exc.detail else ''}".strip()) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="multifactor.test", target_type="user", target_id=str(who["sam"])[:80], ip=client_ip(request),
                      details={"identity": identity})
    await db.commit()
    return {**out, "identity": identity, "display_name": name, "covered": covered}


@router.post("/test/status")
async def test_status(body: TestIn, request: Request, su: SessionUser = Depends(require_admin)):
    return {"status": await request.app.state.multifactor.status(body.challenge)}
