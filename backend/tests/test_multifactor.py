"""Второй фактор через MULTIFACTOR: кому положен, полный вход, проверка токена, закрытый отказ и обходные пути (доверенное устройство, Outlook, код из приложения)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.hashes import SHA256
from fakeredis import FakeAsyncRedis

from app import cli
from app.services import multifactor as mf
from app.services.settings import MultifactorSettings

from .conftest import OTHER_GROUP, STAFF_GROUP, login, make_settings, put_settings, running_app
from .test_desktop_trust import DESK, resume
from .test_local_admin_ldap import make_local_admin

API = "/api/v1"
KEY, SECRET = "rs_example", "example-secret"
PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def jwks() -> dict:
    n = PRIV.public_key().public_numbers()
    return {"keys": [{"kty": "RSA", "alg": "RS256", "kid": "k1", "e": b64(n.e.to_bytes(3, "big")), "n": b64(n.n.to_bytes(256, "big"))}]}


class Service:
    """Подставная MULTIFACTOR: запоминает запросы и выписывает токены."""

    def __init__(self):
        self.requests: list[dict] = []
        self.jwks_calls = 0
        self.fail: str | None = None

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if self.fail == "down":
            raise httpx.ConnectError("down")
        if r.url.path == "/ping":
            return httpx.Response(200, json={"model": "Pong", "success": True})
        if r.url.path == "/.well-known/jwks.json":
            self.jwks_calls += 1
            return httpx.Response(200, json=jwks())
        if r.headers.get("authorization") != "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode():
            return httpx.Response(401)
        body = json.loads(r.content)
        if not body.get("identity"):
            return httpx.Response(400, json={"success": False, "message": "identity"})
        if self.fail == "rejected":
            return httpx.Response(200, json={"success": False, "message": "Пользователь заблокирован"})
        self.requests.append(body)
        rid = f"Req{len(self.requests):04d}"
        return httpx.Response(200, json={"success": True, "model": {"id": rid, "url": f"https://access.example.org/{rid}"}})

    def token(self, alg="RS256", kid="k1", secret=SECRET, **over) -> str:
        now = int(time.time())
        claims = {"iss": "https://access.example.org", "aud": KEY, "sub": self.requests[-1]["identity"], "jti": f"Req{len(self.requests):04d}", "iat": now, "exp": now + 300, **over}
        msg = f"{b64(json.dumps({'typ': 'JWT', 'alg': alg, 'kid': kid}).encode())}.{b64(json.dumps(claims).encode())}"
        sig = PRIV.sign(msg.encode(), PKCS1v15(), SHA256()) if alg == "RS256" else hmac.new(secret.encode(), msg.encode(), hashlib.sha256).digest() if alg == "HS256" else b""
        return f"{msg}.{b64(sig)}"


@pytest.fixture
def svc():
    return Service()


@pytest.fixture
def client(tmp_path, directory, svc):
    with running_app(make_settings(tmp_path), directory, transports={"multifactor": httpx.MockTransport(svc)}) as c:
        yield c


def on(client, **over):
    put_settings(client, "multifactor", **{"enabled": True, "api_key": KEY, "api_secret": SECRET, "scope": "selected",
                                          "members": [{"subject_type": "group", "subject_ref": STAFF_GROUP}], **over})
    anon(client)


def anon(client):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)


def step1(client, user="alice", **headers):
    anon(client)
    return client.post(f"{API}/auth/login", json={"login": user, "password": f"{user}-pass"}, headers=headers)


def back(client, token, method="POST"):
    """Возврат со страницы MULTIFACTOR; ответ — часть адреса после «#»."""
    url = f"{API}/auth/multifactor/callback"
    r = client.post(url, data={"accessToken": token}, headers={"Origin": "https://access.example.org"}, follow_redirects=False) if method == "POST" \
        else client.get(url, params={"accessToken": token}, follow_redirects=False)
    assert r.status_code == 303 and "set-cookie" not in r.headers, "возврат сам сеанса не открывает"
    return r.headers["location"].removeprefix("/mfa#")


def finish(client, challenge, code=None):
    return client.post(f"{API}/auth/login/multifactor", json={"challenge": challenge, "code": code})


def sign_in(client, svc, user="alice", ua=None):
    r = step1(client, user, **({"User-Agent": ua} if ua else {}))
    ch = r.json()["challenge"]
    return finish(client, ch, back(client, svc.token()).removeprefix("code="))


