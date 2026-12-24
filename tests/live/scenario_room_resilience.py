"""Сценарий (см. README.md): встреча не теряется из-за сбоев вокруг неё (настоящий LiveKit, комната `sales`).
Сеанс входа истёк во время звонка — звонок продолжается, вход выполняется поверх него, события оживают; черновик чата переживает сворачивание панели,
свёрнутая панель считает непрочитанное; ошибка сервера при «Завершить для всех» не выдаётся за успех; пропавшая сеть не держит «Выйти»;
недоступный при открытии сервер не показывает форму входа; несохранённые настройки комнаты не теряются от Esc."""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

RUN = S.RUN_ID
# Подмена ответов по требованию страницы: __fail — [часть адреса, код ответа или "hang"]; живёт в sessionStorage, чтобы действовать и сразу после перезагрузки
S.INIT += r"""
const _fetch = window.fetch.bind(window);
window.__asked = 0; window.confirm = () => { window.__asked++; return false; };
window.fetch = (u, o) => {
  let f = null; try { f = JSON.parse(sessionStorage.getItem('__fail') || 'null'); } catch (e) {}
  if (f && String(u && u.url || u).includes(f[0])) return f[1] === 'hang' ? new Promise(() => {}) : Promise.resolve(new Response('<html>502</html>', {status: f[1]}));
  return _fetch(u, o);
};
"""
CHAT = "document.querySelector('.chat textarea')"


async def fail(c, part=None, code=502):
    await c.js("sessionStorage.removeItem('__fail')" if part is None else f"sessionStorage.setItem('__fail', JSON.stringify(['{part}', {code!r}]))")


async def key(c, k, vk=0):
    enter = {"text": "\r"} if k == "Enter" else {}          # без текста форма по Enter не отправляется
    await c.send("Input.dispatchKeyEvent", type="keyDown" if enter else "rawKeyDown", key=k, code=k, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk, **enter)
    await c.send("Input.dispatchKeyEvent", type="keyUp", key=k, code=k, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)


async def write(c, text, enter=True):
    await c.js(f"{CHAT}.focus()")
    await c.send("Input.insertText", text=text)
    if enter: await key(c, "Enter", vk=13)


