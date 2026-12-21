"""Сценарий (см. README.md): нет микрофона или доступ к нему запрещён — одна попытка даёт одно событие ошибки (ПГ-008, ПГ-011).

Браузер с поддельными устройствами, но getUserMedia для звука подменён: сначала NotFoundError (устройства нет), затем NotAllowedError (запрет).
Считаются отправленные странице события /api/v1/client/events. Ожидается: вход в комнату без микрофона; на каждую попытку включить микрофон — ровно одно
событие mic_* с данными устройства; повтор пользователя — отдельная попытка; пользователь остаётся в комнате, микрофон можно включить позже.
Не проверяет настоящее отсутствие устройства в Windows: отказ getUserMedia здесь подставной.
"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

S.ROOM = "/rooms/sales"
HOOK = r"""
window.__micError = 'NotFoundError'; window.__events = [];
const _gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async (c) => {
  if (c && c.audio && window.__micError) throw new DOMException('Requested device not found', window.__micError);
  return _gum(c);
};
const _fetch = window.fetch.bind(window);
window.fetch = (u, o) => {
  try { if (String(u).includes('/client/events') && o && o.body) window.__events.push(JSON.parse(o.body)); } catch (e) {}
  return _fetch(u, o);
};
"""
MIC_EVENTS = "window.__events.filter(e => /^mic_/.test(e.event))"
MIC_BTN = "document.querySelector('button[aria-label^=\"Микрофон\"]')"


async def main():
    A = S.Client("alice", "alice", "alice-pass", 9531)
    try:
        await A.start()
        await A.send("Page.addScriptToEvaluateOnNewDocument", source=HOOK)
        S.check("вошла в комнату без микрофона", await A.join())
        S.check("в комнате", await A.wait_for("document.querySelectorAll('.tile').length>=1", 30))
        await asyncio.sleep(4)
        ev = await A.js(MIC_EVENTS)
        names = lambda ev: str([(e["event"], e.get("reason")) for e in ev])      # noqa: E731
        S.check("попытка при входе (первый в комнате): одно событие mic_*", len(ev) == 1, names(ev))
        S.check("событие с данными устройства и причиной NotFoundError", bool(ev) and ev[0].get("reason") == "NotFoundError" and ev[0].get("data") is not None, str(ev[:1])[:300])
        S.check("вход без микрофона отмечен один раз", len(await A.js("window.__events.filter(e => e.event === 'join_without_mic')")) == 1)
        S.check("кнопка микрофона на месте — можно включить позже", await A.js(f"!!{MIC_BTN}"))

        n = len(ev)
        await A.js(f"{MIC_BTN}.click()"); await asyncio.sleep(4)
        ev = await A.js(MIC_EVENTS)
        S.check("повтор пользователя — отдельная попытка: ровно одно новое событие", len(ev) == n + 1, names(ev))

        await A.js("window.__micError = 'NotAllowedError'")
        await A.js(f"{MIC_BTN}.click()"); await asyncio.sleep(4)
        ev = await A.js(MIC_EVENTS)
        S.check("запрет доступа: ровно одно новое событие, причина NotAllowedError", len(ev) == n + 2 and ev[-1].get("reason") == "NotAllowedError", names(ev))
        S.check("пользователь по-прежнему в комнате", await A.js("document.querySelectorAll('.tile').length>=1"))

        await A.js("window.__micError = ''")
        await A.js(f"{MIC_BTN}.click()")
        on = await A.wait_for(f"{MIC_BTN}?.getAttribute('aria-pressed') === 'true'", 15)
        S.check("устройство появилось — микрофон включается кнопкой", on)
        S.check("после успешного включения новых событий ошибки нет", len(await A.js(MIC_EVENTS)) == n + 2)
        await A.shot("mic-events")
        errs = [e for e in (await A.state())["errs"] if "Uncaught" in e or "hooks" in e or e.startswith("rej:")]
        S.check("ошибок страницы нет", not errs, str(errs[:3]))
    finally:
        # встреча завершается: следующий прогон снова входит первым (поздний вход в идущую встречу начинается с выключенным микрофоном)
        await A.js("(async () => { const me = await (await fetch('/api/v1/auth/me')).json(); const id = (window.__events.find(e => e.meeting_id) || {}).meeting_id;"
                   " if (id) await fetch('/api/v1/meetings/' + id + '/end', {method: 'POST', headers: {'X-CSRF-Token': me.csrf_token}}); })()")
        await A.close()
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")


asyncio.run(main())
