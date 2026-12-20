"""Сценарий (см. README.md): гости и зрители трансляций — без учётной записи — работают при самых строгих правилах входа.

Администратор включает ограничение по подсетям (разрешён только адрес стенда, «гости и зрители не ограничиваются» — как задано в PUBLIC_EXEMPT, по умолчанию да)
и обязательный второй фактор для всех. Затем «извне» (адрес 198.51.100.7, заголовок X-Dev-Peer через прокси vite):
гость входит по ссылке и пишет в чат, зритель открывает страницу трансляции, а сотрудник пытается войти и получает отказ.
Каждый отклонённый запрос (403 «адрес вне разрешённых подсетей») печатается. В конце правила возвращаются как были.
Стенд: devserver_live.py + LiveKit + `npm run dev` (комната it-1 с гостевой ссылкой стенда)."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

FAR = "198.51.100.7"
EXEMPT = os.environ.get("PUBLIC_EXEMPT", "1") == "1"
S.INIT += r"""
window.__denied = [];
const _f = window.fetch;
window.fetch = async function (...a) {
  try { const h = a[1] && a[1].headers; const t = h && (h instanceof Headers ? h.get('X-Guest-Token') : (h['X-Guest-Token'] || h['x-guest-token'])); if (t) window.__gt = t; } catch (e) {}
  const r = await _f.apply(this, a);
  if (r.status === 403) { let t = ''; try { t = await r.clone().text(); } catch (e) {} if (/ограничен|access_denied/.test(t)) window.__denied.push(String(a[0] && a[0].url || a[0]).slice(0, 80)); }
  return r;
};
const _WS = window.WebSocket;
window.WebSocket = function (u, p) { const w = new _WS(u, p); w.addEventListener('close', e => { if (e.code === 4403) window.__denied.push('ws ' + String(u).slice(0, 80)); }); return w; };
window.WebSocket.prototype = _WS.prototype; Object.assign(window.WebSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3});
"""


async def api(c, method, path, body=None):
    js = (f"(async()=>{{const me=await (await fetch('/api/v1/auth/me')).json();const r=await fetch('/api/v1{path}',{{method:'{method}',headers:{{'content-type':'application/json','X-CSRF-Token':me.csrf_token||''}},"
          f"body:{json.dumps(json.dumps(body)) if body is not None else 'undefined'}}});let j=null;try{{j=await r.json()}}catch(e){{}}return {{s:r.status,j}}}})()")
    return await c.js(js)


class Far(S.Client):
    """Браузер «из интернета»: без входа, все запросы к приложению идут с внешнего адреса."""
    async def start(self, login=False):
        import subprocess, tempfile, urllib.request, time, websockets
        self.profile = tempfile.mkdtemp(prefix='edge-far-')
        self.proc = subprocess.Popen([S.EDGE, "--headless=new", "--disable-gpu", f"--remote-debugging-port={self.port}", f"--user-data-dir={self.profile}",
                                      "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required", "--window-size=1366,768",
                                      *os.environ.get("BROWSER_FLAGS", "").split(), "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try: urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json").read(); break
            except Exception: time.sleep(0.5)
        info = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/json/new?about:blank", method="PUT")))
        self.ws = await websockets.connect(info["webSocketDebuggerUrl"], max_size=80_000_000, ping_interval=None, close_timeout=2)
        for d in ("Page", "Runtime", "Network"): await self.send(d + ".enable")
        await self.send("Network.setExtraHTTPHeaders", headers={"X-Dev-Peer": FAR})
        await self.send("Page.addScriptToEvaluateOnNewDocument", source=S.INIT)

    async def denied(self):
        return await self.js("window.__denied || []")

    async def close(self):
        try: await self.ws.close()
        except Exception: pass
        self.proc.terminate()
        import shutil; shutil.rmtree(self.profile, ignore_errors=True)


async def main():
    R = S.Client("root", "root", "root-pass", 9551)
    G, V, E = Far("guest", "", "", 9552), Far("viewer", "", "", 9553), Far("staff", "", "", 9554)
    try:
        await R.start()
        rooms = (await api(R, "GET", "/rooms"))["j"]
        room = next(r for r in (rooms.get("items", rooms) if isinstance(rooms, dict) else rooms) if r.get("slug") == "it-1" or r.get("id") == "it-1" or "ИТ-1" in r.get("name", ""))
        await api(R, "PATCH", f"/rooms/{room['id']}/live", {"live_enabled": True})
        live = (await api(R, "GET", f"/rooms/{room['id']}/live"))["j"] or {}
        token = (live.get("view_path") or "").rstrip("/").rsplit("/", 1)[-1]
        S.check("у комнаты есть ссылка для зрителей", bool(token), json.dumps(live, ensure_ascii=False)[:300])
        for c in ("127.0.0.1/32", "::1/128"):
            await api(R, "POST", "/admin/security/ip-access/entries", {"cidr": c, "comment": "стенд"})
        st = await api(R, "PUT", "/admin/security/ip-access/settings", {"enabled": True, "exempt_guests": EXEMPT})
        await api(R, "POST", "/admin/security/ip-access/confirm")
        S.check("ограничение по подсетям включено", st["s"] == 200 and (await api(R, "GET", "/admin/security/ip-access"))["j"]["active"], str(st)[:200])
        S.check("второй фактор обязателен всем", (await api(R, "PUT", "/settings/auth_security".replace("/settings", "/admin/settings"), {"totp_policy": "all"}))["s"] == 200)

        # --- гость извне
        await G.start()
        await G.goto("/guest/devguesttoken1234567890", 3.0)
        txt = (await G.js("document.body.innerText.slice(0,400)")) or ""
        S.check("гость: страница приглашения открылась (не «Доступ ограничен»)", "ограничен" not in txt and "Peregovorka" in txt, txt[:120].replace("\n", " | "))
        await G.js("""(()=>{const i=document.querySelector('input');if(!i)return;const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(i,'Гость Извне');i.dispatchEvent(new Event('input',{bubbles:true}))})()""")
        await G.js("document.querySelectorAll('input[type=checkbox]').forEach(c=>{if(!c.checked)c.click()})")
        await asyncio.sleep(0.5)
        await G.js("[...document.querySelectorAll('button')].find(b=>/Присоединиться|Войти/.test(b.textContent)&&!b.disabled)?.click()")
        ok = await G.wait_for("document.querySelectorAll('.tile').length>=1", 40)
        if not ok: print("отклонено у гостя:", await G.denied()); print("экран гостя:", ((await G.js("document.body.innerText.slice(0,600)")) or "").replace("\n", " | ")); await G.shot("public-guest-stuck")
        S.check("гость: вошёл во встречу", ok)
        await asyncio.sleep(4)
        await G.js("[...document.querySelectorAll('button')].find(b=>(b.getAttribute('aria-label')||'')==='Чат')?.click()")
        await asyncio.sleep(1)
        await G.js("""(()=>{const t=document.querySelector('textarea');if(!t)return;const set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;set.call(t,'привет извне');t.dispatchEvent(new Event('input',{bubbles:true}));t.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))})()""")
        S.check("гость: сообщение в чате появилось", await G.wait_for("document.body.innerText.includes('привет извне')", 15))
        gd = await G.denied()
        S.check("гость: ни один запрос не отклонён ограничением", not gd, str(gd))
        await G.shot("public-guest")

        # --- зритель трансляции извне
        await V.start()
        await V.goto(f"/live/{token}", 4.0)
        vt = (await V.js("document.body.innerText.slice(0,400)")) or ""
        vd = await V.denied()
        S.check("зритель: страница трансляции открылась (не «Доступ ограничен»)", "ограничен" not in vt and not vd, (vt[:120].replace("\n", " | "), vd))
        await V.js("""(()=>{const f=document.querySelector('form.live-viewer');const i=f&&f.querySelector('input');if(!i)return;const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(i,'Зритель Извне');i.dispatchEvent(new Event('input',{bubbles:true}))})()""")
        await asyncio.sleep(0.3)
        await V.js("document.querySelector('form.live-viewer button.primary')?.click()")
        S.check("зритель: представился, форма имени закрылась", await V.wait_for("!document.querySelector('form.live-viewer')", 15))
        vd = await V.denied()
        S.check("зритель: ни один запрос не отклонён ограничением", not vd, str(vd))
        await V.shot("public-viewer")

        # --- сотрудник извне: ограничение работает
        await E.start()
        await E.goto("/", 2.0)
        r = await E.js("fetch('/api/v1/auth/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({login:'alice',password:'alice-pass'})}).then(r=>r.status)")
        S.check("сотрудник извне: вход отклонён ограничением (403)", r == 403, str(r))
        gt = await G.js("window.__gt || ''")
        mid = await G.js("(location.pathname.match(/[0-9a-f-]{36}/)||[''])[0] || (performance.getEntriesByType('resource').map(e=>e.name).join(' ').match(/meetings\\/([0-9a-f-]{36})/)||['',''])[1]")
        S.check("гостевой токен перехвачен для проверки обхода", bool(gt) and bool(mid), f"{bool(gt)} {mid}")
        r = await E.js(f"fetch('/api/v1/auth/login',{{method:'POST',headers:{{'content-type':'application/json','X-Guest-Token':'{gt}'}},body:JSON.stringify({{login:'alice',password:'alice-pass'}})}}).then(r=>r.status)")
        S.check("обход не работает: вход сотрудника с гостевым токеном извне — 403", r == 403, str(r))
        r = await E.js(f"fetch('/api/v1/meetings/{mid}/chat?limit=5',{{headers:{{'X-Guest-Token':'forged-token-0000'}}}}).then(r=>r.status)")
        S.check("обход не работает: запрос встречи с поддельным гостевым токеном извне — 403", r == 403, str(r))
        r = await E.js(f"fetch('/api/v1/meetings/{mid}/chat?limit=5',{{headers:{{'X-Guest-Token':'{gt}'}}}}).then(r=>r.status)")
        S.check("гостевой токен извне открывает только встречу гостя (200)", r == 200, str(r))
        print("ошибки страниц:", (await G.state())["errs"][:3], (await V.state())["errs"][:3])
    finally:
        try:
            await api(R, "PUT", "/admin/security/ip-access/settings", {"enabled": False})
            await api(R, "PUT", "/admin/settings/auth_security", {"totp_policy": "optional"})
            await api(R, "PATCH", f"/rooms/{room['id']}/live", {"live_enabled": False})
        except Exception as e:
            print("не удалось вернуть правила:", e)
        for c in (G, V, E, R):
            try: await c.close()
            except Exception: pass
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
asyncio.run(main())