async def main():
    A, B = S.Client("res-a", "root", "root-pass", 9861), S.Client("res-b", "bob", "bob-pass", 9862)
    try:
        await A.start(); await B.start()

        # ---------- сервер не отвечает при открытии страницы
        await fail(A, "/auth/me"); await A.goto("/", 2.0)
        S.check("сервер не отвечает при открытии: сказано про связь, форму входа не показываем",
                await A.js("document.body.innerText.includes('Нет связи с сервером') && !document.querySelector('input[type=password]')"))
        await fail(A)
        S.check("сервер ответил — страница открылась сама", await A.wait_for("!!document.querySelector('.rail')", 12))

        S.check("оба во встрече", await A.join() and await B.join())
        await asyncio.sleep(2)

        # ---------- панель чата
        await A.click_btn("Чат"); await B.click_btn("Чат")
        await A.wait_for(f"!!{CHAT}", 8)
        await write(A, f"черновик {RUN}", enter=False)
        await A.click_btn("Свернуть панель"); await asyncio.sleep(0.4)
        S.check("свёрнутая панель занимает только кнопку", await A.js("(() => { const p = document.querySelector('.transcript'); return p.classList.contains('collapsed') && [...p.children].filter(x => x.offsetParent !== null || getComputedStyle(x).display !== 'none').length === 1; })()"))
        await B.wait_for(f"!!{CHAT}", 8)
        await write(B, f"привет {RUN}")
        S.check("новое сообщение видно на свёрнутой панели", await A.wait_for("document.querySelector('.rail-btn .unread-dot')?.textContent === '1'", 8))
        await A.js("document.querySelector('.rail-btn').click()"); await asyncio.sleep(0.5)
        S.check("черновик пережил сворачивание, непрочитанное сброшено", await A.js(f"{CHAT}.value === 'черновик {RUN}' && !document.querySelector('.transcript .unread-dot')"), await A.js(f"{CHAT}.value"))
        await A.click_btn("Свернуть панель"); await asyncio.sleep(0.3)
        await A.js("window.dispatchEvent(new CustomEvent('pg:mention', {detail: 'Борис'}))"); await asyncio.sleep(0.6)
        S.check("«Упомянуть в чате» разворачивает панель и вписывает имя", await A.js(f"!document.querySelector('.transcript.collapsed') && {CHAT}.value.includes('@Борис') && document.activeElement === {CHAT}"),
                await A.js(f"[document.querySelector('.transcript').className, {CHAT}.value, document.activeElement.outerHTML.slice(0, 120)].join(' | ')"))
        await fail(A, "/chat"); await key(A, "Enter", vk=13); await asyncio.sleep(0.6)
        S.check("сообщение не ушло — текст вернулся в поле", await A.js(f"{CHAT}.value.includes('черновик {RUN}')"))
        await fail(A); await key(A, "Enter", vk=13)
        S.check("повторная отправка доходит до собеседника", await B.wait_for(f"document.querySelector('.chat').innerText.includes('черновик {RUN}')", 8))

        # ---------- настройки комнаты
        async def open_settings():
            await A.js("document.querySelector('[aria-label=\"Настройки\"][aria-haspopup=menu]').click()"); await asyncio.sleep(0.4)
            await A.js("[...document.querySelectorAll('.ctx-item')].find(b => b.textContent.includes('Настройки комнаты')).click()")
            return await A.wait_for("!!document.querySelector('.modal .room-form')", 8)
        S.check("настройки комнаты открываются из встречи", await open_settings())
        await asyncio.sleep(0.8); await key(A, "Escape", vk=27); await asyncio.sleep(0.4)
        S.check("без правок Esc закрывает настройки без вопросов", await A.js("!document.querySelector('.modal') && window.__asked === 0"))
        await open_settings(); await asyncio.sleep(0.8)
        await A.js("document.querySelector('.modal .room-form input').focus()"); await A.send("Input.insertText", text="!"); await asyncio.sleep(0.2)
        await key(A, "Escape", vk=27); await asyncio.sleep(0.4)
        S.check("с правками Esc сначала спрашивает; отказ оставляет окно и текст", await A.js("window.__asked === 1 && document.querySelector('.modal .room-form input').value.includes('!')"))
        await A.js("window.confirm = () => true"); await key(A, "Escape", vk=27); await asyncio.sleep(0.4)
        S.check("согласие закрывает окно", await A.js("!document.querySelector('.modal')"))

        # ---------- сеанс истёк во время звонка: узнаём из канала событий (сервер перепроверяет сеанс раз в минуту), без единого запроса
        s0 = await A.js(S.STATS)
        await A.js("(async () => { const me = await (await fetch('/api/v1/auth/me')).json(); await fetch('/api/v1/auth/logout', {method: 'POST', headers: {'X-CSRF-Token': me.csrf_token}}); })()")
        t0 = time.time()
        S.check("истёкший сеанс: появилась полоса «Войти снова», комната на месте", await A.wait_for("!!document.querySelector('.relogin-bar')", 75) and await A.js("document.querySelectorAll('.tile').length >= 2"), f"{time.time() - t0:.0f} с")
        await A.shot("relogin-bar")
        S.check("полоса — по центру и не шире окна", await A.js("(() => { const r = document.querySelector('.relogin-bar').getBoundingClientRect(); return Math.abs(r.left + r.right - innerWidth) < 4 && r.left >= 0; })()"))
        await asyncio.sleep(0); await asyncio.sleep(2)
        s1 = await A.js(S.STATS)
        S.check("звонок не прерывался: звук идёт в обе стороны", s1["aout"] > s0["aout"] + 50 and s1["ain"] > s0["ain"] + 50, f"{s0} → {s1}")
        await A.js("document.querySelector('.relogin-bar .btn').click()"); await asyncio.sleep(0.5)
        S.check("форма входа поверх встречи, курсор в логине", await A.js("!!document.querySelector('.modal input[autocomplete=username]') && document.activeElement.autocomplete === 'username'"))
        await A.shot("relogin-form")
        await A.send("Input.insertText", text="root"); await A.js("document.querySelector('.modal input[type=password]').focus()"); await A.send("Input.insertText", text="root-pass"); await key(A, "Enter", vk=13)
        S.check("после входа полоса исчезла, встреча та же", await A.wait_for("!document.querySelector('.relogin-bar') && !document.querySelector('.modal')", 10) and await A.js("document.querySelectorAll('.tile').length >= 2"), await A.js("[document.querySelectorAll('.tile').length, document.querySelector('.modal')?.innerText.slice(0, 200), location.pathname].join(' | ')"))
        await A.shot("after-relogin")
        await write(B, f"после входа {RUN}")
        S.check("канал событий ожил: новое сообщение пришло", await A.wait_for(f"document.querySelector('.chat').innerText.includes('после входа {RUN}')", 10))
        await write(A, f"и я здесь {RUN}")
        S.check("и отправка работает", await B.wait_for(f"document.querySelector('.chat').innerText.includes('и я здесь {RUN}')", 10))

        # ---------- «Выйти» при пропавшей сети
        await fail(B, "/leave", "hang"); t0 = time.time()
        await B.click_btn("Выйти")
        S.check("«Выйти» без сети уводит из комнаты, а не зависает", await B.wait_for("location.pathname === '/'", 8), f"{time.time() - t0:.1f} с")
        await fail(B)

        # ---------- «Завершить для всех»: ошибка сервера
        async def ask_end():
            await A.click_btn("Завершить для всех"); await asyncio.sleep(0.5)
            return await A.js("!!document.querySelector('.modal .btn.danger')")
        await fail(A, "/end")
        S.check("окно подтверждения завершения открыто", await ask_end())
        await A.js("document.querySelector('.modal .btn.danger').click()"); await asyncio.sleep(1.2)
        S.check("сервер ответил ошибкой: причина показана, руководитель остался во встрече", await A.js("!!document.querySelector('.modal .alert.error') && location.pathname.startsWith('/rooms/') && document.querySelectorAll('.tile').length >= 1"))
        await A.shot("end-error"); await fail(A)
        await A.js("document.querySelector('.modal .btn.danger').click()")
        S.check("повторное подтверждение завершает встречу", await A.wait_for("location.pathname.startsWith('/history/')", 12))
        for c in (A, B):
            errs = await c.js("window.__errs.filter(e => !/ResizeObserver|livekit|AbortError|502|401/i.test(e)).slice(0, 5)")
            S.check(f"{c.label}: ошибок страницы нет", not errs, str(errs))
    finally:
        for c in (A, B):
            await c.close()
    failed = [n for n, ok, _ in S.results if not ok]
    print(f"ИТОГО: {len(S.results) - len(failed)} из {len(S.results)}; не прошли: {failed}")
    sys.exit(1 if failed else 0)

asyncio.run(main())
