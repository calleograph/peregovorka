"""SMB: замена существующего файла, которую сервер отклоняет (STATUS_ACCESS_DENIED) — копия всё равно ложится на место, а настоящая ошибка не скрывается."""
from __future__ import annotations

import io
import socket

import pytest

from app.services.storage import SmbError, SmbStorage


def test_smb_uses_profile_account_for_files_on_the_default_port(monkeypatch):
    import smbclient

    default_cache = []

    def register(host, *, username, connection_cache, **kwargs):
        sessions = default_cache if connection_cache is None else connection_cache.setdefault(host, [])
        if username not in sessions:
            sessions.append(username)

    def open_file(path, *, username=None, connection_cache=None, **kwargs):
        sessions = default_cache if connection_cache is None else connection_cache["host"]
        return io.BytesIO((username or sessions[0] or "anonymous").encode())

    monkeypatch.setattr(smbclient, "register_session", register)
    monkeypatch.setattr(smbclient, "open_file", open_file)
    first = SmbStorage("host", "share", "", "first", "one", "CORP")
    second = SmbStorage("host", "share", "", "second", "two", "CORP")
    guest = SmbStorage("host", "share", "", "", "")
    assert first.read_bytes("file") == b"CORP\\first"
    assert second.read_bytes("file") == b"CORP\\second"
    assert guest.read_bytes("file") == b"anonymous"


def test_smb_profile_check_ignores_a_stale_credential_session(monkeypatch):
    import smbclient
    from smbprotocol.exceptions import SMBAuthenticationError

    connections = []

    def register(host, *, username, password, connection_cache, **kwargs):
        connections.append(connection_cache)
        if connection_cache is not None:
            raise SMBAuthenticationError("would expose user and password")

    monkeypatch.setattr(smbclient, "register_session", register)
    monkeypatch.setattr(smbclient, "open_file", lambda *args, **kwargs: io.BytesIO(b"ok"))
    storage = SmbStorage("host", "share", "", "writer", "old-password")
    assert storage.read_bytes("file") == b"ok"
    with storage.fresh_session(), pytest.raises(SmbError, match="проверьте домен|Проверьте домен") as err:
        storage.read_bytes("file")
    assert err.value.diagnostic() == {"stage": "connect", "code": "authentication_failed"}
    assert "would expose" not in str(err.value)
    assert storage.read_bytes("file") == b"ok"
    assert connections == [None, {}, None]


def test_smb_dns_failure_is_classified_without_disclosing_the_server(monkeypatch):
    import smbclient

    def register(*args, **kwargs):
        try:
            raise socket.gaierror(socket.EAI_NONAME, "private DNS name")
        except OSError as err:
            raise ValueError("private connection detail") from err

    monkeypatch.setattr(smbclient, "register_session", register)
    storage = SmbStorage("host", "share", "", "writer", "password")
    with pytest.raises(SmbError, match="Проверьте имя и DNS") as err:
        storage.write_bytes("file", b"test")
    assert err.value.diagnostic() == {"stage": "connect", "code": "dns_failed"}
    assert "private" not in str(err.value)


class FakeSmb:
    def __init__(self, deny_replace: bool):
        self.files: dict[str, bytes] = {}
        self.deny = deny_replace
        self.path = self

    def exists(self, p):
        return p in self.files

    def replace(self, src, dst):
        if self.deny and dst in self.files:
            from smbprotocol.exceptions import SMBOSError
            raise SMBOSError(0xc0000022, dst)
        self.files[dst] = self.files.pop(src)

    def remove(self, p):
        del self.files[p]

    def rename(self, src, dst):
        assert dst not in self.files
        self.files[dst] = self.files.pop(src)


@pytest.mark.parametrize("deny", [False, True])
def test_replace_falls_back_to_rename_when_the_server_refuses_to_overwrite(deny):
    smb = FakeSmb(deny)
    smb.files = {"old": b"old", "tmp": b"new"}
    SmbStorage._replace(smb, "tmp", "old")
    assert smb.files == {"old": b"new"}


def test_replace_preserves_the_previous_file_if_the_second_rename_fails(monkeypatch):
    smb = FakeSmb(True)
    smb.files = {"old": b"old", "tmp": b"new"}
    rename = smb.rename

    def fail(src, dst):
        if src == "tmp":
            raise PermissionError()
        rename(src, dst)

    monkeypatch.setattr(smb, "rename", fail)
    with pytest.raises(PermissionError):
        SmbStorage._replace(smb, "tmp", "old")
    assert smb.files == {"old": b"old", "tmp": b"new"}


def test_smb_interrupted_write_does_not_truncate_previous_document(monkeypatch):
    smb = FakeSmb(False)
    store = SmbStorage("host", "share", "", "user", "pw")
    path = store._unc("summary.md")
    smb.files[path] = b"old"

    def interrupted(path, mode):
        smb.files[path] = b"partial"
        raise TimeoutError()

    monkeypatch.setattr(store, "_session", lambda: smb)
    monkeypatch.setattr(store, "_mkdirs", lambda *args: None)
    monkeypatch.setattr(smb, "open_file", interrupted, raising=False)
    with pytest.raises(SmbError, match="записать файл"):
        store.write_bytes("summary.md", b"new")
    assert smb.files == {path: b"old"}


def test_replace_error_without_an_existing_target_is_not_hidden():
    smb = FakeSmb(True)
    smb.files = {}
    with pytest.raises(KeyError):                       # исходника нет — исключение доходит до вызывающего (он сообщит «не удалось записать»)
        SmbStorage._replace(smb, "tmp", "new")
