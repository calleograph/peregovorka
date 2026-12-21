from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import AuditLog, ConfigBackupRun
from app.services.auto_backup import NAME_RE, is_due, rotation_victims

from .conftest import login

API = "/api/v1/admin/auto-backup"
TZ = ZoneInfo("UTC")


def _setup(client, settings, **over):
    login(client, "root")
    p = client.post("/api/v1/admin/storages", json={"name": "Копии", "kind": "local", "config": {"local_path": str(Path(settings.data_dir) / "bk")}}).json()
    key = client.post(f"{API}/key", json={"password": "root-pass"}).json()["key"]
    st = client.put(f"{API}/settings", json={"enabled": True, "profile_id": p["id"], **over})
    assert st.status_code == 200, st.text
    return p, key


def test_rotation_keeps_newest_and_ignores_foreign_files():
    names = [f"peregovorka-config-202610{d:02d}-020000.pgcfg" for d in range(1, 6)] + ["notes.txt", "peregovorka-config-20261011-020000.pgcfg.sha256"]
    assert rotation_victims(names, 2) == ["peregovorka-config-20261003-020000.pgcfg", "peregovorka-config-20261002-020000.pgcfg", "peregovorka-config-20261001-020000.pgcfg"]
    assert rotation_victims(names, 10) == []
    assert not NAME_RE.match("../etc/passwd") and not NAME_RE.match("peregovorka-config-20261001-020000.pgcfg/..")


def _run(status, started):
    return ConfigBackupRun(kind="backup", trigger="auto", status=status, started_at=started)


def test_schedule_rules():
    now = datetime(2026, 10, 17, 3, 0, tzinfo=TZ)
    assert not is_due(now, "04:00", 1, None, TZ)                                          # время ещё не наступило
    assert is_due(now, "02:00", 1, None, TZ)                                              # ни разу не запускалась
    assert not is_due(now, "02:00", 1, _run("ok", now - timedelta(hours=1)), TZ)           # сегодня уже была
    assert is_due(now, "02:00", 1, _run("ok", now - timedelta(days=1)), TZ)
    assert not is_due(now, "02:00", 7, _run("ok", now - timedelta(days=3)), TZ)            # раз в неделю
    assert not is_due(now, "02:00", 1, _run("failed", now - timedelta(minutes=10)), TZ)    # повтор неудачи — не чаще раза в час
    assert is_due(now, "02:00", 1, _run("failed", now - timedelta(hours=2)), TZ)
    assert not is_due(now, "02:00", 1, _run("running", now - timedelta(minutes=5)), TZ)
    assert is_due(now, "02:00", 1, _run("running", now - timedelta(hours=3)), TZ)          # зависшее задание


def test_cannot_enable_without_key_or_storage(client):
    login(client, "root")
    assert client.put(f"{API}/settings", json={"enabled": True}).status_code == 422
    assert client.put(f"{API}/settings", json={"archive_key": "x"}).status_code == 422
    client.post(f"{API}/key", json={"password": "root-pass"})
    assert client.put(f"{API}/settings", json={"enabled": True}).status_code == 422       # ключ есть, хранилища нет
    assert client.post(f"{API}/key", json={"password": "wrong"}).status_code == 403


