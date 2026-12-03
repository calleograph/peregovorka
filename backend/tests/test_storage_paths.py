"""Адрес SMB целиком в API профилей файловых хранилищ."""
from .conftest import login


def test_update_smb_profile_with_a_full_path_preserves_account(client):
    login(client, "root")
    url = "/api/v1/admin/storages"
    created = client.post(url, json={
        "name": "Материалы", "kind": "smb", "secret": "only-a-test-secret",
        "config": {"smb_server": "files.example.org", "smb_share": "share", "smb_base_path": "Old",
                   "smb_domain": "CORP", "smb_username": "svc"},
    })
    assert created.status_code == 201, created.text
    profile_id = created.json()["id"]

    address = r"\\files.example.org\CommonDocs\Отдел ИТ\Переговорка"
    updated = client.patch(f"{url}/{profile_id}", json={"config": {"smb_path": f" {address}\\ "}})
    assert updated.status_code == 200, updated.text
    profile = updated.json()
    assert profile["address"] == address
    assert profile["config"] == {
        "smb_server": "files.example.org", "smb_share": "CommonDocs", "smb_base_path": r"Отдел ИТ\Переговорка",
        "smb_domain": "CORP", "smb_username": "svc",
    }
    assert profile["secret_set"] and "only-a-test-secret" not in updated.text
    assert client.get(url).json()["items"][0]["address"] == address

    root_share = client.patch(f"{url}/{profile_id}", json={"config": {"smb_path": r"\\files.example.org\CommonDocs"}})
    assert root_share.status_code == 200, root_share.text
    assert root_share.json()["config"]["smb_base_path"] == ""


def test_create_profile_accepts_smb_url_and_checks_path_before_saving(client):
    login(client, "root")
    url = "/api/v1/admin/storages"
    body = {"name": "Материалы", "kind": "smb", "config": {"smb_path": "smb://files.example.org:1445/share/Отдел%20ИТ/"}}
    created = client.post(url, json=body)
    assert created.status_code == 201, created.text
    profile = created.json()
    assert profile["address"] == r"\\files.example.org:1445\share\Отдел ИТ"

    rules = client.get("/api/v1/admin/network").json()["rules"]
    assert any(rule["port"] == "1445" and rule["where"] == "сервер → files.example.org" for rule in rules)

    for bad_path in (
        None, "", r"files.example.org\share", r"\\files.example.org", r"\\files.example.org\share\..\Folder",
        "file://files.example.org/share", "smb://files.example.org/share/%2e%2e",
        "smb://files.example.org/share/Folder%2fother", "smb://files.example.org/share?query",
        "smb://user:only-a-test-secret@files.example.org/share", "smb://files.example.org:0/share",
        "smb://files.example.org:65536/share",
    ):
        failed = client.patch(f"{url}/{profile['id']}", json={"config": {"smb_path": bad_path}})
        assert failed.status_code == 422, (bad_path, failed.text)
        assert "адрес сетевой папки" in failed.json()["detail"]
        assert "only-a-test-secret" not in failed.text
    assert client.get(url).json()["items"][0]["address"] == profile["address"]
