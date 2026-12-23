"""Снимки интерфейса для README (docs/img, 1600×900) и вики (wiki/images) на стенде с вымышленными данными — повторяемо, после заметных изменений интерфейса.
Стенд: devserver_live.py с LIVE_SHOWCASE=1 LIVE_MOCK_LLM=1 LIVE_SEED_MEMORY=1 LIVE_FAKE_EGRESS=1 и чистым LIVE_DATA, LiveKit, vite (см. README.md в этом каталоге);
LIVE_BACKEND — адрес backend стенда (для /__dev/segment и подготовки данных).
Камеры участников заменены силуэтами, устройства — обычными названиями (SHOWCASE_INIT): в кадре нет тестовой картинки браузера.
На стенде нет распознавания речи: реплики подаются через /__dev/segment, а пометка «Транскрибация запускается…» на снимке скрывается.
Запуск: python tests/live/shots.py [имя_снимка ...] — без имён снимает всё. SHOTS_OUT — каталог для пробного прогона (внутри docs/img и wiki/images), по умолчанию — репозиторий.
Правило вики: ширина не больше 1280 px, файл не больше 300 КБ (крупный снимок сохраняется с палитрой 256 цветов). После прогона — просмотреть каждый снимок глазами."""
import asyncio, base64, io, json, os, sys, urllib.request
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

