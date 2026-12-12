"""Админка: обновление проекта и версии компонентов. Только для администратора; запуск обновления — в аудит и журнал.

Сам backend ничего не обновляет: он передаёт запрос исполнителю на хосте (scripts/updater.sh), см. services/updates.py.
"""
from __future__ import annotations

import json
import time
from ..services import server_components as _sc
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db, require_admin
from ..models import Meeting
from ..services import changelog as chlog
from ..services import components as comp
from ..services import updates as upd
from ..services.audit import write_audit

router = APIRouter(prefix="/admin/updates", tags=["admin-updates"])
CACHE_KEY, CACHE_TTL = "updates:components", 6 * 3600


def channel(request: Request) -> upd.Channel:
    return upd.Channel(f"{request.app.state.settings.data_dir}/updater")


def changes_of(remote: dict | None, installed: str | None) -> dict | None:
    """«Что нового» между установленной и доступной версиями: из разделов CHANGELOG, которые собрал помощник, плюс факты репозитория."""
    if not remote or not remote.get("ok") or int(remote.get("behind", 0)) <= 0:
        return None
    cur = remote.get("current_version") or installed
    return chlog.build(str(remote.get("changelog") or ""), cur, remote.get("remote_version") or None,
                       migrations_changed=int(remote.get("migrations_changed") or 0), env_changed=bool(remote.get("env_example_changed")))


def helper_info(st: dict) -> dict:
    """Состояние помощника обновлений для интерфейса: не просто «есть/нет», а что именно не так (см. services.updates.helper_state)."""
    return upd.helper_state(st)


async def _active_meetings(db: AsyncSession) -> int:
    return (await db.execute(select(func.count()).select_from(Meeting).where(Meeting.ended_at.is_(None)))).scalar_one()


