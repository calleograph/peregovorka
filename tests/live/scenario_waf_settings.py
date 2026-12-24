"""Сценарий: настройки сохраняются, когда перед сервером стоит WAF (ModSecurity + OWASP CRS, уровень строгости 2: правило 931130 отклоняет адрес вида https://… в теле запроса).
Стенд: devserver_live.py на 8000, WAF перед ним, страница — через WAF:
  docker run -d --rm --name pgwaf --network host -e PORT=18942 -e SSL_PORT=18943 -e BACKEND=http://127.0.0.1:8000 -e BLOCKING_PARANOIA=2 \\
    -e ALLOWED_METHODS="GET HEAD POST PUT PATCH DELETE OPTIONS" owasp/modsecurity-crs:nginx-alpine
  DEV_BACKEND_URL=http://127.0.0.1:18942 npm run dev
Не проверяет WAF других производителей."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

FILL = "((sel, v) => { const el = document.querySelector(sel); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })); })"
FORM = "[...document.querySelectorAll('form')].find(f=>f.querySelector('h2')?.textContent.includes('через MULTIFACTOR'))"
MARK = "[...{0}.querySelectorAll('label')].find(l=>l.textContent.trim().startsWith('{1}')).closest('label,div').querySelector('input').setAttribute('data-t','{2}')"


async def save(c, text):
    await c.js(FORM + ".requestSubmit()")
    return await c.wait_for(f"[...{FORM}.querySelectorAll('.alert')].some(a=>a.textContent.includes('{text}'))", 10)


async def main():
    c = S.Client("WAF-root", "root", "root-pass", 9688)
    await c.start()
    await c.goto("/admin?tab=auth_security", 2.5)
    await c.wait_for("!!" + FORM, 15)
    for label, tag in (("Адрес API", "url"), ("API Key", "key"), ("API Secret", "secret")):
        await c.js(MARK.format(FORM, label, tag))
    await c.js(f"{FILL}('[data-t=key]', 'rs_stand'); {FILL}('[data-t=secret]', 'stand-secret')")
    S.check("ключи сохраняются через WAF, адрес по умолчанию не мешает", await save(c, "Сохранено"))
    await c.js(f"{FILL}('[data-t=url]', 'https://api.example.org')")
    S.check("адрес с https:// WAF отклоняет, сообщение говорит, кто отказал", await save(c, "Запрос отклонил WAF"))
    await c.shot("waf-403")
    await c.js(f"{FILL}('[data-t=url]', 'api.example.org')")
    S.check("тот же адрес без https:// сохраняется", await save(c, "Сохранено"))
    S.check("сервер дополнил схему", await c.wait_for("document.querySelector('[data-t=url]').value==='https://api.example.org'", 5))
    await c.close()
    bad = [r for r in S.results if not r[1]]
    print(f"\nИтого: {len(S.results) - len(bad)} из {len(S.results)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
