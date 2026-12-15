"""Сценарий (см. README.md): управление показываемым экраном. Алиса показывает экран (источник — холст) «из приложения для Windows»: мост приложения
подменён заглушкой, которая отвечает на запросы и записывает полученные события ввода. Боб просит управление с панели под экраном, получает отказ,
затем согласие, двигает мышью, щёлкает, крутит колесо и нажимает клавишу над картинкой. Проверяется, что кнопка появляется только после ответа
«можно управлять», события доходят до Алисы адресно и в долях кадра, управление заканчивается кнопками обеих сторон и концом показа, а у показа
из браузера (Боб без приложения) кнопки нет. Настоящий ввод здесь не проверяется (это desktop: check.mjs remote и test/inputHelper.test.ts)."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S
S.ROOM = "/rooms/support"
S.INIT += """
navigator.mediaDevices.getDisplayMedia = async function () {
  const c = document.createElement('canvas'); c.width = 1280; c.height = 720; const g = c.getContext('2d'); let n = 0;
  setInterval(() => { g.fillStyle = '#134'; g.fillRect(0, 0, 1280, 720); g.fillStyle = '#fff'; g.font = '60px sans-serif'; g.fillText('ЭКРАН ' + (n++), 100, 300); }, 100);
  return c.captureStream(10);
};
"""
APP_BRIDGE = """
window.__rc = { asks: [], inputs: [], stops: 0, answers: ['denied'], can: true, cans: 0 };
window.peregovorkaDesktop = { api: 1, version: 'test', platform: 'win32', notify() {}, setState() {}, onCommand(cb) { window.__rcCmd = cb; },
  remoteControl: {
    ask: async (name) => { window.__rc.asks.push(name); await new Promise((r) => setTimeout(r, 300)); return window.__rc.answers.shift() || 'granted'; },
    input: (e) => { window.__rc.inputs.push(e); }, stop: () => { window.__rc.stops++; },
    can: async () => { window.__rc.cans++; return window.__rc.can; } } };
