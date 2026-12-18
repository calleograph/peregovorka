"""Лаборатория чёткости показа экрана (см. README.md): что реально уходит от показывающего и что видит зритель.

Показывающий (Алиса) отдаёт вместо экрана холст 1920×1080 с мелким текстом в духе учётной программы (почти статичный: раз в секунду
меняются часы и курсор). Каждые 5 с печатаются: исходящий кадр, частота, цель битрейта, причина ограничения кодировщика, реализация кодировщика,
масштаб и потолки отправителя, подсказка содержимого дорожки; у зрителя (Боба) — принятый кадр и подпись на сцене.

Переменные: SCR_SCROLL=1 — таблица прокручивается (экран меняется каждый кадр), SCR_PROFILE — профиль показа у показывающего (sharp, balanced, motion, eco; по умолчанию — заданный администратором), SCR_CPU — квота процессора браузера показывающего (например, 60% — systemd-run --user --scope -p CPUQuota=60%), SCR_SECONDS — длительность (90), SCR_RESTART_LK=<контейнер> — перезапустить LiveKit на 20-й секунде.
Итог: JSON в SMOKE_OUT/screen-quality-<метка>.json, строка «ИТОГО» — минимальная ширина кадра у зрителя после разгона.
"""
import asyncio, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_room as S

S.ROOM = "/rooms/support"
S.INIT += (r"""
navigator.mediaDevices.getDisplayMedia = async function () {
  const W = 1920, H = 1080, c = document.createElement('canvas'); c.width = W; c.height = H; const g = c.getContext('2d');
  const scroll = __SCROLL__; let off = 0;
  const draw = () => {
    g.fillStyle = '#fff'; g.fillRect(0, 0, W, H);
    g.fillStyle = '#f6e7a1'; g.fillRect(0, 0, 230, H);                       // левое меню разделов
    g.font = '11px sans-serif'; g.fillStyle = '#333';
    for (let i = 0; i < 40; i++) g.fillText('Раздел учёта ' + i + ' · Справочники', 12, 40 + i * 24);
    for (let r = 0; r < 60; r++) for (let k = 0; k < 9; k++) {            // таблица «оборотно-сальдовой» мелким шрифтом
      g.fillStyle = r % 2 ? '#fafafa' : '#fff'; g.fillRect(240 + k * 185, 60 + ((r * 16 + off) % 960), 185, 16);
      g.fillStyle = '#222'; g.fillText((k === 0 ? 'Номенклатура ' : '') + (r * 7919 + k * 104729) % 100000 + ',' + (r + k) % 100, 244 + k * 185, 72 + ((r * 16 + off) % 960));
    }
  };
  draw(); if (scroll) setInterval(() => { off += 16; draw(); }, 66);     // прокрутка таблицы: экран меняется каждый кадр
  let n = 0;
  setInterval(() => {                                                    // часы и курсор: картинка почти статична, как экран с документом
    g.fillStyle = '#1f2a44'; g.fillRect(0, H - 40, W, 40); g.fillStyle = '#fff'; g.font = '13px sans-serif'; g.fillText('16:' + String(n % 60).padStart(2, '0'), W - 70, H - 15);
    g.fillStyle = '#000'; g.fillRect(600 + (n % 40) * 20, 500, 2, 14); n++;
  }, 1000);
  const s = c.captureStream(15); window.__scr = s.getVideoTracks()[0]; return s;
};
""").replace("__SCROLL__", "true" if os.environ.get("SCR_SCROLL") else "false")
OUT_STATS = r"""(async () => {
  const t = window.__scr; if (!t) return null;
  let o = null, enc = null, dp = null;
  for (const pc of window.__pcs) {
    for (const sd of pc.getSenders()) if (sd.track === t) { const p = sd.getParameters(); enc = p.encodings; dp = p.degradationPreference;
      const st = await sd.getStats(); st.forEach(r => { if (r.type === 'outbound-rtp' && (!o || (r.frameWidth || 0) > (o.frameWidth || 0))) o = r; }); }
  }
  if (!o) return {hint: t.contentHint};
  return {w: o.frameWidth, h: o.frameHeight, fps: o.framesPerSecond, target: Math.round((o.targetBitrate || 0) / 1000), limit: o.qualityLimitationReason,
          durations: o.qualityLimitationDurations, impl: o.encoderImplementation, mode: o.scalabilityMode, codec: o.codecId, hint: t.contentHint, dp,
          enc: (enc || []).map(e => ({scale: e.scaleResolutionDownBy, br: e.maxBitrate, fps: e.maxFramerate, sm: e.scalabilityMode, active: e.active}))};
})()"""
IN_STATS = r"""(async () => {
  let best = null;
  for (const pc of window.__pcs) { try { (await pc.getStats()).forEach(r => { if (r.type === 'inbound-rtp' && r.kind === 'video' && (!best || (r.frameWidth || 0) > (best.frameWidth || 0))) best = r; }); } catch (e) {} }
  return {w: best && best.frameWidth, h: best && best.frameHeight, fps: best && best.framesPerSecond, label: document.querySelector('.sb-size')?.textContent || ''};
})()"""