DEV = os.environ.get("LIVE_BACKEND", "http://127.0.0.1:8000")
ROOT = os.environ.get("SHOTS_OUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
WIKI, README = os.path.join(ROOT, "wiki", "images"), os.path.join(ROOT, "docs", "img")
ONLY = set(sys.argv[1:])
MAX_BYTES = 300 * 1024

# Устройства с обычными названиями и камера-силуэт (цвет — по window.__cam). Подменяется прототип MediaDevices: обёртки приложения его и вызывают.
SHOWCASE_INIT = r"""
(() => { const P = window.MediaDevices && MediaDevices.prototype; if (!P) return; const realEnum = P.enumerateDevices, realGum = P.getUserMedia;
  const N = {audioinput: ['Микрофон гарнитуры (USB)', 'Встроенный микрофон', 'Микрофон камеры'], audiooutput: ['Динамики гарнитуры (USB)', 'Встроенные динамики', 'Монитор (HDMI)'], videoinput: ['Встроенная камера HD', 'Камера USB']};
  P.enumerateDevices = async function () { const n = {}; return (await realEnum.call(this)).map(d => { const i = n[d.kind] = (n[d.kind] ?? -1) + 1;
    const label = d.label ? (N[d.kind] || [])[i] || d.label : ''; return {deviceId: d.deviceId, groupId: d.groupId, kind: d.kind, label, toJSON() { return {deviceId: d.deviceId, groupId: d.groupId, kind: d.kind, label}; }}; }); };
  const COL = {a: ['#3a567c', '#96b0cd'], b: ['#604878', '#bca6d2'], c: ['#34685f', '#92c4ba'], d: ['#785838', '#d6ba96']};
  P.getUserMedia = async function (c) { const s = await realGum.call(this, c); const v = s.getVideoTracks()[0]; if (!v) return s;
    const [bg, fg] = COL[window.__cam] || COL.a; const cv = document.createElement('canvas'); cv.width = 1280; cv.height = 720; const g = cv.getContext('2d');
    const draw = () => { const gr = g.createLinearGradient(0, 0, 0, 720); gr.addColorStop(0, bg); gr.addColorStop(1, '#1d2533'); g.fillStyle = gr; g.fillRect(0, 0, 1280, 720);
      g.fillStyle = fg; g.beginPath(); g.arc(640, 300, 118, 0, 7); g.fill(); g.beginPath(); g.ellipse(640, 740, 300, 280, 0, 0, 7); g.fill(); };
    draw(); const t = cv.captureStream(10).getVideoTracks()[0]; const iv = setInterval(draw, 500);
    const settings = v.getSettings(); Object.defineProperty(t, 'label', {value: N.videoinput[0]});
    t.getSettings = () => ({...settings, width: 1280, height: 720}); const st = t.stop.bind(t); t.stop = () => { clearInterval(iv); v.stop(); st(); };
    s.removeTrack(v); s.addTrack(t); return s; };
})();
"""
SCREEN_INIT = r"""
navigator.mediaDevices.getDisplayMedia = async function () {
  const c = document.createElement('canvas'); c.width = 1600; c.height = 900; const g = c.getContext('2d');
  const draw = () => { g.fillStyle = '#f4f6fa'; g.fillRect(0, 0, 1600, 900); g.fillStyle = '#1f3b70'; g.fillRect(0, 0, 1600, 110);
    g.fillStyle = '#fff'; g.font = '600 52px sans-serif'; g.fillText(window.__title || 'План внедрения', 60, 72);
    const bars = window.__bars || [260, 380, 470, 540, 600]; bars.forEach((h, i) => { g.fillStyle = ['#3b6fd8', '#4f86e8', '#6a9cf0', '#2f5fb3', '#1f4c99'][i % 5]; g.fillRect(140 + i * 260, 820 - h, 170, h); });
    g.fillStyle = '#334'; g.font = '32px sans-serif'; ['Янв', 'Фев', 'Мар', 'Апр', 'Май'].forEach((m, i) => g.fillText(m, 185 + i * 260, 865)); };
  setInterval(draw, 200); draw(); return c.captureStream(5);
};
"""
BASE_INIT = S.INIT
# служебная строка версии стенда («Версия: 0.93.2 · abcdef0») — не часть интерфейса, который описывает вики
HIDE_VERSION = "[...document.querySelectorAll('div,span,p,small')].filter(e=>e.children.length===0&&/^Версия: /.test(e.textContent.trim())).forEach(e=>e.style.display='none')"
# ссылки в окнах (гостевая, зрителя, выступающих) строятся из адреса страницы: вместо адреса стенда — вымышленный адрес сервера
PUBLIC_ADDR = """(()=>{const o=location.origin, n='https://meet.example.org';const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  for(let x=w.nextNode();x;x=w.nextNode())if(x.nodeValue.includes(o))x.nodeValue=x.nodeValue.split(o).join(n);
  document.querySelectorAll('input').forEach(i=>{if(i.value.includes(o))i.value=i.value.split(o).join(n)})})()"""
HIDE_ASR_NOTE = """[...document.querySelectorAll('.transcript .alert, .transcript [role=status], .st-toasts .alert')].filter(a=>/распознавания|запускается/.test(a.textContent)||a.closest('.st-toasts')).forEach(a=>a.remove());
[...document.querySelectorAll('.badge.warn')].filter(b=>/Транскрибация запускается/.test(b.textContent)).forEach(b=>b.remove())"""

# стенограмма и чат встречи — к последним сообщениям (окно снимка меньше, чем у браузера участника, и прокрутка остаётся посередине)
SCROLL_DOWN = "[...document.querySelectorAll('aside *, .side *, [class*=transcript] *, [class*=chat] *')].filter(e=>e.scrollHeight>e.clientHeight+4&&/auto|scroll/.test(getComputedStyle(e).overflowY)).forEach(e=>e.scrollTop=e.scrollHeight)"


def client(label, login, password, port, cam):
    """Браузер участника: своя камера-силуэт (cam — a/b/c/d)."""
    S.INIT = BASE_INIT + SHOWCASE_INIT + SCREEN_INIT + f"\nwindow.__cam = {cam!r};"
    return S.Client(label, login, password, port)


def save(name, png: bytes):
    """«readme/имя» — в docs/img как есть; остальное — в вики: больше 300 КБ — палитра 256 цветов (на интерфейсе разницы почти нет)."""
    from PIL import Image
    out = README if name.startswith("readme/") else WIKI
    name = name.removeprefix("readme/")
    os.makedirs(out, exist_ok=True)
    data = png
    if len(data) > MAX_BYTES and out == WIKI:
        im = Image.open(io.BytesIO(png)).convert("RGB").quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        buf = io.BytesIO(); im.save(buf, "PNG", optimize=True); data = buf.getvalue()
    open(os.path.join(out, name), "wb").write(data)
    w, h = Image.open(io.BytesIO(data)).size
    print(f"{name}: {w}×{h}, {len(data) // 1024} КБ" + ("  ← больше 300 КБ" if len(data) > MAX_BYTES and out == WIKI else ""), flush=True)


def wanted(*names):
    return not ONLY or bool(ONLY & set(names))


async def shot(c, name, w=1280, h=900, clip=None, el=None, pad=0, max_h=None):
    """Снимок окна w×h; clip — {x, y, width, height}; el — CSS-селектор элемента, который нужно снять целиком (с полями pad)."""
    if not wanted(name, name.removeprefix("readme/").removesuffix(".png"), name.removesuffix(".png")):
        return
    await c.send("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
    await asyncio.sleep(1.2)
    await c.js(HIDE_VERSION)
    await c.js(PUBLIC_ADDR)
    if el:
        # clip — в координатах документа, а не окна: прибавляется прокрутка
        r = await c.js(f"(()=>{{const r=document.querySelector({json.dumps(el)}).getBoundingClientRect();return {{x:r.left+scrollX,y:r.top+scrollY,width:r.width,height:r.height}}}})()")
        clip = {"x": max(0, r["x"] - pad), "y": max(0, r["y"] - pad), "width": min(w, r["width"] + 2 * pad), "height": min(max_h or 10**5, r["height"] + 2 * pad)}
    p = {"format": "png"}
    if clip:
        p["clip"] = {**clip, "scale": 1}
    r = await c.send("Page.captureScreenshot", **p)
    save(name, base64.b64decode(r["data"]))


async def api(c, method, path, body=None):
    js = f"""(async()=>{{const me=await (await fetch('/api/v1/auth/me')).json();const r=await fetch('/api/v1{path}',{{method:'{method}',headers:{{'content-type':'application/json','X-CSRF-Token':me.csrf_token||''}},
      body:{json.dumps(json.dumps(body)) if body is not None else 'undefined'}}});let j=null;try{{j=await r.json()}}catch(e){{}}return {{s:r.status,j}}}})()"""
    r = await c.js(js)
    assert r and r["s"] < 400, f"{method} {path}: {r}"
    return r["j"]


async def click(c, text, scope="button", exact=False):
    cond = f"x.textContent.trim()==={json.dumps(text)}" if exact else f"x.textContent.includes({json.dumps(text)})"
    ok = await c.js(f"(()=>{{const b=[...document.querySelectorAll({json.dumps(scope)})].find(x=>{cond}&&x.offsetParent!==null);if(!b)return false;b.click();return true}})()")
    assert ok, f"нет кнопки «{text}» ({scope})"
    await asyncio.sleep(0.6)


async def fill(c, selector, value, nth=0):
    """Ввод в поле React: через собственный установщик value и событие input."""
    ok = await c.js(f"""(()=>{{const i=document.querySelectorAll({json.dumps(selector)})[{nth}];if(!i)return false;
      const set=Object.getOwnPropertyDescriptor(i.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,'value').set;
      set.call(i,{json.dumps(value)});i.dispatchEvent(new Event('input',{{bubbles:true}}));return true}})()""")
    assert ok, f"нет поля {selector}"


async def by_label(c, label, value, scope="[role=dialog]"):
    """Поле по тексту его подписи."""
    ok = await c.js(f"""(()=>{{const l=[...document.querySelectorAll({json.dumps(scope + ' label')})].find(x=>x.textContent.trim().startsWith({json.dumps(label)}));
      const i=l&&(l.querySelector('input,textarea')||document.getElementById(l.htmlFor));if(!i)return false;
      const set=Object.getOwnPropertyDescriptor(i.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,'value').set;
      set.call(i,{json.dumps(value)});i.dispatchEvent(new Event('input',{{bubbles:true}}));return true}})()""")
    assert ok, f"нет поля «{label}»"


def dev(path, body):
    urllib.request.urlopen(urllib.request.Request(f"{DEV}/__dev/{path}", method="POST", data=json.dumps(body).encode(), headers={"content-type": "application/json"})).read()


async def esc(c):
    await c.send("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    await c.send("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    await asyncio.sleep(0.5)


async def room_id(c, slug):
    return next(r["id"] for r in await api(c, "GET", "/rooms") if r["slug"] == slug)


def prep():
    """Данные витрины через API стенда: видеозапись, встречи из календаря, переписка. Повторный запуск на том же стенде добавит ещё встречи и сообщения — стенд каждый раз чистый."""
    import httpx, uuid

    def session(login):
        c = httpx.Client(base_url=DEV + "/api/v1", timeout=20)
        c.post("/auth/login", json={"login": login, "password": login + "-pass"}).raise_for_status()
        me = c.get("/auth/me").json()
        c.headers["X-CSRF-Token"] = me["csrf_token"]
        c.uid = me["user"]["id"]
        return c

    root = session("root")
    for group, body in (("outlook", {"enabled": True}), ("general", {"temp_room_max_per_user": 5, "peer_rooms_enabled": True}), ("video", {"enabled": True, "min_free_gb": 1, "max_concurrent": 3}),
                        ("api", {"enabled": True}), ("protocol", {"external_mode": "free"}),
                        # ответы модели подставляет стенд (LIVE_MOCK_LLM=1, mock_llm.py) — адрес и ключ вымышленные, в сеть запрос не уходит
                        ("llm", {"enabled": True, "provider": "external", "type": "openai_compatible", "base_url": "https://llm.example.org/v1", "model": "corp-llm-14b", "api_key": "k"})):
        root.put(f"/admin/settings/{group}", json=body).raise_for_status()
    rooms = {r["slug"]: r for r in root.get("/rooms").json()}
    root.patch(f"/rooms/{rooms['arch']['id']}/manage", json={"video_mode": "manual", "record_audio": True}).raise_for_status()
    # трансляция: подставной Egress стенда отдаёт живой HLS из снимка встречи (LIVE_EGRESS_POSTER)
    root.put("/admin/settings/live", json={"enabled": True, "min_free_gb": 1, "max_concurrent": 1, "after_end_keep_min": 0}).raise_for_status()
    efir = root.post("/admin/rooms", json={"slug": "itogi", "name": "Итоги квартала", "room_type": "broadcast", "acl": [], "moderators": [], "max_participants": 20,
                                           "description": "Обращение руководства и ответы на вопросы сотрудников"}).json()
    root.patch(f"/rooms/{efir['id']}/live", json={"live_enabled": True, "live_own_hls": True, "live_title": "Итоги квартала: обращение руководства"}).raise_for_status()
    # подключение к модели — именованным профилем, как в рабочей установке (иначе в документах подпись «Прежнее подключение»)
    root.post("/admin/api-profiles", json={"kind": "llm", "name": "Корпоративная модель", "secret": "k", "make_default": True,
                                           "config": {"enabled": True, "provider": "external", "type": "openai_compatible", "base_url": "https://llm.example.org/v1", "model": "corp-llm-14b"}}).raise_for_status()
    # почта: без исходящего сервера окно «Отправить материалы» показывает ошибку (письма стенд не отправляет — снимок только окна)
    root.post("/admin/mail/profiles", json={"name": "Почтовый сервер", "host": "mail.example.org", "port": 587, "security": "starttls", "auth_type": "none",
                                            "from_address": "peregovorka@example.org"}).raise_for_status()
    alice, bob, dave = session("alice"), session("bob"), session("dave")
    # предстоящие встречи администратора — тем же путём, что надстройка Outlook
    addin = httpx.Client(base_url=DEV + "/api/v1", timeout=20, headers={"Authorization": "Bearer " + root.post("/outlook/token").json()["token"]})
    people = [{"email": "alice@corp.test", "name": "Алиса Крылова"}, {"email": "bob@corp.test", "name": "Борис Мартынов"}, {"email": "partner@example.org", "name": "Ольга Новикова"}]
    day = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for subject, start, minutes, who in (("Согласование договора с поставщиком", day + timedelta(days=1, hours=2), 60, people),
                                         ("Обзор проектов квартала", day + timedelta(days=2, hours=4), 90, people[:2])):
        addin.post("/outlook/meetings", json={"key": "shots" + uuid.uuid4().hex, "subject": subject, "start": start.isoformat().replace("+00:00", "Z"),
                                              "end": (start + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z"), "attendees": who,
                                              "organizer": "root@corp.test", "tz": "Europe/Moscow"}).raise_for_status()
    # групповая переписка и личная
    g = root.post("/chats/group", json={"title": "Запуск нового склада", "members": [{"id": alice.uid}, {"id": bob.uid}, {"id": dave.uid}]}).json()
    for who, text in ((root, "Коллеги, встреча с поставщиком завтра, ссылка в календаре."), (alice, "Обновила график поставок, файл в папке проекта."),
                      (bob, "Спасибо! Посмотрю после обеда и отпишусь."), (dave, "По складу: стеллажи привезут в четверг."),
                      (alice, "Отлично, тогда приёмку ставим на пятницу.")):
        who.post(f"/chats/{g['id']}/messages", json={"text": text, "client_id": uuid.uuid4().hex}).raise_for_status()
    d = alice.post("/chats/direct", json={"id": bob.uid}).json()
    bob.post(f"/chats/{d['id']}/messages", json={"text": "Алиса, пришлёшь презентацию к созвону?", "client_id": uuid.uuid4().hex}).raise_for_status()
    for c in (root, alice, bob, dave):                   # иначе в «Активных устройствах» профиля — строка python-httpx
        c.post("/auth/logout").raise_for_status()


async def pages(R, B):
    """Страницы без встречи: администрирование, профиль, чаты. R — администратор, B — сотрудник (Алиса)."""
    if wanted("readme/admin.png", "admin-users", "admin-site-settings"):
        await R.goto("/admin?tab=rooms", 3)
        await R.wait_for("document.querySelectorAll('table tbody tr').length>=5", 20)
        await shot(R, "readme/admin.png", 1600, 900)
        await R.goto("/admin?tab=users", 3)
        await R.wait_for("document.querySelectorAll('table tbody tr').length>=5", 20)
        await shot(R, "admin-users.png")
        await R.goto("/admin?tab=site", 3)
        await shot(R, "admin-site-settings.png")
    if wanted("admin-public-api-integration", "dialog-new-webhook-recipient"):
        await R.goto("/admin?tab=public_api", 3)
        await click(R, "Интеграции и ключи", "button[role=tab]")
        await click(R, "Новая интеграция")
        await fill(R, '[role=dialog] input[placeholder*="CRM"]', "Учёт заявок (Service Desk)")
        for sc in ("rooms:read", "meetings:read", "transcripts:read"):
            await R.js(f"[...document.querySelectorAll('[role=dialog] label.check')].find(l=>l.textContent.includes('{sc}'))?.querySelector('input')?.click()")
        await click(R, "Сохранить", "[role=dialog] button")
        await R.wait_for("document.body.innerText.includes('Учёт заявок')", 10)
        await click(R, "Выпустить ключ")
        await click(R, "Я сохранил ключ")
        await shot(R, "admin-public-api-integration.png")
        await click(R, "События (webhooks)", "button[role=tab]")
        await click(R, "Новый получатель")
        await fill(R, "[role=dialog] input:not([type=checkbox])", "Учёт задач")
        await fill(R, '[role=dialog] input[placeholder*="hooks.example.com"]', "https://hooks.example.org/peregovorka")
        for ev in ("meeting.ended", "document.ready"):
            await R.js(f"[...document.querySelectorAll('[role=dialog] label.check')].find(l=>l.textContent.includes('{ev}'))?.querySelector('input')?.click()")
        await shot(R, "dialog-new-webhook-recipient.png")
        await esc(R)
    if wanted("admin-sip-profile-form"):
        await R.goto("/admin?tab=sip", 3)
        await click(R, "Добавить SIP-профиль")
        for ph, v in (('[placeholder="Asterisk, офис"]', "АТС офиса"), ('input[placeholder="pbx.example.local"]', "pbx.example.org"), ('[placeholder="необязательно"]', "peregovorka"),
                      ('[placeholder="+70001112233"]', "+70000000100"), ('[placeholder="+7, 8, 2"]', "+7, 8"), ('[placeholder="201, 202"]', "200, 201"),
                      ('[placeholder="192.0.2.10, 192.0.2.0/24"]', "192.0.2.10")):
            await fill(R, ph, v)
        await R.js("document.querySelector('[placeholder=\"Asterisk, офис\"]').closest('form,.card').scrollIntoView({block:'start'}); window.scrollBy(0, -16)")
        await shot(R, "admin-sip-profile-form.png")
    if wanted("admin-storage-smb-form"):
        await R.goto("/admin?tab=storages", 3)
        await click(R, "Добавить хранилище")
        await fill(R, 'form.card input[placeholder="Файловый сервер №1"]', "Файловый сервер отдела")
        await fill(R, 'input[aria-labelledby="smb-path-label"]', r"\\fs.example.org\Встречи\Записи")
        await fill(R, 'input[placeholder="CORP"]', "CORP")
        await fill(R, 'input[placeholder="svc-peregovorka"]', "svc-peregovorka")
        await R.js("document.querySelector('form.card.form').scrollIntoView({block:'start'})")
        await shot(R, "admin-storage-smb-form.png", el="form.card.form", pad=8, max_h=700)
    if wanted("profile-page"):
        await B.goto("/profile", 3)
        await shot(B, "profile-page.png")
    if wanted("chat-window"):
        await B.goto("/chats", 3)
        await B.click_btn("Развернуть окно")
        await click(B, "Запуск нового склада", "button.chat-row")
        await asyncio.sleep(1.5)
        await shot(B, "chat-window.png")



# реплики встречи «Архитектура»: (кто — 0 администратор, 1 Алиса, 2 Борис, текст); на этих фразах подставная модель строит протокол и карту разговора
SCRIPT = [(0, "Начнём с сертификатов сервера: срок действия заканчивается в ноябре."), (1, "Нужно заменить сертификаты до конца октября, пока не поздно."),
          (2, "Решили заменить сертификаты сервера до конца октября."), (0, "Кто у нас закажет новые сертификаты у поставщика?"),
          (1, "Закажу сертификаты в понедельник, согласую цену."), (0, "Теперь про бюджет на следующий год, нужны рамки расходов."),
          (2, "Предлагаю оставить расходы на уровне этого года."), (0, "Решили утвердить бюджет на уровне этого года."),
          (1, "Сколько стоит лицензия на мониторинг в следующем году?"), (2, "Пока неизвестно, поставщик обещал прислать цену."),
          (0, "Последний вопрос: доступ подрядчиков к тестовому стенду."), (1, "Подрядчикам нужен доступ только на чтение."),
          (2, "Решили выдать подрядчикам доступ только на чтение на две недели.")]
CHAT = [(1, "Презентацию по сертификатам выложу в папку проекта после встречи."), (2, "Спасибо! Цену по мониторингу пришлю, как только ответит поставщик.")]


async def identity(c):
    return await c.js("(()=>{const me=[...document.querySelectorAll('.st-cell.type-camera')].find(c=>(c.querySelector('.tile-name')?.textContent||'').includes('(вы)'));return me?me.dataset.key.slice(7):null})()")


async def menu_item(c, button, item):
    """Пункт меню кнопки панели (по началу текста): «Ещё» → «Качество видео» и т. п. Меню открывается не сразу после перерисовки панели — до трёх попыток."""
    for _ in range(3):
        await c.click_btn(button)
        await asyncio.sleep(0.8)
        ok = await c.js(f"""(()=>{{const it=[...document.querySelectorAll('[role=menuitem],[role=menuitemradio],[role=menu] button')].find(x=>x.textContent.trim().startsWith({json.dumps(item)})&&x.getClientRects().length);
          if(!it)return false;it.dispatchEvent(new MouseEvent('mouseover',{{bubbles:true}}));it.click();return true}})()""")
        if ok:
            await asyncio.sleep(0.6)
            return
        await away(c)
    raise AssertionError(f"нет пункта «{item}» в меню «{button}»")


async def high_quality(c):
    """На стенде без GPU камера быстро сползает на низкое качество — для снимка выбирается «Высокое» вручную."""
    await menu_item(c, "Ещё", "Качество видео")
    await c.js("[...document.querySelectorAll('[role=menuitem],[role=menuitemradio],[role=menu] button')].filter(x=>/^Высокое/.test(x.textContent.trim())).at(-1)?.click()")
    await asyncio.sleep(0.4)


async def in_meeting(R, B, C, D):
    """Встреча в «Архитектуре»: четверо с камерами, показ экрана на всю сцену, стенограмма и чат; затем окна и меню ведущего (R)."""
    for c in (R, B, C, D):
        await c.click_btn("Камера выкл.")
        await high_quality(c)
    await asyncio.gather(*[c.wait_for("document.querySelectorAll('.st-cell.type-camera video').length>=4", 40) for c in (R, B, C, D)])
    await R.js("window.__title='Сертификаты и бюджет'; window.__bars=[260,380,470,540,600]")
    await R.click_btn("Показать экран")
    await C.wait_for("document.querySelectorAll('.st-cell.type-screen video').length===1", 30)
    me = await identity(R)
    await R.js(f"""(async()=>{{const c=document.querySelector('.st-cell[data-key="'+CSS.escape({json.dumps('screen:' + me)})+'"]');const t=c.firstElementChild;const r=t.getBoundingClientRect();
      t.dispatchEvent(new MouseEvent('contextmenu',{{bubbles:true,cancelable:true,clientX:r.left+20,clientY:r.top+20}}));await new Promise(r=>setTimeout(r,200));
      [...document.querySelectorAll('.ctx-menu .ctx-item')].find(x=>x.textContent.trim()==='Показать всем')?.click()}})()""")
    await C.wait_for("document.querySelector('.st-view')?.dataset.reason==='spotlight'", 10)
    mid = await C.js("fetch('/api/v1/meetings?limit=1').then(r=>r.json()).then(m=>m[0].id)")
    who = [me, await identity(B), await identity(C)]
    for i, (w, text) in enumerate(SCRIPT):
        dev("segment", {"meeting_id": mid, "identity": who[w], "text": text, "offset": i * 3 - len(SCRIPT) * 3})
    await C.wait_for("document.body.innerText.includes('на две недели')", 20)
    for w, text in CHAT:
        c = (R, B, C)[w]
        await fill(c, "textarea[placeholder='Сообщение'], input[placeholder='Сообщение']", text)
        await c.click_btn("Отправить сообщение")
        await asyncio.sleep(0.8)
    await asyncio.sleep(6)                     # камеры поднимаются до высокого качества
    await C.js(HIDE_ASR_NOTE)
    for w, h, name in ((1600, 900, "readme/room.png"), (1280, 800, "room.png")):
        await C.send("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
        await asyncio.sleep(1)
        await C.js(SCROLL_DOWN)
        await shot(C, name, w, h)
    return mid



async def away(c):
    """Закрыть открытое меню нажатием мыши в пустом месте шапки (Escape закрывает не все меню)."""
    for t in ("mousePressed", "mouseReleased"):
        await c.send("Input.dispatchMouseEvent", type=t, x=760, y=78, button="left", clickCount=1)
    await asyncio.sleep(0.5)


async def tab(c, name):
    await click(c, name, "[role=dialog] [role=tab]")


async def leader_windows(R):
    """Окна и меню ведущего во встрече (R — руководитель)."""
    await R.send("Emulation.setDeviceMetricsOverride", width=1280, height=900, deviceScaleFactor=1, mobile=False)
    await R.js(HIDE_ASR_NOTE)
    await R.js(SCROLL_DOWN)
    await R.click_btn("Выбор микрофона, динамиков и камеры")
    await asyncio.sleep(0.8)
    await shot(R, "room-devices.png")
    await R.js("document.querySelector('.dev-pop button[aria-label=\"Закрыть\"]')?.click()")
    await R.click_btn("Ещё")
    await shot(R, "room-more-menu.png")
    await away(R)
    await R.click_btn("Действия с участником Борис Мартынов")
    await shot(R, "room-participant-menu.png")
    await away(R)
    await menu_item(R, "Настройки", "Настройки комнаты")
    await R.wait_for("!!document.querySelector('[role=dialog] [role=tab]')", 10)
    await shot(R, "room-settings.png")
    tabs = await R.js("[...document.querySelectorAll('[role=dialog] [role=tab]')].map(t=>t.textContent.trim())")
    await tab(R, "Автоотправка")
    for name in ("Протокол", "Резюме встречи", "Word (.docx)", "PDF"):
        await R.js(f"[...document.querySelectorAll('[role=dialog] label')].find(l=>l.textContent.trim().startsWith({json.dumps(name)}))?.querySelector('input:not(:checked)')?.click()")
    await fill(R, "[role=dialog] textarea", "partner@example.org")
    await shot(R, "room-settings-autosend.png")
    await tab(R, "Доступ и гости")
    await R.js("[...document.querySelectorAll('[role=dialog] label')].find(l=>l.textContent.includes('Разрешить вход по гостевой ссылке')).querySelector('input:not(:checked)')?.click()")
    await click(R, "Сохранить", "[role=dialog] button")
    await R.wait_for("[...document.querySelectorAll('[role=dialog] button')].some(b=>b.textContent.includes('Отозвать ссылку'))", 10)
    await R.js("(()=>{const f=[...document.querySelectorAll('[role=dialog] fieldset legend')].find(l=>l.textContent.includes('Гостевой доступ')).parentElement;f.id='shot-guest';f.scrollIntoView({block:'center'})})()")
    await shot(R, "room-settings-guest-access.png", el="#shot-guest", pad=12)
    await click(R, "Закрыть", "[role=dialog] button", exact=True)
    return tabs


async def record(R, B, mid):
    """Аудио- и видеозапись из меню «Ещё», несколько секунд. Видео — подставной Egress стенда (MP4 из снимка встречи, LIVE_EGRESS_POSTER),
    звук — «записи распознавания» участников (/__dev/pcm): сервиса распознавания на стенде нет."""
    await menu_item(R, "Ещё", "Видеозапись: выключена")
    await menu_item(R, "Ещё", "Аудиозапись: выключена")
    dev("pcm", {"meeting_id": mid, "identity": await identity(R), "seconds": 12, "freq": 440, "start_offset": -14})
    dev("pcm", {"meeting_id": mid, "identity": await identity(B), "seconds": 8, "freq": 660, "start_offset": -10})
    await asyncio.sleep(6)
    await menu_item(R, "Ещё", "Видеозапись: включена")
    await menu_item(R, "Ещё", "Аудиозапись: включена")
    await asyncio.sleep(2)



async def after_meeting(R, mid):
    """Страница завершённой встречи: протокол (подставная модель), записи и плеер, окно отправки материалов."""
    await R.goto(f"/history/{mid}", 4)
    await click(R, "Сформировать протокол")
    await R.wait_for("!!document.querySelector('[role=dialog] textarea')", 10)
    await shot(R, "dialog-generate-protocol.png")
    await click(R, "Сформировать", "[role=dialog] button", exact=True)
    assert await R.wait_for("!document.querySelector('[role=dialog]')", 20), "окно протокола не закрылось"
    for _ in range(30):                        # видеозапись сводится после завершения встречи
        media = await api(R, "GET", f"/meetings/{mid}/media")
        if all(m["status"] in ("ready", "failed") for m in media["mixes"]) and len(media["mixes"]) >= 2:
            break
        await asyncio.sleep(2)
    assert all(m["status"] == "ready" for m in media["mixes"]), f"записи: {media['mixes']}"
    await R.goto(f"/history/{mid}", 4)        # заново: без плашки «Документ формируется»
    await R.wait_for("document.body.innerText.includes('Материалы встречи (1)')", 30)
    await shot(R, "meeting-page-records.png")
    await click(R, "Смотреть")
    await R.wait_for("(()=>{const v=document.querySelector('video');return !!v&&v.videoWidth>0})()", 20)
    await R.js("document.querySelector('video')?.pause()")
    await shot(R, "meeting-recording-player.png")
    await esc(R)
    await click(R, "Отправить материалы")
    await shot(R, "dialog-send-materials.png")
    await esc(R)


async def knowledge(R):
    """Карта разговора засеянной встречи «ИТ-1 · Планёрка» (48 мин, 14 реплик) и эволюция обсуждений комнаты «Север» (11 встреч с картами)."""
    ms = await api(R, "GET", "/meetings?limit=60")
    mid = next(m["id"] for m in ms if m["room_name"].startswith("ИТ-1") and m["segments"] == 14)
    await R.goto(f"/history/{mid}", 4)
    await click(R, "Карта разговора", "[role=tab], button")
    await click(R, "Сформировать карту")
    assert await R.wait_for("document.body.innerText.includes('Скачать HTML')", 60), "карта не построилась"
    await asyncio.sleep(3)
    await R.js("[...document.querySelectorAll('[role=tab],button')].find(b=>b.textContent.trim().startsWith('Карта разговора')).scrollIntoView({block:'start'})")
    await shot(R, "conversation-map.png", 1280, 1000)
    await R.goto(f"/history/rooms/{await room_id(R, 'north')}", 4)
    await click(R, "Всё время", "button", exact=True)
    await click(R, "Обновить", "button", exact=True)
    assert await R.wait_for("/Учтено встреч: [1-9]/.test(document.body.innerText)", 90), "память комнаты не собралась"
    await click(R, "Темы", "[role=tab],button", exact=True)
    # тема, к которой возвращались чаще всего: так видна история по нескольким встречам
    await R.js("""(()=>{const it=[...document.querySelectorAll('main li, main [role=option]')].filter(x=>x.offsetParent&&/\\d+ встр\\./.test(x.textContent));
      it.sort((a,b)=>parseInt(b.textContent.match(/(\\d+) встр\\./)[1])-parseInt(a.textContent.match(/(\\d+) встр\\./)[1]));(it[0]?.querySelector('button')||it[0])?.click()})()""")
    await asyncio.sleep(1.5)
    await shot(R, "room-memory.png", 1280, 1000)



async def broadcast(R, V):
    """Комната трансляции «Итоги квартала»: подготовка, эфир, вопросы зрителя (V — браузер без входа) и страница зрителя."""
    rid = await room_id(R, "itogi")
    await R.goto("/rooms/itogi?as=speaker", 2.5)
    assert await R.join(navigate=False), "ведущий не вошёл в комнату трансляции"
    for _ in range(3):                                   # сразу после входа кнопка ещё не отвечает
        await R.click_btn("Камера выкл.")
        if await R.wait_for("[...document.querySelectorAll('button')].some(b=>b.getAttribute('aria-label')==='Камера')", 5):
            break
    await R.wait_for("[...document.querySelectorAll('.rec-badge')].some(b=>b.textContent.includes('ПОДГОТОВКА'))", 20)
    await R.js(HIDE_ASR_NOTE)
    # окно шире вики: при 1280 название и «Выйти в эфир» переносятся; левые 1280 пикселей шапки — то, что нужно
    await shot(R, "broadcast-room-header.png", 1600, 900, clip={"x": 0, "y": 0, "width": 1280, "height": 130})
    await menu_item(R, "Настройки", "Настройки комнаты")
    await R.wait_for("!!document.querySelector('[role=dialog] [role=tab]')", 10)
    await tab(R, "Трансляция")
    await shot(R, "room-settings-broadcast.png")
    await click(R, "Закрыть", "[role=dialog] button", exact=True)
    await click(R, "Выйти в эфир")
    st = None
    for _ in range(30):
        st = await api(R, "GET", f"/rooms/{rid}/live")
        if st["state"]["live"] and st["state"]["hls_ready"]:
            break
        await asyncio.sleep(2)
    view = next(b["view_path"] for b in st["broadcasts"] if b["status"] in ("starting", "live"))
    await V.send("Network.clearBrowserCookies")
    await V.goto(view, 3)
    await fill(V, "form[aria-label='Представьтесь'] input:not([type=checkbox])", "Ольга Новикова")
    await click(V, "Смотреть", "form[aria-label='Представьтесь'] button")
    assert await V.wait_for("(()=>{const v=document.querySelector('video[aria-label=\"Прямой эфир\"]');return !!v&&v.videoWidth>0})()", 60), "у зрителя не пошёл эфир"
    for i, q in enumerate(("Когда откроется новый склад и кто будет за него отвечать?", "Будут ли запись и протокол этого эфира?")):
        if i:
            await asyncio.sleep(11)            # не чаще одного вопроса в 10 секунд от зрителя
        await fill(V, "#live-q-text", q)
        await click(V, "Отправить", ".live-q-form button")
    await V.wait_for("document.querySelectorAll('.live-side li').length>=2", 15)
    await click(R, "Вопросы", "[role=tab]")          # «Вопросы» и счётчик новых
    await R.wait_for("document.body.innerText.includes('Будут ли запись')", 15)
    await click(R, "Ответил", "button")
    await R.js("document.querySelector('.alert[role=status] button')?.click()")     # уведомление «Началась прямая трансляция»
    await asyncio.sleep(1)
    await shot(R, "broadcast-questions-panel.png")
    await asyncio.sleep(2)
    await V.js("document.querySelector('video')?.play()")
    await shot(V, "viewer-page.png", 1280, 800)
    await click(R, "Завершить эфир")
    await click(R, "Да, завершить эфир", "[role=dialog] button")
    assert await R.wait_for("!document.querySelector('.onair-stop')", 20), "эфир не завершился"


async def login_page(R):
    await R.js("(async()=>{const me=await (await fetch('/api/v1/auth/me')).json();await fetch('/api/v1/auth/logout',{method:'POST',headers:{'X-CSRF-Token':me.csrf_token}})})()")
    await R.goto("/login", 3)
    await shot(R, "login-form.png", 1280, 760)


async def main():
    if not ONLY:
        prep()
    R, B = client("R", "root", "root-pass", 9661, "a"), client("B", "alice", "alice-pass", 9662, "b")
    C, D = client("C", "bob", "bob-pass", 9663, "c"), client("D", "dave", "dave-pass", 9664, "d")
    V = client("V", "dave", "dave-pass", 9665, "d")          # зритель эфира: cookies сбрасываются перед страницей эфира
    S.ROOM = "/rooms/arch"
    try:
        for c in (R, B, C, D, V):
            await c.start()
        await pages(R, B)
        # трое уже во встрече: на главной у «Архитектуры» — «Идёт встреча», у входящего администратора — число участников на экране проверки
        for c in (B, C, D):
            assert await c.join(), c.label
        await R.goto("/", 3)
        await R.wait_for("document.querySelectorAll('.rc').length>=3", 20)
        await asyncio.sleep(2)
        await shot(R, "rooms-page.png", 1366, 768)
        await shot(R, "rooms.png", 1280, 800)
        await shot(R, "readme/rooms.png", 1600, 900)
        await R.goto(S.ROOM, 2)
        await R.wait_for("!!document.querySelector('.pj-actions .btn.primary')", 30)
        await R.js("[...document.querySelectorAll('.precheck button')].filter(b=>/Разрешить доступ|Проверить микрофон|Проверить камеру/.test(b.textContent)).forEach(b=>b.click())")
        await asyncio.sleep(3)
        await shot(R, "prejoin-check.png")
        assert await R.join(navigate=False), "R"
        mid = await in_meeting(R, B, C, D)
        await leader_windows(R)
        await record(R, B, mid)
        await api(R, "POST", f"/meetings/{mid}/end")
        await after_meeting(R, mid)
        await knowledge(R)
        await broadcast(R, V)
        await login_page(R)
    finally:
        for c in (R, B, C, D, V):
            await c.close()


if __name__ == "__main__":
    asyncio.run(main())
