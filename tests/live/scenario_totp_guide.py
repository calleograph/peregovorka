"""Сценарий (см. README.md): обязательный второй фактор. Администратор включает политику «Обязательна всем»; сотрудник при входе видит экран настройки
с инструкцией (пример — Яндекс ID), ссылками на вики и проект и формой настройки; остальные разделы закрыты. Узкий экран — инструкция над формой.
Внизу главной — ссылка «Помощь и инструкции» на вики. Настоящее приложение Яндекс ID не проверяется."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

SECURITY = """(async (body) => { const me = await (await fetch('/api/v1/auth/me')).json();
  return (await fetch('/api/v1/admin/settings/auth_security', {method: 'PUT', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token}, body: JSON.stringify(body)})).status; })"""
GATE = "!!document.querySelector('.totp-gate')"


async def main():
    R = S.Client("root", "root", "root-pass", 9791)
    A = S.Client("A", "alice", "alice-pass", 9792)
    try:
        await R.start()
        await R.goto("/", 1.0)
        S.check("подсказка «Помощь и инструкции» внизу главной ведёт в вики",
                await R.wait_for("[...document.querySelectorAll('.app-foot a')].some(a => a.textContent === 'Помощь и инструкции' && a.href.endsWith('/wiki') && a.target === '_blank')", 20))
        S.check("администратор: политика «Обязательна всем» сохранена", await R.js(f"{SECURITY}({{totp_policy: 'all'}})") == 200)
        await A.start()
        await A.goto("/", 1.0)
        S.check("сотрудник: вместо главной — экран настройки второго фактора", await A.wait_for(GATE, 20))
        t = await A.js("document.querySelector('.totp-gate').innerText")
        S.check("инструкция: Яндекс ID, App Store и Google Play, QR-код, резервные коды", all(w in t for w in ("Яндекс ID", "App Store", "Google Play", "QR-код", "резервные коды")), t[:300])
        links = await A.js("[...document.querySelectorAll('.totp-guide a')].map(a => decodeURI(a.href))")
        S.check("ссылки: подробная инструкция в вики и проект", any("/wiki/" in h and "второго-фактора" in h for h in links) and any(h.rstrip('/').endswith("/peregovorka") for h in links), str(links))
        S.check("курсор сразу в поле пароля", await A.js("document.activeElement?.type === 'password'"))
        S.check("остальные разделы недоступны (нет шапки с разделами)", not await A.js("!!document.querySelector('header nav a[href=\"/history\"]')"))
        await A.shot("totp-gate-1366")
        await A.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
        await asyncio.sleep(0.6)
        S.check("390 px: инструкция над формой, без горизонтальной прокрутки",
                await A.js("(() => { const g = document.querySelector('.totp-guide').getBoundingClientRect(), f = document.querySelector('.totp-gate input[type=password]').getBoundingClientRect();"
                           " return f.top > g.bottom && document.documentElement.scrollWidth <= innerWidth + 1; })()"))
        await A.shot("totp-gate-390")
        await A.send("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        await A.goto("/", 1.5)
        await A.wait_for(GATE, 20)
        await A.js("(() => { const i = document.querySelector('.totp-gate input[type=password]'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, 'alice-pass');"
                   " i.dispatchEvent(new Event('input', {bubbles: true})); [...document.querySelectorAll('.totp-gate button')].find(b => b.textContent.trim() === 'Настроить').click(); })()")
        S.check("телефон: кнопка «Добавить в приложение на этом телефоне» со ссылкой otpauth://",
                await A.wait_for("[...document.querySelectorAll('.totp-gate a')].some(a => a.textContent === 'Добавить в приложение на этом телефоне' && a.href.startsWith('otpauth://totp/'))", 15))
        await A.shot("totp-gate-phone-link")
        errs = await A.js("window.__errs || []")
        S.check("ошибок страницы нет", not errs, str(errs))
    finally:
        try: await R.js(f"{SECURITY}({{totp_policy: 'optional'}})")
        except Exception: pass
        for c in (R, A):
            try: await c.close()
            except Exception: pass
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