async def main():
    secs = int(os.environ.get("SCR_SECONDS", "90")); cpu = os.environ.get("SCR_CPU", "")
    tag = os.environ.get("SCR_TAG") or (("scroll-" if os.environ.get("SCR_SCROLL") else "") + os.environ.get("SCR_PROFILE", "") + ("cpu" + cpu.rstrip("%") if cpu else "free"))
    edge = S.EDGE
    A = S.Client("alice", "alice", "alice-pass", 9531)
    B = S.Client("bob", "bob", "bob-pass", 9532)
    rows = []
    try:
        if cpu:
            wrap = os.path.join(S.OUT, "cpu-browser.sh")
            open(wrap, "w").write(f"#!/bin/sh\nexec systemd-run --user --scope --quiet -p CPUQuota={cpu} '{edge}' \"$@\"\n"); os.chmod(wrap, 0o755)
            S.EDGE = wrap
        await A.start(); S.EDGE = edge
        if os.environ.get("SCR_PROFILE"): await A.js(f"localStorage.setItem('pg:screen:profile', '{os.environ['SCR_PROFILE']}')")
        await B.start()
        for c in (A, B): S.check(f"{c.label}: вошёл", await c.join())
        await asyncio.gather(*[c.wait_for("document.querySelectorAll('.tile').length>=2", 40) for c in (A, B)])
        S.check("Алиса: показ экрана начат", await A.click_btn("Показать экран"))
        S.check("Боб: видит показ", await B.wait_for("!!document.querySelector('.screen-stage video')", 25))
        t0 = time.time()
        restarted = False
        while time.time() - t0 < secs:
            await asyncio.sleep(5)
            if os.environ.get("SCR_RESTART_LK") and not restarted and time.time() - t0 > 20:      # полный обрыв: LiveKit перезапускается, SDK заново публикует дорожки
                restarted = True; print("--- перезапуск LiveKit", flush=True)
                subprocess.run(["docker", "restart", os.environ["SCR_RESTART_LK"]], check=False, capture_output=True)
            o, i = await A.js(OUT_STATS), (await B.js(IN_STATS)) or {}
            rows.append({"t": round(time.time() - t0), "out": o, "in": i})
            print(f"{rows[-1]['t']:>3}s  уходит {o and o.get('w')}×{o and o.get('h')} {o and round(o.get('fps') or 0)}к/с цель {o and o.get('target')} огр={o and o.get('limit')} "
                  f"hint={o and o.get('hint')} dp={o and o.get('dp')} enc={o and o.get('enc')} impl={o and o.get('impl')}  | у зрителя {i.get('w')}×{i.get('h')} «{i.get('label', '')}»", flush=True)
        await A.shot(f"screen-quality-{tag}"); await B.shot(f"screen-quality-{tag}")
        late = [r["in"].get("w") or 0 for r in rows if r["t"] >= 20]
        print("errs:", (await A.state())["errs"][:3], (await B.state())["errs"][:3])
        print(f"ИТОГО [{tag}]: минимальная ширина у зрителя после 20 с — {min(late) if late else None}")
    finally:
        json.dump(rows, open(os.path.join(S.OUT, f"screen-quality-{tag}.json"), "w"), ensure_ascii=False, indent=1)
        for c in (A, B): await c.close()
asyncio.run(main())
