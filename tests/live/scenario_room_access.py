"""Сценарий (см. README.md): кто может входить и кому вход закрыт — у группы комнат и у комнаты; приложение для этого устройства в подвале.

Администратор создаёт группу «Закрытый отдел», переносит в неё комнату стенда и закрывает вход alice на уровне группы. В «Настройках группы» —
блок «Вход в комнаты группы» (два списка), в настройках комнаты — три списка: «Кто может заходить», «Кому вход закрыт», «Руководители».
alice не видит группу на главной; по прямой ссылке на комнату — спокойная карточка «Нет доступа» (без красной ошибки), по ссылке на группу —
короткое уведомление. bob, которого группа пускает, входит. В подвале выделено приложение для системы браузера (headless Chromium в Linux — «Linux»).
В конце запрет снимается и группа удаляется: стенд остаётся прежним. LiveKit не нужен. Снимки — в tests/live/out/."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S
from scenario_room_groups import TEXT, api


async def main():
    R = S.Client("root", "root", "root-pass", 9581); await R.start()
    try:
        g = (await api(R, "POST", "/room-groups", {"name": "Закрытый отдел"}))["j"]
        gid = g["id"]
        room = [r for r in (await api(R, "GET", "/admin/rooms"))["j"] if r["acl"] and not r.get("group_id")][0]
        await api(R, "PATCH", f"/admin/rooms/{room['id']}", {"group_id": gid})
        alice = (await api(R, "GET", "/admin/directory/search?kind=user&q=alice"))["j"][0]
        m = await api(R, "PUT", f"/room-groups/{gid}/members", {"deny": [{"subject_type": "user", "subject_ref": alice["ref"], "display_name": alice["name"]}]})
        S.check("администратор закрыл вход alice в группу", m["s"] == 200 and [a["effect"] for a in m["j"]["access"]] == ["deny"], m["s"])

        await R.goto("/admin?tab=room_groups", 3)
        await R.js("[...document.querySelectorAll('button.rg-row')].find(b=>b.textContent.includes('Закрытый отдел'))?.click()")
        await asyncio.sleep(1.5)
        dlg = await R.js("document.querySelector('[role=dialog]')?.innerText || ''")
        S.check("в настройках группы — блок «Вход в комнаты группы» с двумя списками",
                all(x in dlg for x in ("Вход в комнаты группы", "Кто может входить", "Кому вход закрыт", alice["name"])), dlg[:300])
        over = await R.js("(()=>{const d=document.querySelector('[role=dialog]');return d?d.scrollWidth-d.clientWidth:-1})()")
        S.check("окно группы без горизонтальной прокрутки", over is not None and 0 <= over <= 1, over)
        await R.shot("group-access")
        await R.js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); await asyncio.sleep(0.5)

        await R.goto("/admin?tab=rooms", 3)
        await R.js(f"[...document.querySelectorAll('tr')].find(tr=>tr.textContent.includes({json.dumps(room['name'])}))?.querySelector('button.btn.ghost')?.click()")
        await asyncio.sleep(1.5)
        await R.js("[...document.querySelectorAll('[role=tab]')].find(t=>/Доступ/.test(t.textContent))?.click()")
        await asyncio.sleep(1)
        t = await R.js("document.querySelector('[role=dialog]')?.innerText || document.body.innerText")
        S.check("в доступе комнаты три списка, среди них «Кому вход закрыт»", all(x in t for x in ("Кто может заходить", "Кому вход закрыт", "Руководители комнаты")), t[:200])
        await R.shot("room-access-lists")
        errs = await R.js("window.__errs"); S.check("ошибок страницы у администратора нет", not errs, errs)
    finally:
        await R.close()

    A = S.Client("alice", "alice", "alice-pass", 9582); await A.start()
    try:
        await A.goto("/", 3)
        S.check("alice не видит закрытую для неё группу", "Закрытый отдел" not in await A.js(TEXT))
        mine = await A.js("[...document.querySelectorAll('.app-foot-platform.is-yours')].map(a=>a.textContent.trim())")
        S.check("в подвале выделено приложение для этой системы (Linux)", mine == ["Linux — подходит для этого устройства"], mine)
        await A.shot("footer-yours")
        await A.goto(f"/rooms/{room['slug']}", 3)
        card = await A.js("(()=>{const c=document.querySelector('.card.no-access');return c?{t:c.innerText,red:!!document.querySelector('.alert.error')}:null})()")
        S.check("по ссылке на комнату — короткая карточка «Нет доступа», без красной ошибки", card is not None and " ".join(card["t"].split()) == "Нет доступа К списку переговорок" and not card["red"], card)
        S.check("комнату alice не показывают: ни названия, ни причины", card is not None and room["name"] not in card["t"] and "запрет" not in card["t"].lower(), card)
        await A.shot("no-access")
        await A.goto(f"/?g={gid}", 0.2)
        S.check("по ссылке на группу — спокойное уведомление", await A.wait_for("document.querySelector('.toast')?.textContent.includes('Группа комнат недоступна или удалена')", 6))
        S.check("и группа закрыта: адрес без ?g=", "g=" not in await A.js("location.search"))
        errs = await A.js("window.__errs"); S.check("ошибок страницы у alice нет", not errs, errs)
    finally:
        await A.close()

    B = S.Client("bob", "bob", "bob-pass", 9583); await B.start()
    try:
        await B.goto("/", 3)
        S.check("bob группу видит: его она пускает", "Закрытый отдел" in await B.js(TEXT))
        r = await api(B, "GET", f"/rooms/resolve/{room['slug']}")
        S.check("комната открывается bob", r["s"] == 200, r["s"])
    finally:
        await B.close()

    R = S.Client("root", "root", "root-pass", 9584); await R.start()
    try:                                                        # стенд — в прежнее состояние
        await api(R, "PATCH", f"/admin/rooms/{room['id']}", {"group_id": None})
        S.check("группа удалена, комната вернулась на главную", (await api(R, "DELETE", f"/room-groups/{gid}"))["s"] == 204)
    finally:
        await R.close()
    bad = [n for n, ok, _ in S.results if not ok]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {bad}")


if __name__ == "__main__":
    asyncio.run(main())
