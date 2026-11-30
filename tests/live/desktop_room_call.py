"""Вызов из браузера в скрытое окно Electron через рабочие backend и LiveKit стенда."""
import asyncio
import json
from urllib.parse import urlparse

from desktop_app import login
from desktop_lib import App
from smoke_room import Client, HOST


async def main():
    assert urlparse(HOST).hostname in {"localhost", "127.0.0.1", "::1"}, "Нужен локальный тестовый сервер"
    desktop = App(args=("--hidden",), port=9342, inspect=9343)
    caller = Client("room-call", "root", "root-pass", 9461)
    try:
        await desktop.start()
        shell = await desktop.page("app://shell/index.html")
        assert await shell.wait("!!window.pg")
        result = await shell.js(f"window.pg.call('shell:add', {{url: {json.dumps(HOST)}, name: 'Тестовая организация'}})")
        assert result.get("ok"), result
        recipient = await desktop.page(HOST)
        assert await login(recipient, "dave", "dave-pass"), "Не удалось войти в настольный клиент"
        await desktop.m("pg.main.win.hide()")
        assert await desktop.m("return !pg.main.win.isVisible()")

        await caller.start()
        await caller.goto("/rooms/pm")
        assert await caller.join(navigate=False), "Звонящий не вошёл во встречу"
        assert await caller.wait_for("!!document.querySelector('.invite-employee')")
        await caller.js("document.querySelector('.invite-employee').click()")
        assert await caller.wait_for("!!document.querySelector('.call-picker input')")
        await caller.js("document.querySelector('.call-picker input').focus()")
        await caller.send("Input.insertText", text="Дмитрий Соколов")
        select = "[...document.querySelectorAll('.call-people button')].find(b => b.getAttribute('aria-label')?.includes('Дмитрий Соколов'))"
        assert await caller.wait_for(f"!!({select})"), "Сотрудник не найден"
        await caller.js(f"({select}).click()")
        popup = await desktop.page("app://shell/incoming.html")
        assert await popup.wait("document.querySelector('.incoming-details')?.innerText.includes('Проектный офис')")
        assert await desktop.m("return !pg.main.win.isVisible()"), "Вызов открыл основное окно до ответа"
        await desktop.shot_page(popup, "room-call-popup")
        await popup.js("setTimeout(() => document.querySelector('.incoming-accept').click(), 150)")
        assert await recipient.wait("location.pathname === '/rooms/pm' && document.querySelectorAll('.tile').length >= 2"), "Ответ не привёл в исходную встречу"
        assert await caller.wait_for("document.querySelector('.call-progress')?.innerText.includes('Вызов принят')"), "Звонящий не увидел ответ"
        assert await desktop.m("return pg.main.win.isVisible()"), "Основное окно не показано после ответа"
        print("Два участника в исходной встрече после принятия вызова из скрытого окна", flush=True)
    finally:
        if hasattr(caller, "ws"):
            await caller.close()
        if hasattr(desktop, "proc"):
            await desktop.stop(keep_data=False)


if __name__ == "__main__":
    asyncio.run(main())