# ------------------------------------------------------------------------------------------ политика
def test_policy_by_group_user_everyone_and_local():
    def cfg(**kw):
        return MultifactorSettings(enabled=True, **kw)

    grp, usr = {"subject_type": "group", "subject_ref": "CN=Pilot,DC=example,DC=org"}, {"subject_type": "user", "subject_ref": "AAAA-1"}
    who = dict(ad_guid="aaaa-1", groups={"cn=pilot,dc=example,dc=org"})
    assert not mf.applies(MultifactorSettings(scope="all"), **who), "по умолчанию выключено"
    assert mf.applies(cfg(members=[grp]), **who) and mf.applies(cfg(members=[usr]), **who) and mf.applies(cfg(members=[grp, usr]), ad_guid="aaaa-1", groups=())
    assert not mf.applies(cfg(members=[grp, usr]), ad_guid="bbbb-2", groups={"cn=pilotx,dc=example,dc=org"})
    assert not mf.applies(cfg(), **who), "пустой список — никому"
    assert mf.applies(cfg(scope="all"), ad_guid="bbbb-2", groups=())
    assert not mf.applies(cfg(scope="all"), ad_guid="local-1", groups=(), local=True), "запасной вход не зависит от внешней службы, пока это не отмечено"
    assert mf.applies(cfg(local_admin=True), ad_guid="local-1", groups=(), local=True)


def test_identity_formats_and_missing_field():
    u = dict(sam="ivanov", upn="ivanov@example.org", email="i.ivanov@example.org")
    assert mf.identity_of(MultifactorSettings(), **u) == "ivanov"
    assert mf.identity_of(MultifactorSettings(netbios="CORP\\"), **u) == "CORP\\ivanov"
    assert mf.identity_of(MultifactorSettings(identity="upn"), **u) == "ivanov@example.org"
    assert mf.identity_of(MultifactorSettings(identity="email"), **u) == "i.ivanov@example.org"
    with pytest.raises(mf.MultifactorError) as e:
        mf.identity_of(MultifactorSettings(identity="email"), sam="ivanov", upn=None, email=" ")
    assert e.value.code == "mfa_no_identity"


def test_login_is_unchanged_until_enabled_and_for_people_outside_the_policy(client, svc):
    assert "csrf_token" in step1(client).json()
    on(client)
    assert step1(client).json()["multifactor_required"] is True
    assert "csrf_token" in step1(client, "carol").json(), "группа не выбрана — прежний вход"
    on(client, members=[{"subject_type": "group", "subject_ref": OTHER_GROUP}])
    assert "csrf_token" in step1(client).json() and "multifactor_required" in step1(client, "carol").json()
    on(client, enabled=False)
    assert "csrf_token" in step1(client, "carol").json(), "отключили — вернулся прежний порядок"
    assert len(svc.requests) == 2


def test_enabling_needs_keys_and_the_secret_is_never_shown(client):
    login(client, "root")
    r = client.put(f"{API}/admin/settings/multifactor", json={"enabled": True})
    assert r.status_code == 422 and "API Key" in r.json()["detail"]
    assert client.put(f"{API}/admin/settings/multifactor", json={"api_url": "http://api.example.org"}).status_code == 422
    assert client.put(f"{API}/admin/settings/multifactor", json={"api_url": "api.example.org"}).json()["api_url"] == "https://api.example.org"      # без схемы: её WAF не пропускает
    on(client)
    login(client, "root")
    r = client.get(f"{API}/admin/settings/multifactor")
    assert SECRET not in r.text and r.json()["api_secret_set"] is True
    assert client.put(f"{API}/admin/settings/multifactor", json={"api_secret": ""}).status_code == 422, "включённую интеграцию без секрета не оставить"


# ------------------------------------------------------------------------------------------ вход
@pytest.mark.parametrize("alg", ["RS256", "HS256"])
@pytest.mark.parametrize("method", ["POST", "GET"])
def test_full_login_in_the_same_browser(client, svc, alg, method):
    on(client)
    r = step1(client, Origin="http://testserver")
    ch = r.json()["challenge"]
    assert not client.cookies and r.json()["url"].startswith("https://")
    assert svc.requests[-1] == {"identity": "alice", "language": "ru", "callback": {"action": "http://testserver/api/v1/auth/multifactor/callback", "target": "_self"}}
    assert finish(client, ch).json() == {"pending": True}
    code = back(client, svc.token(alg), method).removeprefix("code=")
    assert finish(client, ch).json() == {"pending": True}, "одного возврата мало: нужен код из того же браузера или согласие"
    assert finish(client, ch, "x" * 43).json() == {"pending": True}
    r = finish(client, ch, code)
    assert r.status_code == 200 and r.json()["user"]["sam_account_name"] == "alice" and not r.json()["must_enroll_totp"]
    assert client.get(f"{API}/auth/me").status_code == 200
    anon(client)
    assert finish(client, ch, code).status_code == 401, "второй сеанс по тому же подтверждению не открыть"