"""
BAR = "document.querySelector('.screen-stage.big .screen-bar')"
btn = lambda text: f"[...document.querySelectorAll('.screen-stage.big .screen-bar button')].find(b => b.textContent.includes('{text}'))"


async def main():
    A = S.Client("alice", "alice", "alice-pass", 9497)
    B = S.Client("bob", "bob", "bob-pass", 9498)
    try:
        await A.start()
        await A.send("Page.addScriptToEvaluateOnNewDocument", source=APP_BRIDGE)
        await B.start()
        for c in (A, B):
            S.check(f"{c.label}: вошёл", await c.join())
        await asyncio.gather(*[c.wait_for("document.querySelectorAll('.tile').length>=2", 40) for c in (A, B)])
        S.check("Алиса: показ экрана начат", await A.click_btn("Показать экран"))
        S.check("Боб: видит экран и кнопку «Запросить управление» на панели", await B.wait_for(f"!!({btn('Запросить управление')})", 25))
        S.check("кнопка — после проверки «можно ли управлять» у приложения Алисы", await A.js("window.__rc.cans >= 1"))
        S.check("у самой Алисы такой кнопки нет", await A.wait_for("!!document.querySelector('.screen-stage')", 10) and not await A.js(f"!!({btn('Запросить управление')})"))

        await B.js(f"{btn('Запросить управление')}.click()")
        S.check("Боб: «Ждём ответа…» на время запроса", await B.wait_for(f"!!({btn('Ждём ответа')})", 5))
        S.check("Алиса: приложение спросило с именем Боба", await A.wait_for("window.__rc.asks.length === 1 && /\\S/.test(window.__rc.asks[0])", 10), await A.js("JSON.stringify(window.__rc.asks)"))
        S.check("Боб: отказ — понятное сообщение, кнопка снова «Запросить»", await B.wait_for("document.body.innerText.includes('не разрешил управление')", 10) and await B.wait_for(f"!!({btn('Запросить управление')})", 5))

        await B.js(f"{btn('Запросить управление')}.click()")
        S.check("Боб: согласие — режим управления", await B.wait_for(f"!!({btn('Прекратить управление')}) && !!document.querySelector('.screen-stage[data-control=active]')", 10))
        S.check("Боб: сообщение об отказе убрано (не закрывает чужой экран)", not await B.js("document.body.innerText.includes('не разрешил управление')"))
        S.check("Алиса: сбоку небольшая плашка «Экраном управляет …» и «Забрать» в правом нижнем углу сцены", await A.wait_for("(() => { const e = document.querySelector('.rc-host'); if (!e) return false; const r = e.getBoundingClientRect(); return e.innerText.includes('Экраном управляет') && r.width < 420 && e.offsetParent && e.offsetParent.getBoundingClientRect().right - r.right < 40 && e.offsetParent.getBoundingClientRect().bottom - r.bottom < 40; })()", 10))
        await asyncio.sleep(1.5)                       # кадр экрана у Боба: размер видео известен
        r = await B.js("(() => { const v = document.querySelector('.screen-stage.big video'); const r = v.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2, vw: v.videoWidth}; })()")
        S.check("Боб: кадр экрана получен", (r or {}).get("vw", 0) > 0, str(r))
        x, y = r["x"], r["y"]
        await B.send("Input.dispatchMouseEvent", type="mouseMoved", x=x - 40, y=y - 20)
        await B.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        await B.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1, buttons=1)
        await B.send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
        await B.send("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=100)
        await B.send("Input.dispatchKeyEvent", type="keyDown", key="a", code="KeyA", windowsVirtualKeyCode=65, text="a")
        await B.send("Input.dispatchKeyEvent", type="keyUp", key="a", code="KeyA", windowsVirtualKeyCode=65)
        ok = await A.wait_for("(() => { const i = window.__rc.inputs; return i.some(e => e.t === 'b' && e.d) && i.some(e => e.t === 'b' && !e.d) && i.some(e => e.t === 'k' && e.c === 'KeyA' && !e.d) && i.some(e => e.t === 'w'); })()", 10)
        ins = await A.js("JSON.stringify(window.__rc.inputs.slice(-8))")
        S.check("Алиса: дошли движение, нажатие и отпускание, колесо, клавиша", ok, ins)
        down = await A.js("window.__rc.inputs.find(e => e.t === 'b' && e.d)")
        S.check("координаты — в долях кадра: щелчок в центре ≈ 0,5 × 0,5", bool(down) and abs(down["x"] - 0.5) < 0.02 and abs(down["y"] - 0.5) < 0.02, str(down))
        S.check("колесо вниз — отрицательное в единицах Windows", await A.js("window.__rc.inputs.find(e => e.t === 'w')?.dy < 0"))
        await B.shot("remote-control-active")
        await A.shot("remote-control-host")

        await B.js(f"{btn('Прекратить управление')}.click()")
        S.check("Боб прекратил — у Алисы управление снято (мост и надпись)", await A.wait_for("window.__rc.stops >= 1 && !document.body.innerText.includes('Экраном управляет')", 10))
        n = await A.js("window.__rc.inputs.length")
        await B.send("Input.dispatchMouseEvent", type="mouseMoved", x=x + 30, y=y + 30)
        await asyncio.sleep(1)
        S.check("после прекращения ввод от Боба не уходит", await A.js("window.__rc.inputs.length") == n)

        await B.js(f"{btn('Запросить управление')}.click()")
        await A.wait_for("document.body.innerText.includes('Экраном управляет')", 10)
        await A.js("[...document.querySelectorAll('.rc-host button')].find(b => b.textContent.includes('Забрать'))?.click()")
        S.check("Алиса забрала управление — Боб видит сообщение и кнопку «Запросить»",
                await B.wait_for("document.body.innerText.includes('забрал управление')", 10) and await B.wait_for(f"!!({btn('Запросить управление')})", 5))

        await B.js(f"{btn('Запросить управление')}.click()")
        await A.wait_for("document.body.innerText.includes('Экраном управляет')", 10)
        stops = await A.js("window.__rc.stops")
        S.check("Алиса: показ остановлен", await A.click_btn("Остановить показ"))
        S.check("конец показа снимает управление у обеих сторон", await A.wait_for(f"window.__rc.stops > {stops} && !document.body.innerText.includes('Экраном управляет')", 10)
                and await B.wait_for("!document.querySelector('.screen-stage[data-control=active]')", 10))

        S.check("Боб показывает экран из браузера (без приложения)", await B.click_btn("Показать экран"))
        await A.wait_for("document.querySelectorAll('.screen-stage').length >= 1", 20)
        await asyncio.sleep(3)
        S.check("у Алисы нет кнопки «Запросить управление» для показа из браузера", not await A.js(f"!!({btn('Запросить управление')})"))
        for c in (A, B):
            errs = (await c.state())["errs"]
            S.check(f"{c.label}: ошибок страницы нет", not errs, str(errs[:3]))
    finally:
        for c in (A, B): await c.close()
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
asyncio.run(main())
