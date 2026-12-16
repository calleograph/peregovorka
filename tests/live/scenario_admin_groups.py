"""Сценарий (см. README.md): «Безопасность → Вход и сеансы» понятна без подсказок ⓘ, группы выбираются поиском в каталоге.
Пояснения к полям видны текстом; у политики второго фактора — описание выбранного варианта. При «для групп» появляется список групп:
поиск в каталоге (подставной каталог стенда), «＋ Добавить», вторая группа вручную по DN, сохранение и чтение после перезагрузки.
В «Microsoft Outlook» группы создания конференций выбираются так же. Настоящий Active Directory не проверяется."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

SECURITY = """(async (body) => { const me = await (await fetch('/api/v1/auth/me')).json();
  return (await fetch('/api/v1/admin/settings/auth_security', {method: 'PUT', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token}, body: JSON.stringify(body)})).status; })"""
READ = "(async () => (await (await fetch('/api/v1/admin/settings/auth_security')).json()))()"
FORM = "document.querySelector('main') || document.body"
SELECT = "document.querySelector('#f-totp_policy select')"


def set_value(sel, value):
    return (f"(() => {{ const e = {sel}; const proto = e.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;"
            f" Object.getOwnPropertyDescriptor(proto, 'value').set.call(e, {value!r}); e.dispatchEvent(new Event(e.tagName === 'SELECT' ? 'change' : 'input', {{bubbles: true}})); }})()")


def click(text, scope="#f-totp_groups"):
    return f"(() => {{ const b = [...document.querySelectorAll('{scope} button')].find(x => x.textContent.trim().includes({text!r}) && !x.disabled); if (!b) return false; b.click(); return true; }})()"


async def main():
    R = S.Client("root", "root", "root-pass", 9795)
    try:
        await R.start()
        S.check("исходно: политика «по желанию», групп нет", await R.js(f"{SECURITY}({{totp_policy: 'optional', totp_groups: ''}})") == 200)
        await R.goto("/admin?tab=auth_security", 1.5)
        ok = await R.wait_for(f"!!{SELECT}", 20)
        t = await R.js(f"({FORM}).innerText")
        S.check("раздел разбит на блоки: второй фактор, сеансы, приложение для компьютера",
                ok and all(w in t for w in ("Второй фактор: код из приложения на телефоне", "Сеансы", "Приложение Peregovorka для компьютера")), t[:400])
        S.check("пояснения видны текстом: что такое второй фактор, число входов, приложение без пароля",
                all(w in t for w in ("шестизначный код из приложения на телефоне", "При превышении новый вход предложит", "для Windows, Linux и macOS открывается без пароля")))
        S.check("у политики объяснён выбранный вариант («по желанию»)", "Каждый сам решает в «Личном кабинете»" in t)
        S.check("список групп скрыт, пока политика не «для групп»", not await R.js("!!document.querySelector('#f-totp_groups')"))
        await R.js(set_value(SELECT, "groups"))
        S.check("выбрали «для групп» — пояснение сменилось и появился список групп с поиском",
                await R.wait_for("!!document.querySelector('#f-totp_groups input[aria-label=\"Поиск группы\"]')", 5)
                and "Обязательно участникам групп из списка ниже" in await R.js(f"({FORM}).innerText")
                and "Групп пока нет" in await R.js("document.querySelector('#f-totp_groups').innerText"))
        await R.shot("admin-auth-groups-empty")
        await R.js(set_value("document.querySelector('#f-totp_groups input[aria-label=\"Поиск группы\"]')", "staff"))
        await R.js(click("Найти"))
        S.check("поиск в каталоге нашёл группу staff", await R.wait_for("document.querySelector('#f-totp_groups').innerText.includes('cn=staff,ou=groups,dc=corp,dc=test')", 10),
                await R.js("document.querySelector('#f-totp_groups').innerText"))
        S.check("«＋ Добавить» кладёт найденную группу в список", await R.js(click("Добавить", "#f-totp_groups .hit")))
        await R.js(set_value("document.querySelector('#f-totp_groups input[aria-label=\"DN группы\"]')", "CN=Finance,OU=Groups,DC=corp,DC=test"))
        await R.js("(() => { const i = document.querySelector('#f-totp_groups input[aria-label=\"DN группы\"]'); [...i.parentElement.querySelectorAll('button')].find(b => b.textContent.includes('Добавить')).click(); })()")
        await asyncio.sleep(0.3)
        await R.shot("admin-auth-groups-two")
        await R.js("[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Сохранить')?.click()")
        await asyncio.sleep(1.5)
        cfg = await R.js(READ)
        groups = (cfg.get("values", cfg) or {}).get("totp_groups", "") if isinstance(cfg, dict) else ""
        S.check("сохранено: политика «для групп», две группы", isinstance(cfg, dict) and (cfg.get("values", cfg)).get("totp_policy") == "groups"
                and groups.split(";") == ["cn=staff,ou=groups,dc=corp,dc=test", "cn=finance,ou=groups,dc=corp,dc=test"], str(cfg)[:400])
        await R.goto("/admin?tab=auth_security", 1.5)
        await R.wait_for("!!document.querySelector('#f-totp_groups')", 20)
        chips = await R.js("[...document.querySelectorAll('#f-totp_groups .chips-list li')].map(li => [li.title, li.innerText.replace('✕', '').trim()])")
        S.check("после перезагрузки обе группы в списке (имя группы, DN в подсказке)",
                [c[0] for c in chips] == ["cn=staff,ou=groups,dc=corp,dc=test", "cn=finance,ou=groups,dc=corp,dc=test"] and all(n in " ".join(c[1] for c in chips) for n in ("staff", "finance")), str(chips))
        await R.js("document.querySelector('#f-desktop_trust_days').scrollIntoView({block: 'center'})")
        await asyncio.sleep(0.3)
        await R.shot("admin-auth-sessions")
        await R.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
        await asyncio.sleep(0.6)
        S.check("390 px: без горизонтальной прокрутки", await R.js("document.documentElement.scrollWidth <= innerWidth + 1"))
        await R.shot("admin-auth-groups-390")
        await R.send("Emulation.clearDeviceMetricsOverride")
        await R.goto("/admin?tab=outlook", 1.5)
        S.check("Outlook: «Кому разрешено создавать конференции» — поиск групп вместо текстового поля",
                await R.wait_for("!!document.querySelector('#f-allowed_groups input[aria-label=\"Поиск группы\"]') && !document.querySelector('#f-allowed_groups textarea')", 20))
        errs = await R.js("window.__errs || []")
        S.check("ошибок страницы нет", not errs, str(errs))
    finally:
        try: await R.js(f"{SECURITY}({{totp_policy: 'optional', totp_groups: ''}})")
        except Exception: pass
        try: await R.close()
        except Exception: pass
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
