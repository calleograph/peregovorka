"""Сценарий: перенос между двумя хранилищами через интерфейс и судьба лишних копий — дата удаления на карточке, «Не удалять», очистка вручную.
Стенд: devserver_live.py, LIVE_DATA — его каталог данных. Запуск из venv backend (websockets)."""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S
from scenario_storage_transfer import Api, LIVE, nav

BTN = "[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==={0!r}&&!b.disabled)"


async def click(c, label):
    ok = await c.wait_for("!!" + BTN.format(label), 20)
    S.check(f"кнопка «{label}» есть", ok)
    if ok:
        await c.js(BTN.format(label) + ".click()")


async def main():
    root = Api("root", "root-pass")
    ids, data = {}, os.urandom(300_000)
    for key, name in (("old", "Старый том"), ("new", "Новый том")):
        p = root.call("POST", "/admin/storages", {"name": name, "kind": "local", "config": {"local_path": os.path.join(LIVE, key)}})
        os.makedirs(os.path.join(LIVE, key, "Audio"), exist_ok=True)
        ids[key] = p["id"]
    src, dst = (os.path.join(LIVE, k, "Audio", "запись.wav") for k in ("old", "new"))
    open(src, "wb").write(data)
    root.call("PUT", "/admin/settings/audio_storage", {"enabled": True, "profile_id": ids["old"]})
    A = S.Client("SM-root", "root", "root-pass", 9672)
    try:
        await A.start()
        for w, h in ((1366, 900), (390, 780)):
            await A.send("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
            if w == 1366:
                await A.goto("/admin?tab=storages", 2.5)
                await click(A, "Перенести данные между хранилищами")
                await A.wait_for("document.querySelectorAll('.modal select').length===2", 10)
                for i, k in enumerate(("old", "new")):
                    await A.js(f"(()=>{{const s=document.querySelectorAll('.modal select')[{i}];Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(s,{ids[k]!r});s.dispatchEvent(new Event('change',{{bubbles:true}}))}})()")
                    await asyncio.sleep(0.3)
                await click(A, "Оценить")
                await click(A, "Начать перенос")
                S.check("карточка называет дату удаления исходных файлов", await A.wait_for("/Перенесённые файлы удалятся с «Старый том» \\d+ [а-я]+\\./.test(document.body.innerText)", 40))
                S.check("файл скопирован, источник цел", open(dst, "rb").read() == data and os.path.exists(src))
            S.check(f"нет горизонтальной прокрутки ({w}px)", await A.js("document.documentElement.scrollWidth<=innerWidth"))
            await A.js(BTN.format("Не удалять") + ".scrollIntoView({block:'center'})")
            await A.shot(f"migration-{w}")
        await click(A, "Не удалять")
        S.check("удаление по сроку отменено", await A.wait_for("document.body.innerText.includes('останутся, пока вы их не очистите')&&!" + BTN.format("Не удалять"), 10))
        r = root.call("PUT", "/admin/settings/audio_storage", {"enabled": True, "profile_id": ids["old"]})
        job = root.call("GET", "/admin/storage/migrations")["items"][0]
        r = root.call("POST", f"/admin/storage/migrations/{job['id']}/clean", {"confirm": "Старый том"})
        S.check("хранилище, снова выбранное для записей, очистить нельзя", r.get("_status") == 409 and "снова выбрано" in r["_body"] and os.path.exists(src), str(r))
    finally:
        await A.close()
    bad = [r for r in S.results if not r[1]]
    print(f"ИТОГО: {len(S.results) - len(bad)} из {len(S.results)}; не прошли: {[b[0] for b in bad]}")
    sys.exit(bool(bad))


asyncio.run(main())