@router.get("")
async def overview(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Установленная версия, состояние исполнителя обновлений, что нового в репозитории, идущие встречи."""
    s = request.app.state.settings
    ch = channel(request)
    st = ch.status()
    remote = ch.remote()
    history = ch.history()
    last_ok = next((h for h in history if h["result"] == "ok"), None)
    # Результат последнего запуска из веб-интерфейса (status.json) больше не «текущий», если после него было успешное обновление (например, из терминала)
    fin = st.get("finished_at") or 0
    st["stale"] = bool(fin and st.get("state") not in upd.BUSY_STATES and last_ok and (last_ok.get("at") or 0) >= fin and st.get("result") != "ok")
    active = await _active_meetings(db)
    deploy = upd.deploy_state(remote, s.app_git_commit, await upd.schema_current(db), upd.schema_head())
    running = st.get("state") in upd.BUSY_STATES
    reasons = []
    if not st["available"]:
        reasons.append(helper_info(st)["message"])
    if running:
        reasons.append("Другой запрос уже выполняется.")
    if st["request_pending"]:
        reasons.append("Запрос уже передан исполнителю и ожидает выполнения.")
    return {
        "installed": {"version": s.app_version, "commit": s.app_git_commit, "built_at": s.app_built_at},
        "updater": {k: st.get(k) for k in ("available", "heartbeat_age_s", "state", "action", "repair_id", "docker_op", "docker_recovery_supported", "request_id", "ping_id", "ping_at", "step_no", "step_total", "step_name",
                                           "started_at", "finished_at", "exit_code", "result", "request_pending", "project", "by", "stale")},
        "outcome": upd.outcome_summary(st), "helper": helper_info(st),
        "remote": remote, "changes": changes_of(remote, s.app_version), "active_meetings": active, "history": history, "last_success": last_ok,
        "docker": ch.docker_diagnostics(), "backups": ch.backup_status(),
        "can_update": not reasons, "reasons": reasons,
        "deploy": deploy, "report": ch.report(),
        "up_to_date": bool(remote and remote.get("ok") and int(remote.get("behind", 0)) == 0) and deploy["consistent"],
        "commands": {"install": "sudo ./scripts/updater.sh install --yes", "foreground": "sudo ./scripts/updater.sh run", "manual": "sudo ./scripts/update.sh"},
    }


@router.post("/ping")
async def ping_helper(request: Request, su: SessionUser = Depends(require_admin)):
    """«Проверить связь»: запрос исполнителю, который он только отмечает в status.json (`ping_id`/`ping_at`). Интерфейс ждёт ответа и отличает «запущен, но не отвечает»."""
    ch = channel(request)
    st = ch.status()
    h = helper_info(st)
    if not st["available"]:
        raise HTTPException(status_code=409, detail=h["message"])
    if st.get("state") in upd.BUSY_STATES:
        raise HTTPException(status_code=409, detail="Идёт обновление или исправление: помощник занят, связь проверится после него")
    if st["request_pending"]:
        raise HTTPException(status_code=409, detail="Запрос уже передан помощнику и ожидает выполнения")
    try:
        return {"request_id": ch.request("ping", by=su.sam_account_name)}
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось передать запрос помощнику ({exc.strerror or exc})") from None


@router.post("/check")
async def check_now(request: Request, su: SessionUser = Depends(require_admin)):
    """Попросить исполнителя заново свериться с репозиторием (git fetch)."""
    ch = channel(request)
    st = ch.status()
    if not st["available"]:
        raise HTTPException(status_code=409, detail="Исполнитель обновлений на сервере не запущен")
    if st.get("state") in upd.BUSY_STATES:
        raise HTTPException(status_code=409, detail="Идёт обновление или исправление — проверка выполнится после него")
    try:
        rid = ch.request("check", by=su.sam_account_name)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось передать запрос исполнителю ({exc.strerror or exc})") from None
    return {"request_id": rid}


@router.post("/run")
async def run_update(request: Request, body: dict[str, Any] = Body(default_factory=dict), su: SessionUser = Depends(require_admin),
                     db: AsyncSession = Depends(get_db)):
    """Запустить обновление проекта (scripts/update.sh). Требуется явное подтверждение: confirm=true."""
    if body.get("confirm") is not True:
        raise HTTPException(status_code=422, detail="Нужно подтверждение обновления (confirm=true)")
    force_build, pull = bool(body.get("force_build")), bool(body.get("pull"))
    allow_docker_recovery = body.get("allow_docker_recovery", False)
    if not isinstance(allow_docker_recovery, bool):
        raise HTTPException(status_code=422, detail="Разрешение перезапуска Docker должно быть логическим значением.")
    ch = channel(request)
    st = ch.status()
    if not st["available"]:
        raise HTTPException(status_code=409, detail="Исполнитель обновлений на сервере не запущен — обновите командой ./scripts/update.sh на сервере")
    if st.get("state") in upd.BUSY_STATES or st["request_pending"]:
        raise HTTPException(status_code=409, detail="Обновление или исправление уже выполняется либо ожидает запуска")
    active = await _active_meetings(db)
    if allow_docker_recovery:
        if active:
            raise HTTPException(status_code=409, detail="Сейчас идут встречи. Дождитесь их завершения, чтобы разрешить перезапуск Docker.")
        if st.get("docker_recovery_supported") is not True:
            raise HTTPException(status_code=409, detail="Обновите помощник на сервере: sudo ./scripts/updater.sh install --yes")
        if not helper_info(st)["privileged"]:
            raise HTTPException(status_code=409, detail="Для перезапуска Docker помощник обновлений должен работать от root.")
    remote = ch.remote()
    ch_data = changes_of(remote, request.app.state.settings.app_version)
    if ch_data and ch_data.get("installed") and ch_data.get("available"):
        ch.save_changes(ch_data["installed"], ch_data["available"], {
            **ch_data, "notes": str((remote or {}).get("changelog") or ""), "saved_at": int(time.time()), "by": su.sam_account_name,
        })
    try:
        rid = ch.request("update", by=su.sam_account_name, force_build=force_build, pull=pull, allow_docker_recovery=allow_docker_recovery)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось передать запрос исполнителю ({exc.strerror or exc})") from None
    details = {"force_build": force_build, "pull": pull, "active_meetings": active, "request_id": rid, "allow_docker_recovery": allow_docker_recovery}
    request.app.state.journal.emit("system", "update_requested", level="warn", user=su.sam_account_name, ip=client_ip(request),
                                   message=f"запрошено обновление (пересборка={force_build}, базовые образы={pull}); идущих встреч: {active}",
                                   data=details)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="system.update", target_type="system", target_id="update",
                      ip=client_ip(request), details=details)
    await db.commit()
    return {"request_id": rid}


@router.post("/docker")
async def docker_maintenance(request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_admin),
                             db: AsyncSession = Depends(get_db)):
    """Запросить диагностику, очистку сборочного кеша или перезапуск Docker на хосте."""
    op = body.get("op")
    if op not in upd.DOCKER_OPS:
        raise HTTPException(status_code=422, detail="Неизвестное действие для Docker.")
    if op != "diagnose" and body.get("confirm") is not True:
        raise HTTPException(status_code=422, detail="Подтвердите действие с Docker.")
    ch = channel(request)
    st = ch.status()
    if not st["available"]:
        raise HTTPException(status_code=409, detail=helper_info(st)["message"])
    if st.get("docker_recovery_supported") is not True:
        raise HTTPException(status_code=409, detail="Обновите помощник на сервере: sudo ./scripts/updater.sh install --yes")
    if st.get("state") in upd.BUSY_STATES or st["request_pending"]:
        raise HTTPException(status_code=409, detail="Помощник уже выполняет другой запрос.")
    if op != "diagnose" and not helper_info(st)["privileged"]:
        raise HTTPException(status_code=409, detail="Для этого действия помощник обновлений должен работать от root.")
    if op == "recover" and await _active_meetings(db):
        raise HTTPException(status_code=409, detail="Сейчас идут встречи. Дождитесь их завершения перед перезапуском Docker.")
    try:
        rid = ch.request("docker", by=su.sam_account_name, op=op)
    except upd.ChannelBusy:
        raise HTTPException(status_code=409, detail="Помощник уже выполняет другой запрос.") from None
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось передать запрос исполнителю ({exc.strerror or exc})") from None
    details = {"op": op, "request_id": rid}
    request.app.state.journal.emit("system", "docker_maintenance_requested", level="info" if op == "diagnose" else "warn",
                                   user=su.sam_account_name, ip=client_ip(request), data=details)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="system.docker_maintenance", target_type="system",
                      target_id=op, ip=client_ip(request), details=details)
    await db.commit()
    return {"request_id": rid}


@router.get("/changes")
async def saved_changes(request: Request, from_version: str = Query(max_length=20, alias="from"), to_version: str = Query(max_length=20, alias="to"),
                        su: SessionUser = Depends(require_admin)):
    """Что изменилось в конкретном переходе версий — запись, сохранённая при запуске обновления из веб-интерфейса."""
    d = channel(request).load_changes(from_version, to_version)
    if d is None:
        raise HTTPException(status_code=404, detail="Для этого перехода описание не сохранено (обновление запускалось не из веб-интерфейса)")
    return d


@router.get("/auto")
async def auto_status(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Настройка и состояние автообновления: когда следующий запуск, чем закончился последний, ждёт ли окна без встреч."""
    svc = request.app.state.autoupdate
    cfg = await request.app.state.settings_svc.get(db, "autoupdate")
    st = await svc.state()
    return {"settings": cfg.model_dump(), "phase": st.get("phase") or "idle", "deferred": st.get("deferred"), "from_version": st.get("from_version"),
            "to_version": st.get("to_version"), "last": st.get("last"), "next_run_at": await svc.next_run(), "installed": request.app.state.settings.app_version}


@router.post("/auto/run")
async def auto_run(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """«Выполнить сейчас»: один цикл автообновления прямо сейчас по тем же правилам (проверка версии → защита от идущих встреч → обновление)."""
    svc = request.app.state.autoupdate
    if (await svc.state()).get("phase") in ("checking", "waiting", "running"):
        raise HTTPException(status_code=409, detail="Автообновление уже выполняется или ждёт окна без встреч")
    await svc.request_now()
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="system.autoupdate.run_now", target_type="system", target_id="autoupdate",
                      ip=client_ip(request), details={})
    await db.commit()
    return {"started": True}


@router.get("/log")
async def update_log(request: Request, offset: int = Query(0, ge=-1), su: SessionUser = Depends(require_admin)):
    """Построчный вывод обновления начиная с байта offset (окно обновления опрашивает его раз в 1–2 с, в том числе во время перезапуска backend)."""
    ch = channel(request)
    st = ch.status()
    out = ch.read_log(offset)
    out["state"] = st.get("state")
    out["step_no"], out["step_total"], out["step_name"] = st.get("step_no"), st.get("step_total"), st.get("step_name")
    out["exit_code"], out["result"], out["finished_at"] = st.get("exit_code"), st.get("result"), st.get("finished_at")
    out["action"], out["repair_id"], out["outcome"] = st.get("action"), st.get("repair_id"), upd.outcome_summary(st)
    out["available"] = st["available"]
    return out


@router.get("/components")
async def components(request: Request, refresh: bool = False, su: SessionUser = Depends(require_admin)):
    """Версии компонентов: работает сейчас · проверено с релизом · доступно · статус и решение. Внешние источники опрашиваются раз в 6 часов; манифест релиза — `app/components.json`."""
    r = request.app.state.redis
    m = comp.load_manifest()
    cached = None if refresh else await r.get(CACHE_KEY)
    latest = None
    fetched_at = None
    if cached:
        try:
            obj = json.loads(cached)
            latest, fetched_at = obj["latest"], obj["at"]
        except (ValueError, KeyError):
            latest = None
    if latest is None:
        transports = getattr(request.app.state, "test_transports", {}) or {}
        latest = await comp.fetch_latest(m["components"], upd.REPO, transports.get("updates"))
        fetched_at = time.time()
        if any(v.get("latest") for v in latest.values()):  # недоступный интернет не кэшируем надолго — повторим при следующем открытии
            await r.set(CACHE_KEY, json.dumps({"latest": latest, "at": fetched_at}), ex=CACHE_TTL)
    installed = await comp.installed_versions(request.app, m)
    rows = comp.build_rows(m, installed, latest, sip_enabled=_sc.enabled_on_server(request.app.state.settings, _sc.channel_for(request.app.state.settings), "sip"),
                           video_enabled=_sc.enabled_on_server(request.app.state.settings, _sc.channel_for(request.app.state.settings), "video"))
    internet = any(v.get("latest") for v in latest.values())
    return {"rows": rows, "internet": internet, "fetched_at": fetched_at, "tested": comp.tested_map(m), "project_latest": (latest.get("project") or {}).get("latest"),
            "release": m["release"], "reviewed_at": m["reviewed_at"], "security": {"checked_at": (m.get("security") or {}).get("checked_at"), "source": (m.get("security") or {}).get("source")},
            "postcheck": _postcheck(request)}


def _postcheck(request: Request) -> dict | None:
    """Итог сверки после последнего обновления (scripts/deps.py postcheck пишет components-report.json в каталог обмена с помощником)."""
    try:
        return json.loads((channel(request).dir / "components-report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return None


# ===================================================================== «Исправить автоматически»
def _items(request: Request, st: dict, rep: dict | None) -> list[dict]:
    """Список проблем для интерфейса: найденные помощником (исправляются одной кнопкой) + найденные самим приложением."""
    items: list[dict] = []
    helper = helper_info(st)
    can_fix = helper["privileged"]
    for it in (rep or {}).get("items", []):
        if it.get("id") in upd.REPAIR_IDS:
            items.append({**{k: it.get(k) for k in ("id", "title", "meaning", "fix")}, "kind": "helper", "fixable": can_fix})
    if helper["state"] != "ok":
        titles = {"not_installed": "Помощник обновлений не установлен", "installed_inactive": "Помощник обновлений установлен, но не запущен",
                  "failed": "Служба помощника обновлений остановилась с ошибкой", "wrong_user": "У помощника обновлений недостаточно прав (работает не от root)",
                  "unresponsive": "Помощник обновлений запущен, но не отвечает", "stale_unit": "Служба помощника обновлений устарела",
                  "manual_process": "Помощник обновлений запущен вручную, а не как служба"}
        items.insert(0, {"id": "updater_helper", "kind": "manual", "fixable": False, "state": helper["state"], "title": titles.get(helper["state"], "Помощник обновлений требует внимания"),
                         "meaning": helper["message"] + " Без работающего помощника кнопки «Обновить» и «Исправить автоматически» в браузере не могут изменить права на каталоги, настройки веб-сервера и параметры системы.",
                         "fix": "Выполнить на сервере от администратора системы (команда идемпотентна — повторный запуск безопасен):", "command": helper.get("fix") or "sudo ./scripts/updater.sh install --yes"})
    boot = getattr(request.app.state, "boot_errors", {}) or {}
    if boot.get("ca") and not any(i["id"] == "data_dirs" for i in items):
        items.append({"id": "data_dirs", "kind": "helper", "fixable": can_fix, "title": "Не удалось записать сертификаты (CA)",
                      "meaning": f"Сервис не смог собрать набор сертификатов: {boot['ca']}. Вход по домену продолжает работать со старым набором, но новые сертификаты не сохранятся.",
                      "fix": "Создать недостающие каталоги и выдать сервису нужного владельца"})
    return items


@router.get("/repairs")
async def repairs(request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Известные проблемы установки и что с ними делать: Проблема → Что это значит → Исправить автоматически. Команд Linux пользователь не видит
    (единственное исключение — единоразовая установка самого помощника, без которого исправлять из браузера нечем)."""
    ch = channel(request)
    st = ch.status()
    rep = ch.repairs()
    items = _items(request, st, rep)
    legacy = await request.app.state.legacy_ldap.status(db, request.app.state.directory)
    if legacy["needs_import"]:
        items.append({"id": "ldap_legacy", "kind": "backend", "fixable": True, "title": "Обнаружена старая конфигурация LDAP",
                      "meaning": "Вход по домену работает по настройке из файла .env предыдущей версии. Её лучше перенести в управляемые настройки, чтобы менять из браузера.",
                      "fix": "Перенести настройки (с проверкой подключения; при неудаче ничего не меняется)"})
    return {"items": items, "checked_at": (rep or {}).get("checked_at"), "age_s": (rep or {}).get("age_s"), "helper": helper_info(st),
            "busy": st.get("state") in upd.BUSY_STATES or st["request_pending"],
            "current": ({"repair_id": st.get("repair_id"), "state": st.get("state"), "result": st.get("result"), "finished_at": st.get("finished_at")}
                        if st.get("action") == "repair" else None)}


@router.post("/repairs/scan")
async def repairs_scan(request: Request, su: SessionUser = Depends(require_admin)):
    """Заново проверить систему (повторная проверка после исправления выполняется помощником автоматически)."""
    ch = channel(request)
    st = ch.status()
    if not st["available"]:
        raise HTTPException(status_code=409, detail="Помощник обновлений не запущен")
    if st.get("state") in upd.BUSY_STATES or st["request_pending"]:
        raise HTTPException(status_code=409, detail="Сейчас выполняется другое действие")
    return {"request_id": ch.request("scan", by=su.sam_account_name)}


@router.post("/repairs/{repair_id}/fix")
async def repairs_fix(repair_id: str, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Выполнить одно исправление. ID проверяется по белому списку и дополнительно по результату последней проверки: «подставить» произвольное нельзя."""
    if repair_id == "ldap_legacy":
        return await _fix_ldap_legacy(request, su, db)
    if repair_id not in upd.REPAIR_IDS:
        raise HTTPException(status_code=404, detail="Неизвестное исправление")
    ch = channel(request)
    st = ch.status()
    helper = helper_info(st)
    if not helper["available"]:
        raise HTTPException(status_code=409, detail=helper["message"])
    if not helper["privileged"]:
        raise HTTPException(status_code=409, detail=helper["message"])
    if st.get("state") in upd.BUSY_STATES or st["request_pending"]:
        raise HTTPException(status_code=409, detail="Сейчас уже выполняется обновление или исправление")
    rep = ch.repairs() or {}
    boot_ca = bool((getattr(request.app.state, "boot_errors", {}) or {}).get("ca")) and repair_id == "data_dirs"
    # «Скачать модель» локальной LLM доступна всегда (идемпотентно: валидный файл не скачивается), остальные исправления — только найденные последней проверкой
    if repair_id not in {i.get("id") for i in rep.get("items", [])} and not boot_ca and repair_id not in ("sip_enable", "sip_disable"):
        raise HTTPException(status_code=409, detail="Эта проблема сейчас не обнаружена — обновите проверку")
    try:
        rid = ch.request("repair", by=su.sam_account_name, repair=repair_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось передать запрос помощнику ({getattr(exc, 'strerror', None) or exc})") from None
    request.app.state.journal.emit("system", "repair_requested", level="warn", user=su.sam_account_name, ip=client_ip(request),
                                   message=f"запрошено автоматическое исправление «{repair_id}»", data={"repair": repair_id, "request_id": rid})
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="system.repair", target_type="system", target_id=repair_id,
                      ip=client_ip(request), details={"repair": repair_id, "request_id": rid})
    await db.commit()
    return {"request_id": rid}


async def _fix_ldap_legacy(request: Request, su: SessionUser, db: AsyncSession) -> dict:
    from ..services.legacy_ldap import LegacyImportError  # noqa: PLC0415

    try:
        out = await request.app.state.legacy_ldap.import_now(db, su.display_name)
    except LegacyImportError as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc), "stages": exc.stages}) from None
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="ldap.legacy_import", target_type="ldap_profile", target_id="legacy",
                      ip=client_ip(request), details={"profiles": out["profiles"], "ca_added": out["ca_added"], "groups_added": out["groups_added"]})
    await db.commit()
    d = request.app.state.directory
    if hasattr(d, "reload"):
        await d.reload(db)
    request.app.state.legacy_ldap.last_error = ""
    return {"done": True, **out}
