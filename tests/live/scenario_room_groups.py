"""Сценарий (см. README.md): группы комнат на главной.

Администратор создаёт группу «Отдел продаж» (значок из библиотеки, цвет), переносит в неё две комнаты стенда и назначает владельцем bob.
alice видит на главной одну плитку группы вместо двух комнат, открывает группу (адрес ?g=…), находит группу и комнату поиском.
bob (владелец) создаёт в группе комнату через «Новая комната» — сразу открываются её настройки; открывает «Настройки группы».
Снимки — в tests/live/out/. Стенд: devserver_live.py + `npm run dev`; LiveKit не нужен."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S


async def api(c, method, path, body=None):
    js = (f"(async()=>{{const me=await (await fetch('/api/v1/auth/me')).json();const r=await fetch('/api/v1{path}',{{method:'{method}',headers:{{'content-type':'application/json','X-CSRF-Token':me.csrf_token||''}},"
          f"body:{json.dumps(json.dumps(body)) if body is not None else 'undefined'}}});let j=null;try{{j=await r.json()}}catch(e){{}}return {{s:r.status,j}}}})()")
    return await c.js(js)


TEXT = "document.querySelector('main')?.innerText || document.body.innerText"


async def main():
    R = S.Client("root", "root", "root-pass", 9571); await R.start()
    try:
        g = await api(R, "POST", "/room-groups", {"name": "Отдел продаж", "description": "Комнаты отдела и его проектов"})
        S.check("администратор создал группу", g["s"] == 201, g["s"])
        gid = g["j"]["id"]
        await api(R, "PUT", f"/room-groups/{gid}/icon/library", {"key": "handshake"})
        await api(R, "PUT", f"/room-groups/{gid}/icon/color", {"hue": 145})
        rooms = (await api(R, "GET", "/admin/rooms"))["j"]
        staff = [r for r in rooms if r["acl"]][:2]
        for r in staff:
            await api(R, "PATCH", f"/admin/rooms/{r['id']}", {"group_id": gid})
        bob = (await api(R, "GET", "/admin/directory/search?kind=user&q=bob"))["j"]
        m = await api(R, "PUT", f"/room-groups/{gid}/members", {"owners": [{"subject_type": "user", "subject_ref": bob[0]["ref"], "display_name": bob[0]["name"]}]})
        S.check("две комнаты в группе, bob — владелец", len(staff) == 2 and m["s"] == 200, [r["name"] for r in staff])
        await R.goto("/admin?tab=room_groups", 3)
        S.check("раздел «Группы комнат» в администрировании", "Отдел продаж" in await R.js(TEXT))
        await R.shot("admin-groups")
    finally:
        await R.close()

    A = S.Client("alice", "alice", "alice-pass", 9572); await A.start()
    try:
        await A.goto("/", 3)
        t = await A.js(TEXT)
        names = [r["name"] for r in staff]
        S.check("alice видит плитку группы", "Отдел продаж" in t and "2 комнаты" in t)
        S.check("комнаты группы не повторяются на главной", all(n not in t for n in names), names)
        tile = await A.js("(()=>{const a=[...document.querySelectorAll('a.rg')].find(b=>b.textContent.includes('Отдел продаж'));if(!a)return null;"
                          "const f=a.querySelector('.rc-foot'),c=f&&f.querySelector('.rc-cap'),g=f&&f.querySelector('.rc-go');"
                          "return {text:a.textContent, gap:c&&g?g.getBoundingClientRect().left-c.getBoundingClientRect().right:-1, h:a.getBoundingClientRect().height,"
                          "room:document.querySelector('a.rc:not(.rg)')?.getBoundingClientRect().height||0}})()")
        S.check("плитка группы — ссылка того же вида, что карточка комнаты", tile is not None, str(tile)[:200])
        S.check("в плитке группы нет плашки «Встреч нет»", tile is not None and "Встреч нет" not in tile["text"])
        S.check("подвал плитки: «2 комнаты» и «Открыть» разнесены", tile is not None and tile["gap"] > 16, str(tile and tile["gap"]))
        S.check("высота плитки группы как у карточки комнаты", tile is not None and abs(tile["h"] - tile["room"]) <= 2 if tile and tile["room"] else True, str(tile and (tile["h"], tile["room"])))
        cal = await A.js("fetch('/api/v1/calendar/status').then(r=>r.json()).then(j=>!!j.available).catch(()=>false)")
        S.check("кнопка «Календарь» на главной только при включённом календаре", (await A.js("!!document.querySelector('.hero-calendar')")) == cal, f"календарь включён: {cal}")
        await A.shot("main-with-group")
        await A.js("[...document.querySelectorAll('a.rg')].find(b=>b.textContent.includes('Отдел продаж'))?.click()")
        await asyncio.sleep(1.5)
        t = await A.js(TEXT)
        S.check("группа открылась: шапка и обе комнаты", "Все переговорки" in t and all(n in t for n in names) and "?g=" in await A.js("location.search"))
        S.check("у сотрудника нет кнопок владельца", "Новая комната" not in t and "Настройки группы" not in t)
        await A.shot("group-open")
        await A.js("history.back()"); await asyncio.sleep(1.2)
        S.check("«назад» возвращает к списку", "Все переговорки" not in await A.js(TEXT))
        await A.js("(()=>{const i=document.querySelector('.rooms-toolbar input');const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(i,'продаж');i.dispatchEvent(new Event('input',{bubbles:true}));})()")
        await asyncio.sleep(0.8)
        S.check("поиск находит группу", "Отдел продаж" in await A.js(TEXT))
        q = names[0].split()[0]
        await A.js(f"(()=>{{const i=document.querySelector('.rooms-toolbar input');const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(i,{json.dumps(q)});i.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
        await asyncio.sleep(0.8)
        S.check("поиск находит комнату внутри группы", names[0] in await A.js(TEXT), q)
        errs = await A.js("window.__errs"); S.check("ошибок страницы у alice нет", not errs, errs)
    finally:
        await A.close()

    B = S.Client("bob", "bob", "bob-pass", 9573); await B.start()
    try:
        await B.goto(f"/?g={gid}", 3)
        t = await B.js(TEXT)
        S.check("владелец видит кнопки группы", "Новая комната" in t and "Настройки группы" in t and "вы владелец" in t)
        await B.js("[...document.querySelectorAll('.rg-actions button')].find(b=>b.textContent.includes('Новая комната')).click()")
        await asyncio.sleep(0.8)
        focused = await B.js("document.activeElement?.placeholder || ''")
        S.check("курсор сразу в поле названия", "Планёрка" in focused, focused)
        await B.js("(()=>{const i=document.activeElement;const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(i,'Планёрка продаж');i.dispatchEvent(new Event('input',{bubbles:true}));})()")
        await B.shot("new-room")
        await B.js("[...document.querySelectorAll('[role=dialog] button')].find(b=>b.textContent.trim()==='Создать').click()")
        ok = await B.wait_for("[...document.querySelectorAll('[role=dialog]')].some(d=>d.textContent.includes('Настройки комнаты'))", 10)
        S.check("после создания открылись настройки комнаты", ok)
        await asyncio.sleep(1)
        await B.shot("room-settings")
        await B.js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))"); await asyncio.sleep(1.5)
        S.check("новая комната в группе", "Планёрка продаж" in await B.js(TEXT))
        await B.js("[...document.querySelectorAll('.rg-actions button')].find(b=>b.textContent.includes('Настройки группы')).click()")
        ok = await B.wait_for("[...document.querySelectorAll('[role=dialog]')].some(d=>d.textContent.includes('Люди группы') && d.textContent.includes('Значок группы'))", 10)
        S.check("настройки группы: значок и люди", ok)
        await asyncio.sleep(0.8)
        await B.shot("group-settings")
        errs = await B.js("window.__errs"); S.check("ошибок страницы у bob нет", not errs, errs)
    finally:
        await B.close()
    bad = [n for n, ok, _ in S.results if not ok]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {bad}")


if __name__ == "__main__":
    asyncio.run(main())
