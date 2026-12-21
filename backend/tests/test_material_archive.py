"""После переезда: документы проверяются там, куда их выгрузили; ссылки выведенного хранилища отсоединяются и возвращаются партией; свой паспорт встречи — не «неизвестный файл»."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import ChatAttachment, Protocol, Recording
from app.services import manifest as mf

from .conftest import login, put_settings
from .test_storage_sync import files, finished_meeting, prof, rec_rows, settings, sync  # noqa: F401 — фикстура settings

API = "/api/v1/admin/storage-sync/archive"


def new_profile(client, settings, name="Новый сервер", sub="fs2"):
    login(client, "root")
    return client.post("/api/v1/admin/storages", json={"name": name, "kind": "local", "config": {"local_path": str(Path(settings.data_dir) / sub)}}).json()


def switch_all(client, pid):
    put_settings(client, "storage", enabled=True, profile_id=pid)
    put_settings(client, "audio_storage", enabled=True, profile_id=pid, keep_local_copy=False)
    put_settings(client, "chat_files", profile_id=pid)


def old_profile_id(client):
    login(client, "root")
    return next(p["id"] for p in client.get("/api/v1/admin/storages").json()["items"] if p["name"] == "Файловый сервер")


def db_call(client, fn):
    async def run():
        async with client.app_obj.state.session_maker() as db:
            out = await fn(db)
            await db.commit()
            return out
    return client.portal.call(run)


@pytest.mark.parametrize("legacy_meta", [False, True], ids=["profile-in-meta", "before-0.92"])
def test_documents_are_checked_where_they_were_exported_after_the_document_storage_is_switched(client, settings, legacy_meta):
    prof(client, settings)
    finished_meeting(client, settings)
    if legacy_meta:                                   # документы до 0.92: профиль не записан, хранилище определяется по адресу
        async def drop(db):
            for p in (await db.execute(select(Protocol))).scalars():
                p.meta = {k: v for k, v in (p.meta or {}).items() if k != "profile"}
        db_call(client, drop)
    else:
        assert db_call(client, lambda db: db.execute(select(Protocol.meta))).scalars().first().get("profile")
    switch_all(client, new_profile(client, settings)["id"])
    rep = sync(client)
    assert rep["missing"] == 0 and rep["unavailable"] == 0 and not rep["details"]["suspicious"], rep
    assert rep["details"]["per_kind"]["протоколы и стенограммы"]["checked"] >= 1


def test_retired_storage_is_archived_by_the_admin_and_the_batch_can_be_returned(client, settings):
    fs = prof(client, settings)
    mid, _ = finished_meeting(client, settings)
    old = old_profile_id(client)
    switch_all(client, new_profile(client, settings)["id"])
    fs.rename(fs.with_name("fs-offline"))             # старую сетевую папку отключили навсегда
    rep = sync(client)
    assert rep["unavailable"] >= 5 and rep["missing"] == 0 and rep["status"] in ("partial", "unavailable")
    assert "Файловый сервер · Transcripts" in rep["details"]["labels"].values(), rep["details"]["labels"]      # понятные подписи вместо ключей

    login(client, "alice")
    assert client.get(API).status_code == 403
    assert client.post(f"{API}/preview", json={"profile_id": old}).status_code == 403
    login(client, "root")
    ov = client.get(API).json()
    assert [p["id"] for p in ov["retired"]] == [old] and ov["archived"] == 0
    in_use = next(p["id"] for p in client.get("/api/v1/admin/storages").json()["items"] if p["id"] != old)
    r = client.post(f"{API}/preview", json={"profile_id": in_use})
    assert r.status_code == 409 and "используется" in r.json()["detail"]

    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    assert pv["count"] == 5 and pv["reachable"] is False and pv["error"]
    assert pv["by_kind"] == {"записи": 1, "стенограммы, протоколы и резюме": 1, "переписка и доски": 1, "вложения чата": 2}
    assert pv["states"] == {"ok": 5} and pv["period"]["from"]
    assert client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"]}).status_code == 400          # без подтверждения
    assert client.post(f"{API}/apply", json={"profile_id": old, "token": "x" * 64, "confirm": True}).status_code == 409
    res = client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True}).json()
    assert res["count"] == 5
    assert client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True}).status_code == 409   # повторное нажатие
    assert any(a["action"] == "storage.archive.apply" for a in client.get("/api/v1/admin/audit").json())

    assert {r["file_state"] for r in rec_rows(client)} == {"archived"}
    rec = rec_rows(client)[0]
    assert client.get(f"/api/v1/meetings/{mid}/recordings/{rec['id']}").status_code == 410                         # без обращения к отключённой папке
    rep = sync(client)
    assert rep["unavailable"] == 0 and rep["missing"] == 0 and rep["status"] == "ok", "архивные ссылки сверка не проверяет"
    ov = client.get(API).json()
    assert ov["archived"] == 5 and ov["batches"][0]["count"] == 5 and ov["batches"][0]["profile"] == "Файловый сервер"
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    assert pv["count"] == 0 and pv["archived"] == 5

    back = client.post(f"{API}/undo", json={"batch_id": res["batch_id"]}).json()
    assert back["returned"] == 5 and back["skipped"] == {}
    assert {r["file_state"] for r in rec_rows(client)} == {"ok"}
    assert client.post(f"{API}/undo", json={"batch_id": res["batch_id"]}).status_code == 409
    assert sync(client)["unavailable"] >= 5, "возвращённые ссылки снова проверяются"
    assert client.get(API).json()["batches"][0]["undone_at"]


def test_undo_skips_objects_whose_state_changed_and_returns_moved_ones_for_a_new_check(client, settings):
    fs = prof(client, settings)
    finished_meeting(client, settings)
    old = old_profile_id(client)
    switch_all(client, new_profile(client, settings)["id"])
    fs.rename(fs.with_name("fs-offline"))
    login(client, "root")
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    res = client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True}).json()

    async def change(db):
        rec = (await db.execute(select(Recording))).scalars().one()
        rec.file_state = "deleting"                              # после архивации запись начали удалять
        att = (await db.execute(select(ChatAttachment))).scalars().first()
        att.storage_key = "другая папка/" + att.storage_key.rsplit("/", 1)[-1]     # вложение выгрузили заново в другое место
    db_call(client, change)
    back = client.post(f"{API}/undo", json={"batch_id": res["batch_id"]}).json()
    assert back["returned"] == 4 and back["skipped"] == {"состояние изменилось после архивации": 1}
    assert {r["file_state"] for r in rec_rows(client)} == {"deleting"}
    states = db_call(client, lambda db: db.execute(select(ChatAttachment.file_state))).scalars().all()
    assert sorted(states) == ["ok", "ok"], "перенесённое вложение не застревает «в архиве»: его проверит следующая сверка"


def test_apply_refuses_when_materials_changed_after_preview_or_a_sync_is_running(client, settings):
    fs = prof(client, settings)
    finished_meeting(client, settings)
    old = old_profile_id(client)
    switch_all(client, new_profile(client, settings)["id"])
    fs.rename(fs.with_name("fs-offline"))
    login(client, "root")
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()

    async def mark(db):
        (await db.execute(select(Recording))).scalars().one().file_state = "missing"
    db_call(client, mark)
    r = client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True})
    assert r.status_code == 409 and "изменился" in r.json()["detail"]

    from app.models import StorageSyncRun

    async def running(db):
        db.add(StorageSyncRun(trigger="auto", status="running"))
    db_call(client, running)
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    r = client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True})
    assert r.status_code == 409 and "сверка" in r.json()["detail"]


def test_recording_with_a_copy_on_the_server_disk_is_not_archived(client, settings):
    fs = prof(client, settings)
    put_settings(client, "audio_storage", enabled=True, profile_id=old_profile_id(client), keep_local_copy=True)
    finished_meeting(client, settings)
    old = old_profile_id(client)
    switch_all(client, new_profile(client, settings)["id"])
    fs.rename(fs.with_name("fs-offline"))
    login(client, "root")
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    assert pv["count"] == 4 and pv["skipped"] == {"есть копия на диске сервера — доступна": 1}


def test_own_signed_manifest_is_not_an_unknown_file_but_a_foreign_one_is(client, settings):
    fs = prof(client, settings)
    mid, _ = finished_meeting(client, settings)
    tdir = files(fs, "Transcripts", "protocol.txt")[0].parent
    rel = tdir.relative_to(fs / "Transcripts").as_posix()
    key = client.app_obj.state.settings.app_master_key
    doc = mf.sign({"format": mf.FORMAT, "version": mf.VERSION, "dir": rel, "meeting": {"id": mid}, "files": []}, key)
    (tdir / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    assert sync(client)["orphans"] == 0
    doc["meeting"]["id"] = str(uuid.uuid4())                          # паспорт другой встречи (подпись уже не сходится)
    (tdir / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    rep = sync(client)
    assert rep["orphans"] == 1 and rep["details"]["orphans"][0]["path"].endswith("manifest.json")
    (tdir / "manifest.json").write_bytes(b"{" * (mf.CHUNK + 10))       # огромный повреждённый файл читается не дальше предела
    assert sync(client)["orphans"] == 1


def test_detached_links_survive_a_changed_retired_profile_a_stale_sync_does_not_block_and_deletion_skips_the_old_storage(client, settings):
    """Документы до 0.92 (хранилище — по адресу): правка адреса выведенного профиля не возвращает их в сверку; сверка, прерванная перезапуском
    (осталась «running»), не запрещает отсоединение; удаление встречи с отсоединёнными материалами не обращается к старому хранилищу."""
    from datetime import timedelta

    from app.models import StorageSyncRun, utcnow

    fs = prof(client, settings)
    mid, _ = finished_meeting(client, settings)

    async def legacy(db):
        for p in (await db.execute(select(Protocol))).scalars():
            p.meta = {k: v for k, v in (p.meta or {}).items() if k != "profile"}
        db.add(StorageSyncRun(trigger="auto", status="running", started_at=utcnow() - timedelta(hours=7)))
    db_call(client, legacy)
    old = old_profile_id(client)
    switch_all(client, new_profile(client, settings)["id"])
    fs.rename(fs.with_name("fs-offline"))
    login(client, "root")
    assert client.get("/api/v1/admin/storage-sync").json()["running"] is None, "прерванная сверка закрыта"
    pv = client.post(f"{API}/preview", json={"profile_id": old}).json()
    res = client.post(f"{API}/apply", json={"profile_id": old, "token": pv["token"], "confirm": True}).json()
    assert res["count"] == 5

    (Path(settings.data_dir) / "fs-moved").mkdir()
    r = client.patch(f"/api/v1/admin/storages/{old}", json={"config": {"local_path": str(Path(settings.data_dir) / "fs-moved")}})
    assert r.status_code == 200, r.text
    rep = sync(client)
    assert rep["unavailable"] == 0 and rep["missing"] == 0 and rep["status"] == "ok", rep
    r = client.delete(f"/api/v1/admin/storages/{old}")
    assert r.status_code == 409 and "лежат" in r.json()["detail"]

    assert client.delete(f"/api/v1/meetings/{mid}").status_code == 204
    assert rec_rows(client) == [] and db_call(client, lambda db: db.execute(select(ChatAttachment.id))).first() is None