def test_app_login_confirmed_in_another_browser(client, svc):
    on(client)
    ch = step1(client, **{"User-Agent": DESK["User-Agent"]}).json()["challenge"]
    code = back(client, svc.token()).removeprefix("code=")
    d = client.post(f"{API}/auth/multifactor/info", json={"code": code}).json()
    assert d["login"] == "alice" and "Peregovorka для Windows" in d["device"] and d["ip"]
    assert finish(client, ch).json() == {"pending": True}
    assert client.post(f"{API}/auth/multifactor/decide", json={"code": code, "approve": True}).status_code == 204
    assert client.post(f"{API}/auth/multifactor/decide", json={"code": code, "approve": True}).status_code == 401, "согласие одноразовое"
    assert finish(client, ch).json()["user"]["sam_account_name"] == "alice"


def test_it_was_not_me_stops_the_login_and_is_audited(client, svc):
    on(client)
    ch = step1(client).json()["challenge"]
    code = back(client, svc.token()).removeprefix("code=")
    assert client.post(f"{API}/auth/multifactor/decide", json={"code": code, "approve": False}).status_code == 204
    r = finish(client, ch, code)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_denied"
    login(client, "root")
    assert "auth.multifactor_failed" in client.get(f"{API}/admin/audit").text


def test_cancel_makes_a_late_confirmation_useless(client, svc):
    on(client)
    ch = step1(client).json()["challenge"]
    assert client.post(f"{API}/auth/multifactor/cancel", json={"challenge": ch}).status_code == 204
    assert back(client, svc.token()) == "error=mfa_expired" and finish(client, ch).status_code == 401


# ------------------------------------------------------------------------------------------ токен
@pytest.mark.parametrize("bad", [dict(aud="rs_other"), dict(sub="bob"), dict(exp=1), dict(iat=1), dict(iat=int(time.time()) + 9000), dict(alg="none"), dict(alg="HS256", secret="wrong"),
                                 dict(alg="HS256", secret=""), dict(kid="unknown")])
def test_forged_foreign_and_expired_tokens_are_rejected(client, svc, bad):
    on(client)
    ch = step1(client).json()["challenge"]
    assert back(client, svc.token(**bad)) == "error=mfa_bad_token"
    assert finish(client, ch).json() == {"pending": True}
    assert back(client, svc.token()).startswith("code="), "подделка не гасит настоящий запрос"


def test_token_cannot_be_replayed_or_used_for_another_request(client, svc):
    on(client)
    step1(client)
    first = svc.token()
    assert back(client, first).startswith("code=")
    assert back(client, first) == "error=mfa_used"
    ch2 = step1(client).json()["challenge"]
    assert back(client, first) == "error=mfa_used" and finish(client, ch2).json() == {"pending": True}


def test_garbage_does_not_reach_multifactor_or_the_audit(client, svc):
    on(client)
    step1(client)
    before = svc.jwks_calls
    assert back(client, "мусор") == "error=mfa_invalid" and back(client, svc.token(jti="Unknown1")) == "error=mfa_expired"
    assert back(client, "") == "error=mfa_denied"
    for _ in range(3):
        assert back(client, svc.token(kid="unknown")) == "error=mfa_bad_token"
    assert svc.jwks_calls - before == 1, "незнакомый ключ не заставляет перечитывать список на каждый запрос"


