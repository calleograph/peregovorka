"""Сценарий (см. README.md): подсказка «вы говорите, но микрофон выключен».
Алиса «говорит» записью речи (asr-service/app/assets/selftest_ru.wav по кругу), Борис — поддельный микрофон Chromium (короткие сигналы, не речь).
Алиса включает микрофон на втором устройстве — на первом он выключается сам, и подсказки нет (её слышно через второе).
Второе устройство выключает микрофон — подсказка появляется. У Бориса с выключенным микрофоном подсказки нет; Алису он при этом не слышит.
Настоящие микрофоны, акустика помещения и эхо не проверяются."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

import shutil, tempfile
# флаги браузера делятся по пробелам, а в пути к проекту они бывают — запись копируется во временный каталог
WAV = os.path.join(tempfile.mkdtemp(prefix="pg-wav-"), "speech.wav")
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "asr-service", "app", "assets", "selftest_ru.wav"), WAV)
HINT = "document.body.innerText.includes('вы говорите, но микрофон выключен')"
MIC_ON = "!!document.querySelector('button[aria-label=\"Микрофон\"][aria-pressed=\"true\"]')"


async def press(c, on):
    return await c.js(f"(() => {{ const b = document.querySelector('button[aria-label^=\"Микрофон\"][aria-pressed=\"{str(not on).lower()}\"]'); if (!b) return false; b.click(); return true; }})()")


async def main():
    base = os.environ.get("BROWSER_FLAGS", "")
    os.environ["BROWSER_FLAGS"] = f"{base} --use-file-for-fake-audio-capture={WAV}"
    A = S.Client("A", "alice", "alice-pass", 9821)
    await A.start()
    os.environ["BROWSER_FLAGS"] = base
    B = S.Client("B", "bob", "bob-pass", 9822)
    A2 = S.Client("A2", "alice", "alice-pass", 9823)
    try:
        await B.start()
        await A2.start()
        S.check("оба вошли с включённым микрофоном", await A.join() and await B.join() and await A.wait_for(MIC_ON, 30) and await B.wait_for(MIC_ON, 30))
        await asyncio.sleep(2)
        S.check("второе устройство Алисы вошло", await A2.join() and await A2.wait_for("!!document.querySelector('button[aria-label^=\"Микрофон\"]')", 20))
        await asyncio.sleep(2)
        S.check("второе устройство включило микрофон — на первом он выключился сам",
                (await A2.js(MIC_ON) or await press(A2, True)) and await A2.wait_for(MIC_ON, 10) and await A.wait_for(f"!{MIC_ON}", 15),
                await A2.js("JSON.stringify([...document.querySelectorAll('button[aria-label^=\"Микрофон\"]')].map(b=>[b.getAttribute('aria-label'),b.getAttribute('aria-pressed'),b.disabled]))"))
        S.check("Алиса говорит в микрофон второго устройства — подсказки нет", not await A.wait_for(HINT, 20))
        S.check("второе устройство выключило микрофон, Борис выключил свой", await press(A2, False) and await press(B, False) and await B.wait_for(f"!{MIC_ON}", 10))
        S.check("Алиса говорит в выключенный микрофон — подсказка", await A.wait_for(HINT, 20))
        await A.shot("muted-speech-hint")
        await asyncio.sleep(3)
        S.check("у Бориса (сигналы, не речь) подсказки нет", not await B.js(HINT))
        before = await B.js(S.STATS)
        await asyncio.sleep(3)
        after = await B.js(S.STATS)
        S.check("звук Алисы при выключенном микрофоне не уходит (у Бориса не растут пакеты)", after["ain"] - before["ain"] < 30, f"{before['ain']}->{after['ain']}")
        errs = [e for c in (A, B, A2) for e in (await c.state())["errs"] if "favicon" not in e]
        S.check("ошибок страницы нет", not errs, str(errs)[:300])
    finally:
        for c in (A, B, A2):
            try: await c.close()
            except Exception: pass
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
