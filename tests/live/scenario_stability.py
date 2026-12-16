"""Сценарий (см. README.md): устойчивость встречи по жалобам из эксплуатации.
1) Выбранный на проверке оборудования микрофон запоминается и подставляется при следующем входе.
2) Вопрос браузера о закрытии вкладки (beforeunload) не обрывает соединение — нажавший «Остаться» остаётся во встрече.
3) Страница ушла (pagehide) — участник выходит; вернулась (pageshow, кэш «назад») — входит снова сам.
4) Ссылка, открытая во встроенном браузере Telegram, — предупреждение на экране перед входом.
Настоящая гарнитура, Windows и телефоны не проверяются: устройства поддельные (Chromium --use-fake-device-for-media-stream)."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

MIC = "document.querySelector('.pc-card select[aria-label=\"Микрофон\"]')"
PICK = f"""((v) => {{ const s = {MIC}; const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
  set.call(s, v); s.dispatchEvent(new Event('change', {{bubbles: true}})); return s.value; }})"""
LOST = "document.body.innerText.includes('Соединение с комнатой потеряно')"
TG = "Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36 Telegram-Android/11.5.3"


async def tiles(c):
    return (await c.state())["tiles"]


async def main():
    A = S.Client("A", "alice", "alice-pass", 9801)
    B = S.Client("B", "bob", "bob-pass", 9802)
    try:
        await A.start()
        await A.goto(S.ROOM, 2.5)
        await A.wait_for(f"!!{MIC}", 20)
        await A.js("[...document.querySelectorAll('.precheck button')].filter(b=>/Разрешить доступ|Проверить микрофон/.test(b.textContent)).forEach(b=>b.click())")
        S.check("после разрешения видны настоящие микрофоны", await A.wait_for(f"[...{MIC}.options].filter(o => o.value && o.value !== 'default').length >= 2", 20))
        opts = await A.js(f"[...{MIC}.options].map(o => [o.value, o.text])")
        chosen = opts[-1][0]
        S.check("выбран не системный микрофон", await A.js(f"{PICK}({chosen!r})") == chosen, opts[-1][1])
        await asyncio.sleep(0.5)
        S.check("выбор запомнен в браузере", await A.js("JSON.parse(localStorage.getItem('pg.devices') || '{}').audioinput?.id") == chosen)
        S.check("вход в комнату", await A.join(navigate=False) and await A.wait_for("document.querySelectorAll('.tile').length >= 1", 30))
        await B.start()
        S.check("второй участник вошёл и видит первого", await B.join() and await B.wait_for("document.querySelectorAll('.tile').length >= 2", 30))

        await A.js("window.dispatchEvent(new Event('beforeunload'))")             # вопрос «Покинуть сайт?» — пользователь нажал «Остаться»
        await asyncio.sleep(4)
        S.check("beforeunload: соединение не оборвалось (первый участник на месте у второго)", await tiles(B) >= 2 and not await A.js(LOST), str(await B.state()))

        await A.js("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
        S.check("pagehide: участник вышел (второй его больше не видит)", await B.wait_for("document.querySelectorAll('.tile').length === 1", 20))
        await A.js("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        S.check("pageshow: вернулся на страницу — снова во встрече без нажатий", await B.wait_for("document.querySelectorAll('.tile').length >= 2", 30))
        S.check("у вернувшегося нет «Соединение потеряно»", await A.wait_for(f"!{LOST}", 10))

        await A.goto(S.ROOM, 2.5)
        await A.wait_for(f"!!{MIC}", 20)
        S.check("следующий вход: подставлен запомненный микрофон", await A.wait_for(f"{MIC}.value === {chosen!r}", 15), str(await A.js(f"{MIC}.value")))
        await A.shot("stability-prejoin")

        await A.send("Network.setUserAgentOverride", userAgent=TG)
        await A.goto(S.ROOM, 2.5)
        S.check("встроенный браузер Telegram: предупреждение открыть в браузере",
                await A.wait_for("[...document.querySelectorAll('.alert.warn')].some(a => a.textContent.includes('встроенном браузере Telegram'))", 15))
        await A.shot("stability-telegram")
        await A.send("Network.setUserAgentOverride", userAgent="")
        errs = [e for c in (A, B) for e in (await c.state())["errs"] if "favicon" not in e]
        S.check("ошибок страницы нет", not errs, str(errs)[:300])
    finally:
        for c in (A, B):
            try: await c.close()
            except Exception: pass
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