# ------------------------------------------------------------------------------------------ закрытый отказ
def test_no_fallback_when_the_service_is_down_or_keys_are_wrong(client, svc):
    on(client)
    svc.fail = "down"
    r = step1(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "mfa_unavailable" and not client.cookies
    svc.fail = "rejected"
    r = step1(client)
    assert r.status_code == 403 and "Пользователь заблокирован" in r.json()["detail"]["message"]
    svc.fail = None
    on(client, api_secret="wrong")
    r = step1(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "mfa_misconfigured" and "401" not in r.json()["detail"]["message"]


def test_a_lost_secret_does_not_switch_the_second_factor_off(client):
    """Ключ APP_MASTER_KEY сменился: секрет не расшифровать. Настройка «включено» обязана пережить это, иначе вход остался бы с одним паролем."""
    on(client)
    st = client.app_obj.state
    st.settings_svc._box = None
    st.settings_svc.invalidate()
    r = step1(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "mfa_misconfigured"


def test_requests_per_person_are_limited(client):
    on(client)
    codes = [step1(client).status_code for _ in range(mf.USER_REQUESTS + 1)]
    assert codes == [200] * mf.USER_REQUESTS + [429]


# ------------------------------------------------------------------------------------------ обходные пути
def test_replaces_the_builtin_code_even_if_it_is_mandatory(client, svc):
    on(client)
    put_settings(client, "auth_security", totp_policy="all")
    r = sign_in(client, svc)
    assert r.status_code == 200 and r.json()["must_enroll_totp"] is False
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    st = client.get(f"{API}/auth/totp/status").json()
    assert st["multifactor"] is True and st["required"] is False
    assert client.post(f"{API}/auth/totp/setup", json={"password": "alice-pass"}).status_code == 409


def test_a_code_challenge_issued_before_the_policy_no_longer_works(client):
    from .test_totp import _enroll, totp

    put_settings(client, "auth_security", totp_policy="optional")
    _, secret, _ = _enroll(client)
    ch = step1(client).json()["challenge"]
    on(client)
    r = client.post(f"{API}/auth/login/totp", json={"challenge": ch, "code": totp.code_at(secret, time.time() + 30)})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_expired"


def test_trusted_device_must_sign_in_again_and_then_keeps_working(client, svc):
    r = step1(client, **{"User-Agent": DESK["User-Agent"]})
    old = client.post(f"{API}/desktop/trust", headers={**DESK, "X-CSRF-Token": r.json()["csrf_token"]}).json()["token"]
    on(client)
    assert resume(client, old).status_code == 401, "доверие выдано без второго фактора"
    r = sign_in(client, svc, ua=DESK["User-Agent"])
    new = client.post(f"{API}/desktop/trust", headers={**DESK, "X-CSRF-Token": r.json()["csrf_token"]}).json()["token"]
    r = resume(client, new)
    assert r.status_code == 200
    assert resume(client, r.json()["token"]).status_code == 200, "признак переходит в следующий токен"


def test_outlook_panel_confirms_in_multifactor_without_the_window(client, svc):
    put_settings(client, "outlook", enabled=True)
    anon(client)

    def panel():
        return client.post(f"{API}/outlook/login", json={"login": "alice", "password": "alice-pass"})

    def poll(challenge):
        return client.post(f"{API}/outlook/login/multifactor", json={"challenge": challenge})

    tok = {"Authorization": "Bearer " + panel().json()["token"]}
    on(client)
    r = panel()
    d = r.json()["detail"]
    assert r.status_code == 409 and d["reason"] == "multifactor" and d["multifactor"]["url"].startswith("https://")
    ch = d["multifactor"]["challenge"]
    assert client.post(f"{API}/outlook/token/refresh", headers=tok).status_code == 401
    assert poll(ch).json() == {"pending": True}
    assert finish(client, ch).status_code == 401, "по подтверждению панели сеанс браузера не открывается"
    code = back(client, svc.token()).removeprefix("code=")
    assert client.post(f"{API}/auth/multifactor/decide", json={"code": code, "approve": True}).status_code == 204
    r = poll(ch)
    assert r.status_code == 200 and "set-cookie" not in r.headers, r.text
    new = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.get(f"{API}/outlook/me", headers=new).status_code == 200
    assert client.post(f"{API}/outlook/token/refresh", headers=new).status_code == 200, "подтверждённый вход продлевается"
    assert poll(ch).status_code == 401, "второй токен по тому же подтверждению не получить"
    ch2 = sign_in_challenge(client)
    assert poll(ch2).status_code == 401, "подтверждение браузера панели не годится"
    anon(client)


def sign_in_challenge(client):
    return step1(client).json()["challenge"]


def test_outlook_window_does_not_reuse_a_session_opened_before_multifactor(client, svc):
    put_settings(client, "outlook", enabled=True)
    anon(client)
    csrf = client.post(f"{API}/auth/login", json={"login": "alice", "password": "alice-pass"}).json()["csrf_token"]
    saved = dict(client.cookies)
    on(client)
    client.cookies.clear()
    client.cookies.update(saved)
    assert client.post(f"{API}/outlook/token", headers={"X-CSRF-Token": csrf}).status_code == 401
    csrf = sign_in(client, svc).json()["csrf_token"]
    t2 = client.post(f"{API}/outlook/token", headers={"X-CSRF-Token": csrf})
    assert t2.status_code == 200, t2.text
    anon(client)


# ------------------------------------------------------------------------------------------ администратор
def test_connection_check_names_the_broken_step(client, svc):
    on(client, enabled=False)
    login(client, "root")
    d = client.post(f"{API}/admin/multifactor/check").json()
    assert d["ok"] is True and [s["name"] for s in d["steps"]] == ["Связь", "Ключи подписи", "Ключи ресурса"] and not svc.requests, d
    client.put(f"{API}/admin/settings/multifactor", json={"api_secret": "wrong"})
    d = client.post(f"{API}/admin/multifactor/check").json()
    assert d["ok"] is False and d["steps"][-1]["name"] == "Ключи ресурса" and not d["steps"][-1]["ok"]
    svc.fail = "down"
    d = client.post(f"{API}/admin/multifactor/check").json()
    assert not d["ok"] and len(d["steps"]) == 1 and "443" in d["steps"][0]["message"]
    login(client, "alice")
    assert client.post(f"{API}/admin/multifactor/check").status_code == 403


def test_trial_confirmation_works_before_enabling_and_never_signs_in(client, svc):
    on(client, enabled=False)
    login(client, "root")
    r = client.post(f"{API}/admin/multifactor/test", json={"login": "alice"}).json()
    assert r["identity"] == "alice" and r["covered"] is True

    def st():
        return client.post(f"{API}/admin/multifactor/test/status", json={"challenge": r["challenge"]}).json()["status"]

    assert st() == "wait"
    assert back(client, svc.token()) == "test" and st() == "confirmed"
    assert finish(client, r["challenge"]).status_code == 401, "проверка не даёт сеанса"
    assert client.post(f"{API}/admin/multifactor/test", json={"login": "carol"}).json()["covered"] is False
    assert client.post(f"{API}/admin/multifactor/test", json={"login": "nobody"}).status_code == 404
    login(client, "alice")
    assert client.post(f"{API}/admin/multifactor/test", json={"login": "bob"}).status_code == 403


def test_local_admin_is_covered_only_by_the_tick_and_the_console_reset_removes_it(client, svc, monkeypatch, capsys):
    """«Для всех» запасного администратора не касается; если его всё же включили, а служба недоступна, вход возвращает admin-reset на сервере."""
    pw = "Qm4-Rt8w-Yn2k-Bd6x"
    make_local_admin(client, pw, must_change=False)

    def enter(password):
        anon(client)
        return client.post(f"{API}/auth/login", json={"login": "admin", "password": password})

    st = client.app_obj.state
    st.settings_svc._ttl = 0                              # правка из консоли видна сразу, без ожидания кэша
    on(client, scope="all", members=[], local_admin=True)
    svc.fail = "down"
    assert enter(pw).status_code == 503
    monkeypatch.setattr(cli, "Settings", lambda: st.settings)
    monkeypatch.setattr(cli.Redis, "from_url", lambda *a, **kw: FakeAsyncRedis(decode_responses=True))
    assert cli.main(["admin-reset"]) == 0
    new = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("PASSWORD=")).removeprefix("PASSWORD=")
    assert enter(new).json().get("csrf_token"), "«Для всех» осталось, но запасной вход от службы больше не зависит"


@pytest.mark.parametrize("reply,ok", [(httpx.Response(400, json={"success": False}), True), (httpx.Response(200, json={"success": False}), True),
                                      (httpx.Response(404, json={"success": False}), False), (httpx.Response(302, headers={"location": "https://x.example.org"}), False),
                                      (httpx.Response(200, text="<html>proxy</html>"), False), (httpx.Response(400, text="blocked"), False)])
def test_key_check_accepts_only_the_answer_of_the_service(reply, ok):
    """Пустой запрос проверяет ключи: перенаправление, 404 и страница прокси — не подтверждение."""
    base = Service()
    check = mf.Multifactor(FakeAsyncRedis(decode_responses=True), transport=httpx.MockTransport(lambda r: reply if r.url.path == "/access/requests" else base(r)))
    res = asyncio.run(check.check(MultifactorSettings(api_key=KEY, api_secret=SECRET)))
    assert {s["name"]: s["ok"] for s in res["steps"]}["Ключи ресурса"] is ok, res