def test_backup_roundtrip_encrypted_verified_rotated_and_audited(client, settings):
    p, key = _setup(client, settings, keep=2)
    assert "archive_key" not in client.get(API).json()["settings"] and client.get(API).json()["settings"]["archive_key_set"] is True
    names = []
    for _ in range(3):
        r = client.post(f"{API}/run")
        assert r.status_code == 200 and r.json()["status"] == "ok", r.text
        names.append(r.json()["file_name"])
        # имена содержат секунды: повторный запуск в ту же секунду дал бы то же имя
        import time
        time.sleep(1.1)
    folder = Path(settings.data_dir) / "bk" / "ConfigBackups"
    files = sorted(f.name for f in folder.iterdir())
    assert not [f for f in files if f.endswith(".partial")]
    assert len([f for f in files if f.endswith(".pgcfg")]) == 2 and len([f for f in files if f.endswith(".sha256")]) == 2   # самая старая удалена вместе с суммой
    last = names[-1]
    blob = (folder / last).read_bytes()
    assert hashlib.sha256(blob).hexdigest() in (folder / f"{last}.sha256").read_text()
    assert key.encode() not in blob and b"peregovorka-config" not in blob[64:], "в хранилище только шифртекст"
    ver = client.post(f"{API}/verify", json={}).json()
    assert ver["status"] == "ok" and ver["file_name"] == last
    # повреждение файла обнаруживается проверкой
    (folder / last).write_bytes(blob[:-5] + b"xxxxx")
    bad = client.post(f"{API}/verify", json={"name": last}).json()
    assert bad["status"] == "failed" and "повреждена" in bad["message"]
    # скачивание: только с паролем, пишется в аудит
    assert client.post(f"{API}/download", json={"name": last, "password": "wrong"}).status_code == 403
    assert client.post(f"{API}/download", json={"name": "../../etc/passwd", "password": "root-pass"}).status_code == 404
    (folder / last).write_bytes(blob)
    d = client.post(f"{API}/download", json={"name": last, "password": "root-pass"})
    assert d.status_code == 200 and d.content == blob

    st = client.get(API).json()
    assert st["last_ok"]["file_name"] == last and st["stale"] is False and len(st["runs"]) >= 5

    async def rows():
        async with client.app_obj.state.session_maker() as db:
            return (await db.execute(select(AuditLog).where(AuditLog.action.like("backup.%")))).scalars().all()
    acts = [(r.action, r.result) for r in client.portal.call(rows)]
    for a in ("backup.create", "backup.verify", "backup.download", "backup.key_create", "backup.settings"):
        assert any(x[0] == a for x in acts), a
    assert ("backup.verify", "failure") in acts
    assert key not in str([r.details for r in client.portal.call(rows)])


def test_failed_backup_is_recorded_and_flags_stale(client, settings):
    p, key = _setup(client, settings)
    client.delete  # хранилище используется — удалять не будем; ломаем путь иначе
    from app.models import StorageProfile

    async def break_it():
        async with client.app_obj.state.session_maker() as db:
            row = await db.get(StorageProfile, __import__("uuid").UUID(p["id"]))
            row.config = {"local_path": "/proc/forbidden-outside-data-dir"}
            await db.commit()
    client.portal.call(break_it)
    r = client.post(f"{API}/run").json()
    assert r["status"] == "failed" and r["message"]
    st = client.get(API).json()
    assert st["stale"] is True and st["last_ok"] is None


def test_backup_check_in_setup_checklist(client, settings):
    login(client, "root")
    chk = client.post("/api/v1/admin/setup/check").json()
    row = next(c for c in chk["checks"] if c["id"] == "backup")
    assert row["status"] == "warn"                                                         # автокопирование выключено
    _setup(client, settings)
    assert client.post(f"{API}/run").json()["status"] == "ok"
    chk = client.post("/api/v1/admin/setup/check").json()
    assert next(c for c in chk["checks"] if c["id"] == "backup")["status"] == "ok"


def test_regular_user_has_no_access(client):
    login(client, "alice")
    assert client.get(API).status_code == 403
    assert client.post(f"{API}/download", json={"name": "x", "password": "x"}).status_code == 403


