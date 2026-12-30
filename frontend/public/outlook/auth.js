/* Окно входа надстройки Outlook (Office dialog). Страница открыта на этом же сервере, поэтому браузерная сессия, пароль, 2FA и CAPTCHA работают как обычно.
 * Нет сессии — переходим на страницу входа с возвратом сюда; есть — выпускаем токен надстройки и отдаём его панели через messageParent.
 * Ошибка уходит панели кодом (auth_unavailable, forbidden, disabled, auth_failed): текст для пользователя панель берёт из своего словаря. */
(function () {
  "use strict";
  var sent = false;

  function say(text, isErr) {
    var el = document.getElementById("status");
    if (el) { el.textContent = text; el.className = isErr ? "err" : ""; }
    var box = document.getElementById("auth");
    if (box && isErr) box.className = "auth done";
  }

  function done(payload) {
    if (sent) return;
    sent = true;
    try { Office.context.ui.messageParent(JSON.stringify(payload)); } catch (e) { say("Окно можно закрыть.", false); }
  }

  function fail(code, text) {
    say(text, true);
    done({ error: text, code: code });
  }

  /* fetch, а где его нет (Internet Explorer 11) — XMLHttpRequest с тем же видом ответа ({status, json()}) */
  function request(url, opts) {
    if (typeof window.fetch === "function") return fetch(url, opts);
    return new Promise(function (resolve, reject) {
      var x = new XMLHttpRequest(), h, hs = (opts && opts.headers) || {};
      x.open((opts && opts.method) || "GET", url, true);
      x.withCredentials = true;
      for (h in hs) { if (hs.hasOwnProperty(h)) x.setRequestHeader(h, hs[h]); }
      x.onload = function () {
        resolve({ status: x.status, json: function () { return new Promise(function (ok, bad) { try { ok(JSON.parse(x.responseText || "{}")); } catch (e) { bad(e); } }); } });
      };
      x.onerror = function () { reject(new Error("network")); };
      x.send((opts && opts.body) || null);
    });
  }

  function get(url, opts) {
    /* сервер может зависнуть за прокси: окно не ждёт дольше 20 с */
    return Promise.race([request(url, opts), new Promise(function (_, reject) { setTimeout(function () { reject(new Error("timeout")); }, 20000); })]);
  }

  function toApp() { location.replace("/?next=" + encodeURIComponent("/outlook/auth.html")); }

  /* Нет сеанса браузера: логин и пароль прямо в окне (тот же серверный вход, что у панели: ограничения попыток, CAPTCHA, правила допуска, аудит).
     Нужен дополнительный шаг (2FA, CAPTCHA, смена пароля) — основное приложение. */
  function showForm() {
    var form = document.getElementById("form"), btn = document.getElementById("submit");
    if (!form) { toApp(); return; }
    say("Войдите учётной записью Peregovorka.", false);
    var sp = document.querySelector(".spinner"); if (sp) sp.style.display = "none";
    form.hidden = false;
    document.getElementById("login").focus();
    form.onsubmit = function (ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      var login = document.getElementById("login").value, pw = document.getElementById("password").value;
      if (!login || !pw) { say("Введите логин и пароль.", true); return false; }
      btn.disabled = true; say("Проверяем…", false);
      get("/api/v1/outlook/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ login: login, password: pw }) }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          var d = (j && j.detail) || {};
          if (r.status === 200 && j.token) { say("Готово, возвращаемся в Outlook…", false); done({ token: j.token, expires_in: j.expires_in }); return; }
          if (r.status === 409 && d.multifactor && /^https:\/\//.test(d.multifactor.url)) { waitMultifactor(form, d.multifactor); return; }
          if (r.status === 409 || r.status === 428) { say("Нужен дополнительный шаг входа…", false); toApp(); return; }
          btn.disabled = false;
          document.getElementById("password").value = "";
          say(String(d.message || (typeof d === "string" ? d : "") || (r.status === 401 ? "Неверный логин или пароль." : "Не удалось войти.")), true);
          var box = document.getElementById("auth"); if (box) box.className = "auth";
        });
      }, function () { btn.disabled = false; say("Сервер не отвечает. Повторите попытку.", true); });
      return false;
    };
  }

  /* MULTIFACTOR: подтверждение открывается ссылкой в обычном браузере, окно спрашивает сервер — без основного приложения (в IE 11 оно не открывается). */
  function waitMultifactor(form, m) {
    var until = Date.now() + (m.expires_in || 300) * 1000;
    var link = document.createElement("a");
    link.className = "btn primary"; link.href = m.url; link.target = "_blank"; link.rel = "noopener";
    link.appendChild(document.createTextNode("Подтвердить вход"));
    form.hidden = true;
    form.parentNode.appendChild(link);
    say("Пароль принят. Подтвердите вход на странице MULTIFACTOR — окно войдёт само.", false);
    var stop = function (text) { link.parentNode.removeChild(link); form.hidden = false; document.getElementById("password").value = ""; document.getElementById("submit").disabled = false; say(text, true); };
    var tick = function () {
      if (Date.now() > until) { stop("Время подтверждения истекло. Введите пароль ещё раз."); return; }
      get("/api/v1/outlook/login/multifactor", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ challenge: m.challenge }) }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          if (r.status === 200 && j.token) { say("Готово, возвращаемся в Outlook…", false); done({ token: j.token, expires_in: j.expires_in }); return; }
          if (r.status === 200 || r.status === 429 || r.status >= 500) { setTimeout(tick, 2000); return; }
          stop(String((j.detail && j.detail.message) || "Вход не подтверждён."));
        });
      }, function () { setTimeout(tick, 2000); });
    };
    setTimeout(tick, 2000);
  }

  function run() {
    var browserStep = /[?&]step=browser/.test(location.search);
    get("/api/v1/auth/me", { credentials: "same-origin" }).then(function (r) {
      if (r.status === 401) { if (browserStep) toApp(); else showForm(); return null; }
      if (r.status >= 500) throw new Error("server");
      return r.json().then(function (me) {
        say("Выдаём доступ для Outlook…", false);
        return get("/api/v1/outlook/token", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": me.csrf_token } });
      });
    }).then(function (r) {
      if (!r) return;
      if (r.status === 401) { showForm(); return; }
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (r.status === 200 && j.token) { say("Готово, возвращаемся в Outlook…", false); done({ token: j.token, expires_in: j.expires_in }); return; }
        var msg = String((j.detail && (j.detail.message || j.detail)) || "Не удалось получить доступ.");
        fail(r.status === 403 ? "forbidden" : r.status === 404 ? "disabled" : r.status >= 500 ? "auth_unavailable" : "auth_failed", msg);
      });
    }).catch(function () { fail("auth_unavailable", "Сервер авторизации временно недоступен."); });
  }

  if (typeof Office !== "undefined" && Office.onReady) Office.onReady(run); else run();
})();
