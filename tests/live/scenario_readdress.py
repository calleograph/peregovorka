"""Сценарий (см. README.md): смена домена без перенастройки. Основной адрес стенда — https://meet.localhost:9443, а браузеры открывают
сервер по НОВОМУ имени https://p.localhost:9443 (оба имени Chromium сам ведёт на 127.0.0.1). TLS и маршрутизацию, как nginx установки,
делает маршрутизатор этого сценария: /livekit/ → LiveKit, остальное → vite. Проверяется: вход по новому имени, звонок двух участников, в
котором LiveKit подключается по новому имени (журнал маршрутизатора), звук идёт, новый адрес виден в «Сетевая доступность → Адреса сервера».
Стенд: devserver_live.py с LIVE_APP_PUBLIC_URL=https://meet.localhost:9443 и LIVE_LK_PUBLIC_URL=wss://meet.localhost:9443/livekit, vite на
5173, LiveKit на LIVE_LK_PORT; браузер с --ignore-certificate-errors (сертификат самоподписанный). Настоящий DNS и переезд сети не проверяются."""
import asyncio, os, ssl, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("PEREGOVORKA_URL", "https://p.localhost:9443")
import smoke_room as S

PORT = 9443
VITE = int(os.environ.get("VITE_PORT", "5173"))
LK = int(os.environ.get("LIVE_LK_PORT", "7890"))
LK_LOG: list[str] = []


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        w.close()


async def route(r, w):
    try:
        head = await r.readuntil(b"\r\n\r\n")
    except Exception:
        w.close(); return
    line, rest = head.split(b"\r\n", 1)
    method, path, ver = line.split(b" ", 2)
    up = VITE
    if path.startswith(b"/livekit/"):
        path, up = path[len(b"/livekit"):], LK
        host = next((h.split(b":", 1)[1].strip() for h in rest.split(b"\r\n") if h.lower().startswith(b"host:")), b"")
        LK_LOG.append(f"{host.decode()} {path.decode()[:20]}")
    ur, uw = await asyncio.open_connection("127.0.0.1", up)
    uw.write(method + b" " + path + b" " + ver + b"\r\n" + rest)
    await asyncio.gather(pipe(r, uw), pipe(ur, w))


async def main():
    d = tempfile.mkdtemp(prefix="readdress-")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=meet.localhost",
                    "-addext", "subjectAltName=DNS:meet.localhost,DNS:p.localhost", "-keyout", f"{d}/k.pem", "-out", f"{d}/c.pem"], check=True, capture_output=True)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(f"{d}/c.pem", f"{d}/k.pem")
    srv = await asyncio.start_server(route, "127.0.0.1", PORT, ssl=ctx)
    A, B, R = S.Client("alice", "alice", "alice-pass", 9831), S.Client("bob", "bob", "bob-pass", 9832), S.Client("root", "root", "root-pass", 9833)
    try:
        for c in (A, B, R):
            await c.start()                 # вход по новому имени: start() требует ответ 200
        S.check("вход по новому имени p.localhost (его нет в настройках) — 200 у троих", True)
        st = await R.js("(async () => (await (await fetch('/api/v1/admin/network')).json()).addresses)()")
        S.check("сервер запомнил новый адрес, основной — прежний", isinstance(st, dict) and st.get("configured") == "https://meet.localhost:9443"
                and [x["origin"] for x in st.get("seen", [])] == ["https://p.localhost:9443"], str(st)[:300])
        S.check("Алиса вошла в звонок", await A.join())
        S.check("Боб вошёл в звонок", await B.join())
        S.check("LiveKit подключён по новому имени (адрес звонков следует за именем страницы)",
                await A.wait_for("document.querySelectorAll('.tile').length >= 2", 30) and any(x.startswith("p.localhost:9443 /rtc") for x in LK_LOG)
                and not any(x.startswith("meet.localhost") for x in LK_LOG), str(LK_LOG[:4]))
        await asyncio.sleep(4)
        sa, sb = await A.js(S.STATS), await B.js(S.STATS)
        S.check("звук идёт в обе стороны", sa["ain"] > 50 and sb["ain"] > 50 and sa["aout"] > 50, f"{sa} {sb}")
        await A.shot("readdress-call")
        await R.goto("/admin?tab=network", 2.5)
        ok = await R.wait_for("document.body.innerText.includes('Адреса сервера')", 20)
        t = await R.js("document.body.innerText")
        S.check("«Сетевая доступность»: блок «Адреса сервера» с основным и новым адресом", ok and "https://meet.localhost:9443" in t and "https://p.localhost:9443" in t
                and "По адресу https://p.localhost:9443 входят" in t)
        await R.js("[...document.querySelectorAll('h3')].find(h => h.textContent === 'Адреса сервера')?.scrollIntoView({block: 'start'})")
        await asyncio.sleep(0.4)
        await R.shot("readdress-network")
        errs = [e for c in (A, B, R) for e in (await c.js("window.__errs || []") or []) if "Tried to add a track" not in e]
        S.check("ошибок страницы нет", not errs, str(errs)[:400])
    finally:
        for c in (A, B, R):
            try: await c.close()
            except Exception: pass
        srv.close()
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
