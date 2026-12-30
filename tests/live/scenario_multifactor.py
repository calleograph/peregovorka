"""Сценарий: второй фактор через MULTIFACTOR — настройка и проверка в админке, вход в браузере с уходом на страницу подтверждения и возвратом, отмена, вход поверх звонка и вход в приложении Windows
(настоящий Electron под Xvfb), когда подтверждение возвращается в другой браузер. Служба подставная: mock_multifactor.py на https://localhost:18444, её cert.pem — стенду в LDAP_CA_FILE.
BROWSER_FLAGS="--ignore-certificate-errors"; WITH_DESKTOP=1 — с приложением (нужны сборка desktop/ и DISPLAY). Не проверяет настоящую MULTIFACTOR, Windows и Android."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S
from scenario_storage_transfer import Api

MOCK = "https://localhost:18444"
FILL = """((sel, v) => { const el = document.querySelector(sel); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })); })"""
WAITING = "document.body.innerText.includes('Подтвердите вход в MULTIFACTOR')"
BTN = "[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==={0!r}&&!b.disabled)"
IN = "!!document.querySelector('.usermenu')"


async def click(c, label):
    ok = await c.wait_for("!!" + BTN.format(label), 20)
    S.check(f"кнопка «{label}» есть", ok)
    if ok:
        await c.js(BTN.format(label) + ".click()")


async def password(c, user):
    await c.wait_for("!!document.querySelector('input[autocomplete=username]')", 20)
    await c.js(f"{FILL}('input[autocomplete=username]', '{user}'); {FILL}('input[type=password]', '{user}-pass'); document.querySelector('form').requestSubmit()")


async def fits(c, name):
    for w, h in ((1366, 768), (390, 780)):
        await c.send("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
        await asyncio.sleep(0.4)
        S.check(f"{name}: нет горизонтальной прокрутки ({w}px)", await c.js("document.documentElement.scrollWidth<=innerWidth"))
        await c.shot(f"{name}-{w}")
    await c.send("Emulation.setDeviceMetricsOverride", width=1366, height=768, deviceScaleFactor=1, mobile=False)


async def admin(A):
    await A.goto("/admin?tab=auth_security", 2.5)
    S.check("блок MULTIFACTOR есть в «Вход и сеансы»", await A.wait_for("document.body.innerText.includes('Второй фактор через MULTIFACTOR')", 10))
    await click(A, "Проверить подключение")
    S.check("проверка подключения: всё в порядке", await A.wait_for("document.body.innerText.includes('Подключение работает')", 15))
    await A.js(f"{FILL}('input[aria-label=\"Логин для пробного подтверждения\"]', 'alice')")
    await click(A, "Пробное подтверждение")
    S.check("пробный запрос ждёт подтверждения", await A.wait_for("document.body.innerText.includes('Ждём подтверждения…')", 10))
    url = await A.js("[...document.querySelectorAll('a')].find(a=>a.textContent==='Открыть страницу подтверждения')?.href")
    T = S.Client("MF-trial", "bob", "bob-pass", 9683)
    await T.start()
    await T.send("Page.navigate", url=url)
    await T.wait_for("!!document.querySelector('#ok')", 10)
    await T.js("document.querySelector('#ok').click()")
    S.check("пробное подтверждение: страница сообщает об успехе", await T.wait_for("document.body.innerText.includes('Проверка пройдена')", 10))
    await T.close()
    S.check("админка увидела подтверждение", await A.wait_for("document.body.innerText.includes('Подтверждение получено и проверено')", 10))
    await A.js("[...document.querySelectorAll('h2')].find(h=>h.textContent.includes('через MULTIFACTOR')).scrollIntoView()")
    await fits(A, "admin")


async def browser(c, root, room):
    await c.js("fetch('/api/v1/auth/me').then(r=>r.json()).then(m=>fetch('/api/v1/auth/logout',{method:'POST',headers:{'X-CSRF-Token':m.csrf_token}}))")
    await c.goto(f"/rooms/{room}", 1.5)
    S.check("по ссылке на комнату предложено открыть приложение", await c.wait_for("document.querySelector('.open-in-app a')?.href.startsWith('peregovorka://open?url=')", 10))
    await c.shot("open-in-app-login")
    await password(c, "alice")
    S.check("браузер ушёл на страницу подтверждения", await c.wait_for(f"location.origin==='{MOCK}' && !!document.querySelector('#ok')", 15))
    await c.js("history.back()")
    S.check("«Назад»: страница входа ждёт подтверждения", await c.wait_for(WAITING, 15))
    await fits(c, "wait")
    await click(c, "Отмена")
    S.check("«Отмена» возвращает форму входа", await c.wait_for("!!document.querySelector('input[type=password]')", 5))
    await password(c, "alice")
    await c.wait_for("!!document.querySelector('#ok')", 15)
    await c.js("document.querySelector('#ok').click()")
    S.check("после подтверждения вход выполнен", await c.wait_for(IN + "|| !!document.querySelector('.pj-actions')", 15))
    S.check("ссылка на комнату не потерялась, код из адреса убран", await c.js(f"location.pathname==='/rooms/{room}' && location.hash===''"), await c.js("location.href"))
    await c.goto("/profile", 2)
    S.check("личный кабинет говорит о MULTIFACTOR", await c.js("document.body.innerText.includes('подтверждаете вход через MULTIFACTOR')"))


async def in_call(c, room):
    S.check("вошли в комнату", await c.join())
    await c.js("fetch('/api/v1/auth/me').then(r=>r.json()).then(m=>fetch('/api/v1/auth/logout',{method:'POST',headers:{'X-CSRF-Token':m.csrf_token}}))")
    S.check("сеанс истёк во время звонка: предложено войти", await c.wait_for("!!" + BTN.format("Войти снова"), 60))
    await click(c, "Войти снова")
    await password(c, "alice")
    S.check("звонок: страница осталась, подтверждение — ссылкой в новую вкладку", await c.wait_for(WAITING, 10) and await c.js("[...document.querySelectorAll('a')].find(a=>a.textContent==='Подтвердить вход')?.target==='_blank' && document.querySelectorAll('.tile').length>0"))


async def outlook(c, other, root):
    """Боковая панель Outlook: пароль → ссылка подтверждения → другой браузер («Это вы входите?») → панель входит сама и создаёт конференцию."""
    from scenario_outlook_panel import FAKE, STATE
    root.call("PUT", "/admin/settings/outlook", {"enabled": True})
    await c.send("Network.setBlockedURLs", urls=["*appsforoffice.microsoft.com*", "*onecdn.static.microsoft*", "*/outlook/assets/*", "*cdn.office.net*"])
    await c.send("Page.addScriptToEvaluateOnNewDocument", source=FAKE)
    await c.send("Emulation.setDeviceMetricsOverride", width=320, height=640, deviceScaleFactor=1, mobile=False)
    await c.goto("/outlook/taskpane.html", 0.5)
    await c.js("localStorage.clear(); sessionStorage.clear()")
    await c.goto("/outlook/taskpane.html", 1.5)
    await c.wait_for("!document.getElementById('login').hidden", 15)
    await c.js("document.getElementById('lg-user').value='alice'; document.getElementById('lg-pass').value='alice-pass'; document.getElementById('lg-go').click()")
    S.check("панель Outlook: после пароля — кнопка «Подтвердить вход», окно не открывалось", await c.wait_for("!document.getElementById('mfa').hidden", 15) and await c.js("window.__m.get('dialogs', []).length === 0 && document.getElementById('login').hidden"))
    url = await c.js("document.getElementById('mfa-go').href")
    S.check("панель Outlook: ссылка ведёт на страницу MULTIFACTOR и открывается снаружи", url.startswith(MOCK) and await c.js("document.getElementById('mfa-go').target") == "_blank", url)
    S.check("панель Outlook 320 px: без горизонтальной прокрутки", await c.js("document.documentElement.scrollWidth<=innerWidth"))
    await c.shot("outlook-mfa-320")
    await other.send("Page.navigate", url=url)
    await other.wait_for("!!document.querySelector('#ok')", 10)
    await other.js("document.querySelector('#ok').click()")
    S.check("панель Outlook: в обычном браузере спрашивают, кто входит", await other.wait_for("document.body.innerText.includes('Это вы входите?')", 10))
    await click(other, "Да, это я")
    S.check("панель Outlook: вошла сама и создала конференцию", await c.wait_for("document.body.dataset.state === 'done'", 25), str(await c.js(STATE)))
    await c.shot("outlook-done-320")


async def desktop(c):
    import desktop_lib
    from desktop_app import STUB, probe_in_shell
    desktop_lib.results = S.results
    app = desktop_lib.App(scale=1.0, port=9360, inspect=9361)
    try:
        await app.start()
        await app.m(STUB)
        shell = await app.page("app://shell/index.html")
        await shell.wait("[...document.querySelectorAll('button')].some((b) => b.textContent.includes('Добавить организацию'))", 30)
        await shell.js("(() => { [...document.querySelectorAll('button')].find(b => b.textContent.includes('Добавить организацию')).click(); })()")
        await shell.wait("!!document.querySelector('#srv')", 10)
        await probe_in_shell(shell, S.HOST)
        page = await app.page(S.HOST)
        page.wait_for = page.wait
        await password(page, "alice")
        S.check("приложение: окно осталось и ждёт", await page.wait(WAITING, 15))
        opened = await app.m("return globalThis.__opened")
        S.check("приложение: страница подтверждения открыта в браузере системы", len(opened) == 1 and opened[0].startswith(MOCK), str(opened))
        await c.send("Page.navigate", url=opened[0])
        await c.wait_for("!!document.querySelector('#ok')", 10)
        await c.js("document.querySelector('#ok').click()")
        S.check("в браузере спрашивают, кто входит, и называют устройство", await c.wait_for("document.body.innerText.includes('Это вы входите?') && document.body.innerText.includes('Peregovorka для')", 10), await c.js("document.querySelector('.mfa-facts')?.innerText"))
        await fits(c, "confirm")
        S.check("приложение: без согласия входа нет", await page.js(WAITING))
        await click(c, "Да, это я")
        S.check("приложение: вход выполнен после согласия", await page.wait(IN, 15))
    finally:
        await app.stop(keep_data=False)


async def main():
    root = Api("root", "root-pass")
    groups = root.call("GET", "/admin/directory/search?kind=user&q=alice")
    members = [{"subject_type": "user", "subject_ref": groups[0]["ref"], "display_name": groups[0]["name"]}]
    conf = {"enabled": False, "api_url": MOCK, "api_key": "rs_stand", "api_secret": "stand-secret", "members": members}
    room = S.ROOM.rsplit("/", 1)[1]
    root.call("PUT", "/admin/settings/multifactor", conf)
    A, C = S.Client("MF-root", "root", "root-pass", 9681), S.Client("MF-alice", "alice", "alice-pass", 9682)
    try:
        await A.start(); await C.start()
        await admin(A)
        root.call("PUT", "/admin/settings/multifactor", {"enabled": True})
        await browser(C, root, room)
        if os.environ.get("WITH_DESKTOP"):
            await desktop(A)
        await in_call(C, room)
        await outlook(C, A, root)
    finally:
        root.call("PUT", "/admin/settings/multifactor", {"enabled": False})
        for c in (A, C):
            try: await c.close()
            except Exception: pass
    bad = [r[0] for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {bad}")
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