def test_orphaned_running_job_is_closed_with_reason_and_audit_but_a_live_one_is_not(client, settings, monkeypatch):
    """Стенд: задание running осталось от заменённого процесса, хотя позже копии создавались успешно (ПГ-004)."""
    import asyncio
    import concurrent.futures

    import pytest

    from app.models import utcnow
    from app.services import auto_backup as ab

    _setup(client, settings)
    state = client.app_obj.state

    async def add(minutes):
        async with state.session_maker() as db:
            run = ConfigBackupRun(kind="backup", trigger="auto", status="running", started_at=utcnow() - timedelta(minutes=minutes))
            db.add(run)
            await db.commit()
            return run.id

    orphan, fresh, alive, locked = (client.portal.call(add, m) for m in (60, 1, 60, 60))
    client.portal.call(lambda: state.redis.set(ab.ALIVE_KEY + str(alive), "1", ex=60))       # долгая операция: исполнитель жив
    client.portal.call(lambda: state.redis.set(ab.LOCK_KEY, str(locked), ex=60))            # блокировка у этого задания
    assert client.portal.call(state.auto_backup.close_orphans) == 1
    runs = {r["id"]: r for r in client.get(API).json()["runs"]}
    assert runs[str(orphan)]["status"] == "failed" and "прервано" in runs[str(orphan)]["message"] and runs[str(orphan)]["finished_at"]
    assert {runs[str(i)]["status"] for i in (fresh, alive, locked)} == {"running"}

    async def audit():
        async with state.session_maker() as db:
            return (await db.execute(select(AuditLog).where(AuditLog.action == "backup.reconcile"))).scalars().all()
    assert [a.target_id for a in client.portal.call(audit)] == [str(orphan)]

    # блокировку снимает и продлевает только владелец
    client.portal.call(lambda: state.redis.set(ab.LOCK_KEY, "чужое", ex=60))
    assert client.portal.call(lambda: ab._if_owner(state.redis, ab.LOCK_KEY, str(locked), None)) is False
    assert client.portal.call(lambda: state.redis.get(ab.LOCK_KEY)) == "чужое"
    assert client.post(f"{API}/run").status_code == 409
    assert client.portal.call(lambda: ab._if_owner(state.redis, ab.LOCK_KEY, "чужое", None)) is True
    assert client.portal.call(lambda: state.redis.get(ab.LOCK_KEY)) is None

    # прерванное задание (остановка сервера посреди копирования): блокировка и отметка снимаются, а running закрывается при следующей проверке
    monkeypatch.setattr(ab.AutoBackup, "_store", staticmethod(lambda *a: (_ for _ in ()).throw(asyncio.CancelledError())))
    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        client.portal.call(state.auto_backup.create, "manual", "root")
    monkeypatch.undo()
    assert client.portal.call(lambda: state.redis.get(ab.LOCK_KEY)) is None
    assert client.portal.call(lambda: state.auto_backup.close_orphans(timedelta(0))) == 3
    assert client.post(f"{API}/run").json()["status"] == "ok"


def test_heartbeat_survives_a_redis_error_and_takes_back_a_lost_lock(client, settings, monkeypatch):
    """Один сбой Redis не останавливает отметку «исполнитель жив» (иначе живое задание закрылось бы как прерванное), а потерянную блокировку
    (Redis перезапущен без сохранения) задание забирает снова."""
    import asyncio
    import types
    import uuid

    from app.services import auto_backup as ab

    _setup(client, settings)
    state = client.app_obj.state
    monkeypatch.setattr(ab, "ALIVE_TTL_S", 1)               # пульс каждые 0,25 с
    real_set, calls = state.redis.set, []

    async def flaky(*a, **kw):
        calls.append(a[0])
        if len(calls) == 1:
            raise ConnectionError("Redis перезапускается")
        return await real_set(*a, **kw)
    monkeypatch.setattr(state.redis, "set", flaky)
    run = types.SimpleNamespace(id=uuid.uuid4())

    async def go():
        async with state.auto_backup._alive(run, True):
            await asyncio.sleep(0.6)
            return await state.redis.exists(ab.ALIVE_KEY + str(run.id)), await state.redis.get(ab.LOCK_KEY)
    alive, lock = client.portal.call(go)
    assert alive and lock == str(run.id), calls
