// Встроенная мини-игра «Кристаллики» (служебный модуль): окно, графика, эффекты, звук, ввод. Логика — в engine.js.
// Всё живёт в Shadow DOM плавающего окна; при закрытии освобождаются обработчики, анимации, аудио и холсты.
import { CrystalsEngine } from './engine.js';
import cutsUrl from './art/cuts.webp';
import marbleUrl from './art/marble.webp';
import bonusUrl from './art/bonus-atlas.webp';
import storyUrl from './art/story-atlas.webp';
import valleyUrl from './art/valley.webp';
import chimesUrl from './art/chimes.mp3';
import impactsUrl from './art/impacts.mp3';
import reverieUrl from './art/reverie.webm';
import moonlightUrl from './art/moonlight.webm';
import sleepUrl from './art/sleep.webm';

const game = (function () {
  'use strict';
  const ENG = CrystalsEngine, CFG = ENG.CONFIG, NN = CFG.size, T = CFG.timing;
  const FF = 'Manrope, "Segoe UI", "DejaVu Sans", system-ui, sans-serif';
  // Логические размеры (в «u»): всё окно масштабируется одним множителем u.
  const W0 = 440, WIN_H = 558, WIN_BY = 70, BAR = 44, TAP = 44, BX = 16, BS = 408, CS = BS / NN, SPR = 1.5;
  // Высота сцены и место поля зависят от раскладки: плавающее окно, вертикальный или горизонтальный экран.
  let H0 = WIN_H, BY = WIN_BY;
  const MIN_U = 0.8, MAX_U = 1.8;

  const store = {
    get(k, d) { try { const v = localStorage.getItem('crystals.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('crystals.' + k, JSON.stringify(v)); } catch (e) { /* приватный режим — живём без сохранения */ } },
  };

  const PAL = [
    { name: 'красных', base: '#ee1d43', light: '#ff9aa8', dark: '#6e0018', glow: '#ff3d5e' },
    { name: 'синих', base: '#2178ff', light: '#a6d4ff', dark: '#0a2580', glow: '#4a90ff' },
    { name: 'зелёных', base: '#1fcf55', light: '#aaffc0', dark: '#035a25', glow: '#3cf079' },
    { name: 'золотых', base: '#ffc61f', light: '#fff7b8', dark: '#9a4f00', glow: '#ffd84a' },
    { name: 'фиолетовых', base: '#a540ff', light: '#e8c2ff', dark: '#41088a', glow: '#c06bff' },
    { name: 'голубых', base: '#19dcf2', light: '#c8fdff', dark: '#035e73', glow: '#56f3ff' },
  ];
  // Индексы цветов частиц: 0–5 кристаллы, 6 белый, 7 золото, 8 лёд, 9 камень, 10 металл
  const EXTRA = ['#ffffff', '#ffd24a', '#bfeaff', '#9b86c9', '#d7dbe8'];
  const colorOf = (k) => (k < 6 ? PAL[k].glow : EXTRA[k - 6]);
  const lightOf = (k) => (k < 6 ? PAL[k].light : EXTRA[k - 6]);

  const hexRgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  const mix = (a, b, t) => { const A = hexRgb(a), B = hexRgb(b); return 'rgb(' + A.map((v, i) => Math.round(v + (B[i] - v) * t)).join(',') + ')'; };
  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
  const easeOut = (p) => 1 - (1 - p) * (1 - p) * (1 - p);
  const easeInOut = (p) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);
  const fmt = (n) => Math.round(n).toLocaleString('ru-RU');
  const rnd = (a, b) => a + Math.random() * (b - a);
  const rc = (i) => [(i / NN) | 0, i % NN];
  const cellX = (c) => BX + (c + 0.5) * CS, cellY = (r) => BY + (r + 0.5) * CS;

  // ---------- Формы огранки: у каждого цвета своя ----------
  const circ = (n, r, off) => Array.from({ length: n }, (_, k) => [Math.cos(off + k * 2 * Math.PI / n) * r, Math.sin(off + k * 2 * Math.PI / n) * r]);
  function cutTri() {
    const P = circ(3, 1.04, -Math.PI / 2).map(([x, y]) => [x, y + 0.16]), out = [];
    const lerp = (p, q, t) => [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t];
    for (let k = 0; k < 3; k++) { const a = P[k], b = P[(k + 1) % 3], c = P[(k + 2) % 3]; out.push(lerp(a, c, 0.14), lerp(a, b, 0.14)); }
    return out;
  }
  const SHAPES = [
    [[-0.9, -0.36], [-0.52, -0.84], [0.52, -0.84], [0.9, -0.36], [0, 0.92]], // красный — щит
    circ(12, 0.9, Math.PI / 12), // синий — круглый бриллиант
    [[-0.46, -0.86], [0.46, -0.86], [0.8, -0.52], [0.8, 0.52], [0.46, 0.86], [-0.46, 0.86], [-0.8, 0.52], [-0.8, -0.52]], // зелёный — изумруд
    circ(6, 0.95, -Math.PI / 2), // золотой — шестигранник
    cutTri(), // фиолетовый — триллион
    [[0, -0.98], [0.76, 0], [0, 0.98], [-0.76, 0]], // голубой — ромб
  ];
  const TABLE_K = [0.5, 0.56, 0.56, 0.52, 0.42, 0.4];
  // Глава: две тёмные клетки поля, рамка и поворот оттенка неба. Последняя строка — пещеры и испытание дня.
  const THEMES = [
    ['#33294a', '#291f3f', '#6d5688', 62], ['#1f3550', '#182a44', '#4e7596', -14],
    ['#2a2f52', '#212544', '#5b639a', 14], ['#2d2f3d', '#242632', '#666a80', 34],
    ['#33244c', '#291b40', '#6c4d92', 48], ['#173a42', '#112e37', '#3f7f86', -46],
    ['#2c2448', '#21193a', '#7a4fa6', 78], ['#40282f', '#331e27', '#94614f', 132],
    ['#243249', '#1a2537', '#54647c', 0],
  ];

  // ---------- Иконки интерфейса ----------
  const ICON = {
    gem: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 2 8 5v10l-8 5-8-5V7Z" fill="#578b9a"/><path d="m12 2 8 5-8 3-8-3Z" fill="#c3f1e4"/><path d="M12 10v12l8-5V7Z" fill="#355b73"/><path d="m12 2 8 5v10l-8 5-8-5V7Z" fill="none" stroke="#a6dbd7" stroke-linejoin="round"/></svg>',
    sndOff: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 4V5L7 9H3z" fill="currentColor"/><path d="M16 9.5l5 5M21 9.5l-5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    sndOn: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 4V5L7 9H3z" fill="currentColor"/><path d="M15.5 8.8a4.5 4.5 0 0 1 0 6.4M18.3 6a8.4 8.4 0 0 1 0 12" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/></svg>',
    min: '<svg viewBox="0 0 24 24"><path d="M6 12h12" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/></svg>',
    close: '<svg viewBox="0 0 24 24"><path d="M6.5 6.5l11 11M17.5 6.5l-11 11" stroke="currentColor" stroke-width="2.8" stroke-linecap="round"/></svg>',
    play: '<svg viewBox="0 0 24 24"><path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.4-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5z" fill="currentColor"/></svg>',
    trophy: '<svg viewBox="0 0 24 24"><path d="M7 3h10v5a5 5 0 0 1-10 0z" fill="currentColor"/><path d="M7 5H4v1.5A3.5 3.5 0 0 0 7.5 10M17 5h3v1.5a3.5 3.5 0 0 1-3.5 3.5" stroke="currentColor" stroke-width="1.8" fill="none"/><path d="M10.5 12.5h3l.5 4h-4z M7.5 18h9a1 1 0 0 1 1 1v2h-11v-2a1 1 0 0 1 1-1z" fill="currentColor"/></svg>',
    gear: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6h14M5 12h14M5 18h14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><path d="M9 4v4m6 2v4m-5 2v4" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/></svg>',
    full: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path class="o" d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/><path class="i" d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/></svg>',
    lock: '<svg viewBox="0 0 24 24"><path d="M7 10V7.5a5 5 0 0 1 10 0V10" fill="none" stroke="currentColor" stroke-width="2.4"/><rect x="5" y="10" width="14" height="10" rx="2.4" fill="currentColor"/></svg>',
    map: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M9 4 3.5 6.5v13L9 17l6 2.5 5.5-2.5V4L15 6.5zM9 4v13M15 6.5v13"/></svg>',
    day: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/><path d="m12 11.6 1 2 2.2.3-1.6 1.5.4 2.2-2-1-2 1 .4-2.2-1.6-1.5 2.2-.3z" fill="currentColor" stroke-width=".6"/></svg>',
    help: '<svg viewBox="0 0 24 24"><path d="M8.6 8.8a3.5 3.5 0 1 1 5 3.2c-1 .5-1.6 1.2-1.6 2.3v.6" stroke="currentColor" stroke-width="2.8" fill="none" stroke-linecap="round"/><circle cx="12" cy="19.2" r="1.8" fill="currentColor"/></svg>',
    replay: '<svg viewBox="0 0 24 24"><path d="M5.6 9.2A7 7 0 1 1 5 13.5" stroke="currentColor" stroke-width="2.8" fill="none" stroke-linecap="round"/><path d="M3.5 4.5v6h6z" fill="currentColor"/></svg>',
    toHome: '<svg viewBox="0 0 24 24"><path d="M3 11.2L12 3.8l9 7.4V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" fill="currentColor"/></svg>',
    back: '<svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7" stroke="currentColor" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    star: (cls) => `<svg class="${cls}" viewBox="0 0 100 100"><path d="M50 5l12.6 30 32.4 2.7-24.6 21.2 7.5 31.6L50 73.6 22.1 90.5l7.5-31.6L5 37.7l32.4-2.7z" class="sf" stroke-width="5" stroke-linejoin="round"/><path d="M50 16l8 19 18 2-11 7" class="sh" fill="none" stroke-width="5" stroke-linecap="round"/></svg>`,
  };

  // ---------- Стили окна (единицы «u» превращаются в calc(var(--u) * N)) ----------
  const CSS = `
  :host { all: initial; }
  * { box-sizing: border-box; }
  .win {
    --ff: ${FF};
    --display: Unbounded, Manrope, system-ui, sans-serif;
    --ink: #f5f0e4;
    --muted: #b1bdc8;
    --ground: #111726;
    --chrome: #151e2b;
    --surface: #1b2636;
    --raised: #25354a;
    --line: #3e4b60;
    --gold: #f3cc87;
    --mint: #a8edcf;
    --focus: #ffe0a2;
    --edge: 16u;
    --gap: 8u;
    --radius: 12u;
    --bar: max(${TAP}px, ${BAR}u);
    --settle: cubic-bezier(.2,.85,.28,1);
    position: fixed; z-index: 1250; left: 0; top: 0; width: ${W0}u; height: calc(${WIN_H}u + var(--bar));
    transform: translate3d(var(--x, 0px), var(--y, 0px), 0);
    overflow: hidden; border-radius: 16u; background: var(--ground); color: var(--ink);
    color-scheme: dark; font: 500 15u/1.4 var(--ff); font-variant-numeric: tabular-nums;
    box-shadow: 0 0 0 1px #475367, 0 12u 24u #09101d36, 0 26u 70u #09101d5c;
    user-select: none; -webkit-user-select: none; -webkit-tap-highlight-color: transparent;
    -webkit-text-size-adjust: 100%; text-size-adjust: 100%; outline: none;
  }
  .win.min { height: var(--bar); }
  .win.min .body, .win.min .grip { display: none; }
  .bar {
    display: flex; align-items: center; gap: 4u; height: var(--bar); padding: 0 4u 0 12u;
    background: var(--chrome); border-bottom: 1px solid var(--line); cursor: grab; touch-action: none;
  }
  .bar.drag { cursor: grabbing; }
  .ico { width: 19u; height: 19u; flex: none; }
  .ico svg { width: 100%; height: 100%; display: block; }
  .ttl { flex: 1; padding-left: 4u; font-size: max(12px, 14u); font-weight: 700; white-space: nowrap; }
  button { font: inherit; }
  button:focus-visible, input:focus-visible, .scroll:focus-visible, canvas.main:focus-visible {
    outline: 2px solid var(--focus); outline-offset: -3px;
  }
  button:active:not([aria-disabled="true"]) { transform: translateY(1u); }
  .tb, .back, .hb {
    flex: none; display: grid; place-items: center; padding: 0; cursor: pointer;
    color: var(--muted); border: 1px solid transparent; border-radius: 7u; background: transparent;
    transition: background-color .15s, color .15s, border-color .15s;
  }
  .tb { width: max(${TAP}px, 44u); height: var(--bar); }
  .tb svg, .back svg, .hb svg { width: 19u; height: 19u; }
  .tb.snd.on { color: var(--mint); }
  .tb.cls { margin-left: 2u; color: #f1b4b2; }
  .body { position: absolute; inset: var(--bar) 0 0; overflow: hidden; background: var(--ground); }
  .stage { position: absolute; left: var(--sx, 0px); top: 0; width: ${W0}u; height: var(--h0); }
  .probe { position: absolute; visibility: hidden; pointer-events: none;
    inset: env(safe-area-inset-top, 0px) env(safe-area-inset-right, 0px) env(safe-area-inset-bottom, 0px) env(safe-area-inset-left, 0px); }
  canvas.main { position: absolute; inset: 0; width: 100%; height: 100%; display: block; touch-action: none; }
  canvas.main.pixel { image-rendering: pixelated; }
  .grip {
    position: absolute; right: 0; bottom: 0; z-index: 5; width: 18u; height: 18u; cursor: nwse-resize; touch-action: none;
    background: linear-gradient(135deg, transparent 51%, #8292a7 51% 56%, transparent 56% 68%, #8292a7 68% 73%, transparent 73%);
  }
  .scr {
    position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; z-index: 1;
    transition: opacity .22s var(--settle), transform .22s var(--settle), visibility 0s;
  }
  .scr:not(.game) { --u: var(--mu); left: 50%; right: auto; width: ${W0}u; margin-left: -${W0 / 2}u; }
  .scr.off { opacity: 0; transform: translateY(5u); visibility: hidden; pointer-events: none;
    transition: opacity .16s, transform .16s, visibility 0s .16s; }
  .game { pointer-events: none; }
  .game .hb, .game .card { pointer-events: auto; }

  /* Старт */
  .title {
    margin: 190u 0 0; color: var(--ink); text-align: center;
    font: 800 37u/1.15 Unbounded, system-ui, sans-serif; letter-spacing: -.014em; text-shadow: 0 3u 18u #05091d;
  }
  .sub { margin: 9u var(--edge) 0; font-size: max(12px, 15u); color: var(--muted); text-align: center; text-wrap: balance; }
  .btn, .cgo {
    position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 9u;
    flex: none; min-height: max(${TAP}px, 48u); padding: 0 24u; border: 1px solid #c3ffe3; border-radius: var(--radius);
    background: linear-gradient(162deg, #bbf5d9, #83dcb8); color: #102e28; cursor: pointer;
    font-size: max(13px, 17u); font-weight: 800;
    box-shadow: inset 0 1px #ffffff70, 0 3u 0 #39725e, 0 5u 14u #050b1a59;
    transition: transform .18s var(--settle), filter .16s, box-shadow .16s;
  }
  .btn svg { width: 18u; height: 18u; }
  .btn:focus-visible, .cgo:focus-visible { outline-offset: 3px; }
  .btn:active, .cgo:active { box-shadow: inset 0 1px #ffffff70, 0 1u 0 #39725e; }
  .play { margin-top: 18u; min-width: 260u; min-height: max(${TAP}px, 54u); }
  .play::after {
    content: ''; position: absolute; inset: 1px; border-radius: inherit; pointer-events: none;
    background: linear-gradient(112deg, transparent 25%, #fff8 49%, transparent 74%) 140% 0 / 30% 100% no-repeat;
    opacity: 0; transition: background-position .45s var(--settle), opacity .18s;
  }
  .best { margin-top: 14u; display: flex; align-items: center; gap: 8u; color: var(--muted); font-size: max(12px, 13u); }
  .best svg { width: 17u; height: 17u; color: var(--gold); }
  .best b { margin-left: 3u; color: var(--gold); font-size: 15u; }
  .row3 {
    margin: auto var(--edge) 24u; align-self: stretch; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
    border-top: 1px solid var(--line); padding-top: 12u; gap: 4u;
  }
  .rb {
    display: inline-flex; justify-content: center; align-items: center; gap: 4u; min-height: max(${TAP}px, 46u); padding: 0 4u;
    border: 1px solid transparent; border-radius: 8u; background: transparent; color: var(--ink);
    font-size: max(12px, 13u); font-weight: 650; cursor: pointer; white-space: nowrap;
    transition: background-color .16s, border-color .16s, color .16s;
  }
  .rb svg { width: 18u; height: 18u; flex: none; color: var(--gold); }

  .ways { align-self: stretch; margin: 12u 34u 0; display: grid; grid-template-columns: 1fr 1fr; gap: 9u; }
  .way {
    display: grid; grid-template-columns: 25u 1fr; column-gap: 8u; align-items: center; min-height: max(${TAP}px, 58u); padding: 7u 10u; text-align: left;
    color: var(--ink); background: #1b2636d9; border: 1px solid var(--line); border-radius: var(--radius); cursor: pointer;
    transition: background-color .16s, border-color .16s;
  }
  .way svg { grid-row: 1 / 3; width: 24u; height: 24u; color: var(--gold); }
  .way b { align-self: end; font-size: max(12px, 14.5u); font-weight: 750; line-height: 1.2; }
  .way small { align-self: start; font-size: max(10px, 11.5u); line-height: 1.25; color: var(--muted); }
  .way.done { border-color: #54846e; }
  .beststars { color: var(--gold); font-weight: 750; }
  .beststars:empty { display: none; }

  /* Поле и цели */
  .hud {
    position: absolute; inset: 9u var(--edge) auto; height: 50u; display: grid;
    grid-template-columns: 82u minmax(0, 1fr) 82u; align-items: stretch; gap: 12u;
  }
  .badge {
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1u;
    border-radius: 9u; background: var(--surface); border: 1px solid var(--line); line-height: 1.08;
  }
  .badge small { font-size: max(11px, 12u); font-weight: 600; color: var(--muted); }
  .badge b { font-size: 23u; font-weight: 750; color: var(--ink); }
  .moves { background: #22342f; border-color: #456658; }
  .moves b { color: var(--mint); }
  .moves.low { background: #39252d; border-color: #84585e; }
  .moves.low b { color: #ffb5b3; }
  .mid { min-width: 0; display: grid; align-content: center; gap: 6u; }
  .score { text-align: center; font-size: 13u; color: var(--muted); white-space: nowrap; }
  .score b { margin-left: 3u; font-size: 18u; font-weight: 750; color: var(--gold); }
  .prog { position: relative; height: 7u; margin: 0 8u; border-radius: 4u; background: #273447; }
  .prog > i { position: absolute; inset: 0 auto 0 0; width: 0; max-width: 100%; border-radius: inherit; background: var(--gold); transition: width .28s var(--settle); }
  .prog .ps { position: absolute; top: 50%; width: 17u; height: 17u; transform: translate(-50%, -50%); }
  .prog .ps .sf { fill: #566478; stroke: #162233; }
  .prog .ps .sh { stroke: transparent; }
  .prog .ps.on .sf { fill: var(--gold); stroke: #977341; }
  .prog .ps.on .sh { stroke: #fff3d0; }
  .status { position: absolute; inset: auto 20u 2u var(--edge); height: max(${TAP}px, 48u); display: flex; align-items: center; gap: 4u; }
  .tools { flex: none; display: flex; gap: 2u; }
  .goal em, .lore { display: none; }
  .hammer { position: relative; }
  .hb[hidden] { display: none; }
  .hammer img { width: 30u; height: 30u; }
  .hammer i { position: absolute; right: 1u; bottom: 2u; min-width: 16u; padding: 0 3u; border-radius: 8u; background: var(--mint); color: #102e28; font: 800 max(10px, 11.5u)/16u var(--ff); text-align: center; }
  .hammer.none img { opacity: .4; filter: grayscale(1); }
  .hammer.none i { background: #57657a; color: #fff; }
  .hb.aim { background: #29473d; border-color: var(--mint); box-shadow: 0 0 0 2px #a8edcf66; }
  canvas.main.aim { cursor: crosshair; }
  .fly { position: absolute; left: 0; top: 0; z-index: 6; width: 34u; height: 34u; pointer-events: none; will-change: transform; }
  .game[inert] .hb { opacity: .5; }
  .brief {
    background: linear-gradient(140deg, #20354a, #101c30 72%); color: #f4f9ff;
    border-radius: 14u; border: 1px solid #7998af96; padding: max(8px,14u);
    text-align: left; box-shadow: inset 0 1px #ffffff18;
    font-size: max(12px,14u); line-height: 1.3; font-variant-numeric: tabular-nums;
  }
  .brief.pop { position: absolute; z-index: 5; right: 0; bottom: 100%; width: min(100%, max(255px,300u));
    pointer-events: auto; box-shadow: 0 8u 32u #050b1aab; }
  .brief strong { display: block; color: #ffda8b; margin-bottom: max(4px,6u); }
  .objective { display: flex; gap: max(4px,7u); align-items: center; padding: max(3px,5u) 0; }
  .objective + .objective { border-top: 1px solid #d5faff1c; }
  .objective img { width: max(16px,23u); height: max(16px,23u); }
  .objective b { margin-left: auto; white-space: nowrap; color: #a4f5d2; }
  .game [data-go="help"] svg { width: max(17px,22u); height: max(17px,22u); }
  .game [data-go="help"] { color: #b6e3ff; border: 1px solid #8ccff43d; background: #75c4f513; border-radius: 50%; }
  .game [data-go="help"]:hover { background: #75c4f52c; }
  .curtain { flex: 1; font-weight: 750; color: var(--gold); font-variant-numeric: tabular-nums; font-size: max(11px,15u); }
  .curtain i { display: block; background: #ffffff20; margin-top: 4u; height: max(2px,4u); border-radius: 3px; overflow: hidden; }
  .curtain i::after { content: ''; display: block; height: 100%; width: var(--progress); background: linear-gradient(90deg, #84f5dc, #ffe19d); }
  .finishing :is(.lbl,.goals,.advice,.lore) { display:none !important; }
  .status .lbl { font-size: max(11px, 12u); font-weight: 700; color: var(--muted); }
  .goals { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 2u 4u; }
  .goal {
    display: inline-flex; align-items: center; gap: 2u; min-height: 27u; padding: 0 6u 0 2u; border-radius: 7u;
    font-size: 14u; background: var(--surface); border: 1px solid var(--line); white-space: nowrap;
  }
  .goal img { width: 20u; height: 20u; flex: none; }
  .status .goal { padding-right: 4u; }
  .goal.done { border-color: #54846e; color: var(--mint); }
  .hb { width: max(${TAP}px, 44u); height: max(${TAP}px, 44u); color: var(--ink); }
  .hb.advice { color: #ffdb88; }
  .hb.advice svg { width: 23u; height: 23u; }
  .compact .status .lbl { display: none; }
  .tiny .status { gap: 1px; inset-inline: 8u 16u; }
  .tiny .hb { width: 36px; height: 36px; }
  .tiny .status .goal { padding: 0 1px; }
  .card {
    position: absolute; left: 50%; top: calc(var(--by) + ${BS / 2}u); transform: translate(-50%, -50%);
    width: 340u; padding: 19u 20u; border: 1px solid #61718a; border-radius: 14u; text-align: center;
    background: #192638; box-shadow: 0 0 0 5u #111a2aa8, 0 14u 40u #040a14b3;
    transition: opacity .22s var(--settle), transform .22s var(--settle);
  }
  .card.off { opacity: 0; transform: translate(-50%, calc(-50% + 5u)); pointer-events: none; }
  .card h2, .head h2, .ribbon { margin: 0; color: var(--ink); font: 750 23u/1.15 var(--display); letter-spacing: -.02em; }
  .head h2 { flex: 1; font-size: 19u; }
  .card .chap { margin-bottom: 6u; font-size: 11.5u; font-weight: 750; letter-spacing: .055em; text-transform: uppercase; color: var(--gold); }
  .card .story { margin: 8u 0 0; font-size: 14u; color: var(--muted); text-wrap: balance; }
  .card .cg { margin: 10u 0 0; display: flex; flex-wrap: wrap; justify-content: center; gap: 5u; }
  .card .ct { margin: 8u 0 0; font-size: max(12px, 14u); line-height: 1.35; text-wrap: balance; }
  .cgo { margin-top: 12u; min-width: 130u; }

  /* События на поле */
  .fx { position: absolute; inset: 0; pointer-events: none; z-index: 3; overflow: hidden; }
  .praise {
    position: absolute; transform: translate(-50%, -50%); white-space: nowrap; font-weight: 800; letter-spacing: -.025em;
    color: #fff0ba; text-shadow: 0 2px 4px #0b1020; -webkit-text-stroke: 3u #172034; paint-order: stroke fill;
    animation: praise 1.25s var(--settle) forwards;
  }
  .praise.t1 { font-size: 25u; }
  .praise.t2 { font-size: 30u; }
  .praise.t3 { font-size: 34u; animation-duration: 1.55s; }
  .praise.info { font-size: 22u; }
  @keyframes praise {
    0% { opacity: 0; transform: translate(-50%, -33%) scale(.9); }
    18%, 72% { opacity: 1; transform: translate(-50%, -50%) scale(1); }
    100% { opacity: 0; transform: translate(-50%, -65%) scale(1); }
  }
  @keyframes praise-soft { 0% { opacity: 0; } 15%, 75% { opacity: 1; } 100% { opacity: 0; } }

  /* Итоги */
  .stars { position: relative; width: 244u; height: 114u; margin-top: 30u; }
  .stars .big { position: absolute; top: 31u; width: 57u; height: 57u; opacity: 0; }
  .stars .s0 { left: 18u; rotate: -10deg; }
  .stars .s1 { left: 81u; top: 8u; width: 82u; height: 82u; }
  .stars .s2 { right: 18u; rotate: 10deg; }
  .stars .sf { fill: #344054; stroke: #52627a; }
  .stars .sh { stroke: transparent; }
  .stars .got .sf { fill: url(#gold); stroke: #b88449; }
  .stars .got .sh { stroke: #fff6d4; }
  .stars .in { animation: bigstar .38s cubic-bezier(.2,1.35,.5,1) both; }
  @keyframes bigstar { from { opacity: 0; transform: translateY(9u) scale(.84); } to { opacity: 1; transform: none; } }
  .ribbon { text-align: center; text-wrap: balance; font-size: 26u; }
  .lose .ribbon { margin-top: 104u; }
  .wscore { margin-top: 13u; color: var(--muted); font-size: 16u; }
  .wscore b { margin-left: 3u; color: var(--gold); font-size: 25u; font-weight: 800; }
  .wtot { margin-top: 2u; color: var(--muted); font-size: 13u; }
  .phrase { max-width: 340u; margin: 13u var(--edge) 0; color: var(--ink); font-size: 17u; line-height: 1.25; text-align: center; text-wrap: balance; }
  .left { margin: 12u var(--edge) 0; display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 4u; }
  .left-label { margin-right: 4u; color: var(--muted); font-size: max(11px, 13u); }
  .row2 { display: flex; justify-content: center; gap: 7u; margin-top: 12u; }
  .end .btn { min-width: 186u; margin-top: 21u; }
  .end .rescue { min-width: 220u; margin-top: 18u; border-color: #ffe7b4; background: linear-gradient(162deg, #ffe9b8, #f0bf6c); color: #3b2508; box-shadow: inset 0 1px #ffffff70, 0 3u 0 #8d6530, 0 5u 14u #050b1a59; }
  .end .rescue.poor { filter: grayscale(.7) brightness(.72); cursor: default; }
  .rescue img { width: 22u; height: 22u; margin-right: -4u; }
  .rescue + .btn { margin-top: 12u; }
  .rescue[hidden] + .btn { margin-top: 21u; }
  .lcoins { margin-top: 10u; color: var(--muted); font-size: max(11px, 13u); }
  .wcoins { display: flex; align-items: center; gap: 5u; margin-top: 9u; color: var(--gold); font-size: 15u; font-weight: 700; }
  .wcoins img { width: 20u; height: 20u; }

  /* Справка, настройки, рекорды и лавка */
  .panel { background: var(--ground); }
  .head { width: 100%; min-height: 64u; flex: none; display: flex; align-items: center; gap: 8u; padding: 8u var(--edge); border-bottom: 1px solid var(--line); }
  .back { width: max(${TAP}px, 44u); height: max(${TAP}px, 44u); color: var(--ink); background: var(--surface); border-color: var(--line); }
  .scroll, .opt { flex: 1; min-height: 0; width: 100%; overflow-y: auto; padding: 12u var(--edge) 16u;
    overscroll-behavior: contain; touch-action: pan-y; scrollbar-width: thin; scrollbar-color: #627187 var(--ground); }
  .sec { margin: 0 0 17u; }
  .sec h3, .opt h3 { margin: 0 0 8u; font-size: 16u; font-weight: 750; color: var(--ink); }
  .sec p, .opt p { margin: 0 0 8u; font-size: max(12px, 14u); line-height: 1.45; color: var(--muted); text-wrap: pretty; }
  .hrow { display: grid; grid-template-columns: 124u 1fr; gap: 9u; align-items: center; padding: 5u 0; border-top: 1px solid var(--line); }
  .hrow canvas { display: block; width: 124u; height: 52u; }
  .hrow b { display: block; margin-bottom: 1u; color: var(--gold); font-size: 14u; }
  .hrow span { display: block; font-size: max(11px, 13u); line-height: 1.35; color: var(--muted); text-wrap: pretty; }
  .keys { display: grid; grid-template-columns: auto 1fr; gap: 7u 9u; font-size: 14u; color: var(--muted); }
  .keys kbd { align-self: start; justify-self: start; padding: 0 6u; border: 1px solid var(--line); border-radius: 4u; background: var(--surface); color: var(--ink); font: 650 12u/1.6 var(--ff); white-space: nowrap; }
  .author { margin: 16u 0 0; color: var(--muted); font-size: 12u; }
  .opt { padding-top: 17u; }
  .opt h3:not(:first-child), .swrow { margin-top: 19u; padding-top: 14u; border-top: 1px solid var(--line); }
  .opt p { margin: 8u 0 0; }
  .seg { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4u; padding: 4u; border: 1px solid var(--line); border-radius: var(--radius); background: #0e1520; }
  .seg button { min-width: 0; height: max(${TAP}px, 44u); padding: 0 2u; border: 1px solid transparent; border-radius: 6u; background: transparent; color: var(--muted); font-size: max(11px, 13.5u); font-weight: 650; cursor: pointer; transition: background-color .16s, color .16s; }
  .seg button[aria-pressed="true"] { border-color: #527263; background: #29473d; color: #c6ffe4; }
  .swrow { display: flex; align-items: center; justify-content: space-between; gap: 10u; font-size: 16u; font-weight: 750; }
  .sw { position: relative; flex: none; width: max(${TAP}px, 56u); height: max(${TAP}px, 44u); padding: 0; border: 0; background: transparent; border-radius: 8u; cursor: pointer; }
  .sw::before, .sw::after { content: ''; position: absolute; border-radius: 20u; }
  .sw::before { inset: calc(50% - 14u) 0; background: var(--raised); border: 1px solid #66758b; transition: background-color .16s; }
  .sw::after { left: 4u; top: calc(50% - 10u); width: 20u; height: 20u; background: var(--ink); transition: transform .22s var(--settle); }
  .sw[aria-checked="true"]::before { background: #a8edcf; border-color: #a8edcf; }
  .sw[aria-checked="true"]::after { transform: translateX(calc(max(${TAP}px, 56u) - 28u)); background: #193d34; }
  .vol { display: grid; grid-template-columns: 70u 1fr 42u; align-items: center; gap: 10u; color: var(--ink); font-size: 14u; }
  .vol output { color: var(--muted); text-align: right; }
  .vol input { width: 100%; min-width: 0; height: max(${TAP}px, 44u); margin: 0; accent-color: var(--mint); cursor: pointer; }
  .recs { width: 100%; padding: 8u var(--edge); margin: 0; list-style: none; counter-reset: r; }
  .recs li { display: flex; align-items: center; gap: 12u; min-height: 54u; padding: 0 8u; border-bottom: 1px solid var(--line); }
  .recs li::before { counter-increment: r; content: counter(r); display: grid; place-items: center; width: 26u; height: 26u; border-radius: 5u; background: var(--surface); color: var(--muted); font-size: 13u; font-weight: 750; }
  .recs li:first-child::before { background: var(--gold); color: #3e2914; }
  .recs .rs { flex: 1; color: var(--gold); font-size: 20u; font-weight: 750; overflow-wrap: anywhere; }
  .recs .rl { color: var(--muted); text-align: right; font-size: 13u; line-height: 1.3; }
  .empty { width: 100%; margin: 0; padding: 35u 32u; color: var(--muted); text-align: center; text-wrap: balance; }
  .shop .head { justify-content: space-between; }
  /* Карта пути */
  .total { color: var(--gold); font-size: max(12px, 14u); font-weight: 750; white-space: nowrap; }
  .chapter { position: relative; display: grid; grid-template-columns: 74u 1fr; gap: 4u; align-items: center; margin-bottom: 10u; padding: 12u 12u 12u 2u; border: 1px solid var(--line); border-radius: 14u; background: linear-gradient(105deg, hsl(calc(228deg + var(--h)) 32% 21%), #171f30 70%); }
  .tower { width: 84u; height: 84u; margin-left: -4u; background: url(@story@) 75% 50% / 500% 100%; opacity: .72; }
  .lit .tower { background-position-x: 100%; opacity: 1; filter: drop-shadow(0 -8u 12u #ffd98a80); }
  .chapter h3 { margin: 0; font-size: max(13px, 16u); font-weight: 750; line-height: 1.2; }
  .chapter p { margin: 2u 0 8u; font-size: max(11px, 12.5u); line-height: 1.3; color: var(--muted); }
  .nodes { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6u; }
  .node { display: grid; place-content: center; justify-items: center; gap: 2u; min-width: 0; height: max(${TAP}px, 52u); padding: 0; border: 1px solid #ffffff24; border-radius: 10u; background: #0f1626b8; color: var(--ink); cursor: pointer; transition: background-color .16s, border-color .16s; }
  .node b { font-size: 17u; font-weight: 800; line-height: 1.1; }
  .node svg { width: 17u; height: 17u; color: #75839a; }
  .node span { display: flex; gap: 2u; }
  .node span i { width: 9u; height: 9u; background: #4a586d; clip-path: polygon(50% 0, 63% 34%, 100% 37%, 71% 60%, 81% 97%, 50% 76%, 19% 97%, 29% 60%, 0 37%, 37% 34%); }
  .node span i.on { background: var(--gold); }
  .node:disabled { background: #0f162666; border-color: #ffffff12; cursor: default; }
  .node:disabled span { display: none; }
  .node.now { border-color: var(--mint); background: #29473d; box-shadow: 0 0 0 2px #a8edcf40; }
  .coins { flex: none; display: flex; align-items: center; gap: 4u; padding: 4u 9u 4u 5u; border: 1px solid #80694f; border-radius: 7u; color: var(--gold); font-size: 17u; font-weight: 800; }
  img.coin { width: 22u; height: 22u; }
  .beacons { width: 100%; min-height: 45u; display: flex; align-items: center; gap: 5u; padding: 0 var(--edge); color: var(--muted); font-size: 13u; }
  .beacons i { width: 11u; height: 15u; border: 1px solid #79849a; border-radius: 4u 4u 2u 2u; background: var(--raised); }
  .beacons i.lit { background: var(--gold); border-color: var(--gold); }
  .beacons span { margin-left: 4u; }
  .items { width: 100%; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--gap); padding: 0 var(--edge); }
  .item {
    position: relative; display: grid; grid-template-columns: 42u 1fr; column-gap: 7u; grid-template-rows: auto auto auto;
    align-items: center; min-height: 84u; padding: 7u 8u 7u 4u; text-align: left; border: 1px solid var(--line); border-radius: var(--radius);
    color: var(--ink); background: var(--surface); cursor: pointer;
    transition: background-color .16s, border-color .16s, transform .16s var(--settle);
  }
  .item canvas { grid-row: 1 / 4; width: 42u; height: 42u; align-self: center; }
  .item b { font-size: 14u; font-weight: 750; }
  .item span { font-size: 12.5u; color: var(--muted); line-height: 1.25; }
  .item em { display: flex; align-items: center; gap: 3u; font-size: 13u; font-style: normal; font-weight: 700; color: var(--gold); }
  .item em img.coin { width: 16u; height: 16u; }
  .item .cnt { position: absolute; right: 8u; bottom: 6u; font-size: 13u; font-style: normal; font-weight: 750; color: var(--mint); }
  .item.poor { background: #151e2b; border-color: #334052; cursor: default; }
  .item.poor canvas { opacity: .72; }
  .shint { margin: 10u var(--edge); color: var(--muted); text-align: center; text-wrap: balance; font-size: 13u; }
  .shop .btn { min-width: 186u; margin: auto 0 23u; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }

  @media (hover: hover) {
    :is(.tb, .rb, .back, .hb, .seg button:not([aria-pressed="true"])):hover { background: var(--raised); border-color: var(--line); color: var(--ink); }
    .tb.cls:hover { background: #4c2c38; border-color: #86565c; color: #ffe3e3; }
    .btn:hover, .cgo:hover { transform: translateY(-1u); filter: brightness(1.06); }
    .btn:active, .cgo:active { transform: translateY(1u); }
    .play:hover::after { background-position: -40% 0; opacity: 1; }
    .item:not(.poor):hover { border-color: #769c8b; background: var(--raised); }
  }
  @media (max-width: 360px) {
    .row3 .rb { flex-direction: column; gap: 2px; }
  }
  .recs .rs { min-width: 0; }
  .recs .rs small { display: block; font-size: max(11px, 13u); color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .compact .row3 .rb { flex-direction: column; gap: 1px; font-size: clamp(10px,16u,12px); }
  .compact .ttl { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .compact .card { width: 400u; max-height: 430u; overflow: auto; touch-action: pan-y; padding: 10u; }
  .compact .card .chap, .compact .card .story { font-size: max(10px,14u); }
  .compact :is(.tb, .hb, .back) svg { width: 17px; height: 17px; }
  .compact .score, .compact .goal { font-size: 10px; }
  .compact .score b, .compact .best b { font-size: 12px; }
  .compact .goal img { width: 13px; height: 13px; }
  .compact .hud { grid-template-columns: minmax(51px,82u) minmax(0,1fr) minmax(45px,82u); }
  .compact .badge small { font-size: 10px; }
  .compact .seg.q { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .compact .opt h3, .compact .swrow { font-size: 12px; }
  .compact .vol { grid-template-columns: 52px minmax(0, 1fr) 32px; font-size: 11px; }
  .compact .panel h2 { font-size: 14px; }
  .compact .sec :is(h3,b) { font-size: 12px; }
  .compact .hrow span, .compact .author, .compact .keys, .compact .opt p { font-size: 11px; }
  .compact .wtot, .compact .wcoins, .compact .wscore { font-size: 11px; }
  .tiny .brief { font-size: 11px; padding: 5px; }
  .tiny .objective { gap: 3px; }
  .tiny .objective img { width: 13px; height: 13px; }
  .tiny .end { overflow-y: auto; touch-action: pan-y; scrollbar-width: none; }
  .tiny .stars { flex: none; margin-top: 5u; height: 97u; }
  .tiny .end .phrase { margin-top: 4u; font-size: 10px; line-height: 1.15; max-width: 395u; }
  .tiny .end :is(.wscore,.wcoins,.btn,.row2) { margin-top: 5u; }
  .tiny .end :is(.wscore,.wtot,.wcoins) { line-height: 1.15; text-align:center; }
  .tiny .wtot { font-size: 10px; }
  .tiny .lose .ribbon { margin-top: 40u; }
  .tiny .title { margin-top: 181u; }
  .tiny .sub { margin-top: 5u; font-size: 10px; }
  .tiny .play, .tiny .best { margin-top: 8u; }
  .tiny .row3 { margin: auto 2u 0; padding: 0; gap: 0; }
  .tiny .row3 .rb { font-size: 9px; }
  .tiny .row3 svg { width: 13px; height: 13px; }
  .tiny .status { height: 70u; bottom: 1u; }
  .compact .goals:has(:nth-child(4)) { display: grid; grid-template-columns: repeat(2, max-content); gap: 1px 3px; }
  .compact .goals:has(:nth-child(4)) .goal { min-height: 0; line-height: 1.15; }
  .tiny .goal img { width: 11px; height: 11px; }
  .tiny .score { font-size: 0; }
  .tiny .score b { font-size: 11px; }
  .tiny .card .cg, .tiny .ttl { display: none; }
  .tiny .ico { width: 18px; height: 18px; margin-right: auto; }
  .tiny .card { line-height: 1.23; }
  .tiny .card .ct { font-size: 10px; line-height: 1.25; }
  .tiny .card .story, .tiny .card .chap { margin-block: 3u; }
  .tiny .cgo { position: sticky; bottom: 0; margin-top: 7u; }
  /* Во весь экран */
  .win.full { border-radius: 0; box-shadow: none; background: #0a0e1c; }
  .full::before { content: ''; position: absolute; inset: 0; background: url(@valley@) 50% 42% / cover; filter: hue-rotate(var(--hue, 0deg)) brightness(.95) saturate(.88); opacity: .85; transition: opacity .3s; }
  .full.playing::before { opacity: .46; }
  .full .grip, .cramped .fs { display: none; }
  .full canvas.main:focus-visible { outline: none; }
  .full :is(.start, .end) { padding-top: var(--my); }
  .full .prog { background: #0a0f1ec7; }
  .full .body { inset: auto; left: var(--bl); top: var(--bt); width: var(--bw); height: var(--bh); background: none; }
  .full .bar { position: absolute; z-index: 4; left: var(--bl); top: calc(var(--bt) - var(--bar)); width: var(--bw); background: #0e1422b3; border-color: #ffffff14; cursor: default; touch-action: manipulation; }
  .full .tb { width: ${TAP}px; }
  .full .tb svg, .full .ico { width: 20px; height: 20px; }
  .full .ttl { font-size: 15px; }
  .fs .i, .fs.on .o { display: none; }
  .fs.on .i { display: inline; }
  .full .panel { border-inline: 1px solid #ffffff14; background: #111726f2; }
  .full .hud .badge, .full .goal { background: #1b2636d9; }
  .full .moves { background: #22342fd9; }
  .tall .status { display: contents; }
  .tall .status .lbl { display: none; }
  .tall .hud { top: 12u; height: 54u; }
  .tall .goals, .tall .curtain { position: absolute; left: var(--edge); right: var(--edge); top: 66u; height: calc(var(--by) - 74u); justify-content: center; align-content: center; gap: 6u; }
  .tall .goal { min-height: 34u; padding: 0 11u 0 6u; font-size: 17u; font-weight: 700; border-radius: 10u; }
  .tall .goal img { width: 26u; height: 26u; }
  .tall .curtain { flex: none; display: grid; }
  .tall .curtain[hidden] { display: none; }
  .tall .tools { position: absolute; left: 0; right: 0; top: calc(var(--by) + 416u); bottom: 0; justify-content: center; align-items: center; gap: 18u; }
  .tall .hb { width: max(52px, 60u); height: max(52px, 60u); max-height: 100%; background: #1b2636d9; border: 1px solid var(--line); border-radius: 16u; }
  .tall .hb svg { width: 27u; height: 27u; }
  .tall .hammer img { width: 42u; height: 42u; }
  .tall .brief.pop { bottom: 78u; right: var(--edge); }
  .land .bar { top: var(--bt); left: auto; right: calc(100% - var(--bl) - var(--bw)); width: auto; padding: 0 4px; background: none; border: 0; }
  .land .bar :is(.ico, .ttl) { display: none; }
  .land .scr.off { transition: none; }
  .land.playing .bar { top: calc(var(--bt) + 14u); right: auto; left: calc(var(--bl) + var(--sx) - var(--side) + 20u); width: calc(var(--side) - 34u); padding: 0; justify-content: flex-end; }
  .land.playing:not(.compact):not(.snug) .bar .ttl { display: block; font-size: max(13px, 11u); }
  .land .game::before { content: ''; position: absolute; left: calc(14u - var(--side)); width: calc(var(--side) - 22u); top: 14u; bottom: 14u; border-radius: 18u; background: #0f1626d1; border: 1px solid #ffffff1c; }
  .land .hud { inset: auto; left: calc(24u - var(--side)); width: calc(var(--side) - 42u); top: calc(18u + var(--bar)); height: auto; grid-template-columns: 1fr 1fr; gap: 8u; }
  .land .hud .badge { min-height: 54u; }
  .land .hud .badge b { font-size: 25u; }
  .land .hud .mid { grid-column: 1 / -1; order: 3; padding: 2u 0 4u; }
  .land .status { inset: auto; left: calc(24u - var(--side)); width: calc(var(--side) - 42u); top: calc(138u + var(--bar)); bottom: 24u; height: auto; flex-direction: column; align-items: stretch; gap: 8u; }
  .land .status .lbl { display: none; }
  .land .goals { flex: 1 1 0; min-height: 0; flex-direction: column; flex-wrap: nowrap; align-items: stretch; justify-content: flex-start; gap: 6u; overflow: hidden; }
  .land .status .goal { min-height: 42u; padding: 0 12u 0 8u; gap: 8u; font-size: 18u; border-radius: 10u; }
  .land .goals:has(:nth-child(3)) .goal { min-height: 34u; font-size: 16u; }
  .land .goals:has(:nth-child(4)) { display: flex; }
  .land .goals:has(:nth-child(4)) .goal { min-height: 27u; font-size: 15u; }
  .land .goal img { width: 27u; height: 27u; }
  .land .status .goal em { display: block; flex: 1; font-size: max(11px, 13.5u); font-style: normal; font-weight: 600; }
  .land .curtain { flex: 1 1 0; }
  .land:not(.compact) .goals { flex: 0 0 auto; }
  .land:not(.compact) .lore { flex: 1 1 0; min-height: 0; display: flex; align-items: center; justify-content: center; gap: 2u; overflow: hidden; }
  .land:not(.compact) .goals:has(:nth-child(4)) + .lore { visibility: hidden; }
  .lore b { display: block; font-size: 13.5u; font-weight: 750; line-height: 1.2; }
  .lore span { font-size: 12u; color: var(--muted); }
  .lore .tower { flex: none; width: 76u; height: 76u; margin-left: -10u; }
  .land .tools { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 6u; }
  .land .hb { width: auto; height: max(${TAP}px, 52u); border: 1px solid var(--line); border-radius: 11u; background: #1b2636; }
  .land .brief.pop { width: auto; left: 0; right: 0; bottom: 60u; }
  .land.playing .game.off { opacity: .45; visibility: visible; transform: none; }
  .land.playing .game.off .card { display: none; }
  .land.compact .score { font-size: 11px; }
  .land .panel { top: 8u; bottom: 8u; border: 1px solid #ffffff1c; border-radius: 16u; overflow: hidden; }
  .reduce *, .reduce *::before, .reduce *::after { transition-duration: 0s !important; transition-delay: 0s !important; }
  .reduce .praise { animation-name: praise-soft; }
  .reduce .stars .in { animation: none; opacity: 1; }
  .defs { position: absolute; }
  .settings a { color: inherit; }
  .win, .win * { -webkit-touch-callout: none; }
  `.replace(/(-?\d*\.?\d+)u\b/g, 'calc(var(--u) * $1)').replace('@story@', '"' + new URL(storyUrl, document.baseURI).href + '"').replace('@valley@', '"' + new URL(valleyUrl, document.baseURI).href + '"');

  const HTML = `
  <svg class="defs" width="0" height="0" aria-hidden="true"><defs><linearGradient id="gold" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff4c7"/><stop offset=".45" stop-color="#f3cc87"/><stop offset="1" stop-color="#ba7d43"/></linearGradient></defs></svg>
  <div class="win" tabindex="-1" role="dialog" aria-modal="false" aria-label="Кристаллики">
    <div class="bar">
      <span class="ico">${ICON.gem}</span><span class="ttl">Кристаллики</span>
      <button class="tb snd" type="button" aria-pressed="false" aria-label="Включить звук" title="Звук">${ICON.sndOff}</button>
      <button class="tb" type="button" data-go="settings" aria-label="Настройки" title="Настройки">${ICON.gear}</button>
      <button class="tb fs" type="button">${ICON.full}</button>
      <button class="tb mn" type="button" aria-label="Свернуть" title="Свернуть">${ICON.min}</button>
      <button class="tb cls" type="button" aria-label="Закрыть игру" title="Закрыть">${ICON.close}</button>
    </div>
    <div class="probe"></div>
    <div class="body"><div class="stage">
      <canvas class="main" aria-label="Игровое поле"></canvas>
      <section class="scr start">
        <h1 class="title">Кристаллики</h1>
        <div class="sub">Зажги восемь маяков Хрустальной долины</div>
        <button class="btn play" type="button">${ICON.play}<span>Играть</span></button>
        <div class="ways">
          <button class="way mapb" type="button" data-go="map">${ICON.map}<b>Карта пути</b><small></small></button>
          <button class="way dayb" type="button">${ICON.day}<b>Испытание дня</b><small></small></button>
        </div>
        <div class="best">${ICON.trophy}<span>Личный рекорд <b class="bestv">0</b></span><span class="beststars"></span></div>
        <div class="row3">
          <button class="rb" type="button" data-go="records">${ICON.trophy}<span>Рекорды</span></button>
          <button class="rb" type="button" data-go="settings">${ICON.gear}<span>Настройки</span></button>
          <button class="rb" type="button" data-go="help">${ICON.help}<span>Справка</span></button>
        </div>
      </section>
      <section class="scr game off">
        <div class="hud">
          <div class="badge"><small>Уровень</small><b class="lv">1</b></div>
          <div class="mid">
            <div class="score">Очки <b class="sc">0</b></div>
            <div class="prog" role="progressbar" aria-label="Прогресс к трём звёздам" aria-valuemin="0" aria-valuenow="0"><i></i>${ICON.star('ps p0')}${ICON.star('ps p1')}${ICON.star('ps p2')}</div>
          </div>
          <div class="badge moves"><small>Ходы</small><b class="mv">0</b></div>
        </div>
        <div class="status"><span class="lbl">Цель</span><div class="goals"></div>
          <div class="lore" aria-hidden="true"><i class="tower"></i><div><b></b><span></span></div></div>
          <div class="curtain" hidden><span></span><i></i></div>
          <div class="tools">
          <button class="hb advice" type="button" aria-label="Подсказать ход" title="Подсказать ход (H)">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 16c0-3-3.5-3.4-3.5-8a6.5 6.5 0 0 1 13 0c0 4.6-3.5 5-3.5 8zM9.5 19h5M11 22h2M10 8l2 2 2-2m-2 2v5"/></svg>
          </button>
          <button class="hb hammer" type="button" title="Молоток: разбить клетку без траты хода (E)"><img alt=""><i>0</i></button>
          <button class="hb" type="button" data-go="help" aria-label="Задание и справка" aria-describedby="objective">${ICON.help}</button></div>
          <div class="brief pop" id="objective" role="tooltip" hidden></div></div>
        <div class="card off"></div>
      </section>
      <section class="scr end victory off">
        <div class="stars" aria-hidden="true">${ICON.star('big s0')}${ICON.star('big s1')}${ICON.star('big s2')}</div>
        <h2 class="ribbon">Уровень пройден</h2>
        <div class="wscore">Очки: <b class="ws">0</b></div>
        <div class="wtot"></div>
        <div class="phrase"></div>
        <div class="wcoins"></div>
        <button class="btn next" type="button"><span>В лавку</span>${ICON.play}</button>
        <div class="row2">
          <button class="rb" type="button" data-act="retry">${ICON.replay}<span>Заново</span></button>
          <button class="rb" type="button" data-act="home">${ICON.toHome}<span>В меню</span></button>
        </div>
      </section>
      <section class="scr end lose off">
        <h2 class="ribbon sad">Ходы закончились</h2>
        <div class="wscore">Очки: <b class="ls">0</b></div>
        <div class="phrase lp">Совсем чуть-чуть не хватило</div>
        <div class="left"></div>
        <button class="btn rescue" type="button" hidden></button>
        <button class="btn again" type="button">${ICON.replay}<span>Повторить</span></button>
        <div class="lcoins"></div>
        <div class="row2"><button class="rb" type="button" data-act="home">${ICON.toHome}<span>В меню</span></button></div>
      </section>
      <section class="scr panel shop off" aria-label="Лавка усилителей">
        <div class="head"><h2>Лавка усилителей</h2><div class="coins"><img class="coin" alt="Осколки"><b class="cv">0</b></div></div>
        <div class="beacons"></div>
        <div class="items">${[['r', 'Ракета', 'Чистит линию'], ['p', 'Пропеллер', 'Летит к цели'], ['b', 'Бомба', 'Взрыв 5×5'], ['m', 'Мегакристалл', 'Убирает два цвета'], ['moves', '+5 ходов', 'Больше времени'], ['hammer', 'Молоток', 'Без траты хода']].map(([kk, n, t]) => `<button class="item" type="button" data-k="${kk}"><canvas data-h="i${kk}"></canvas><b>${n}</b><span>${t}</span><em><img class="coin" alt="">${CFG.shop.prices[kk]}</em><i class="cnt"></i></button>`).join('')}</div>
        <p class="shint">Усилители появятся на следующем уровне. Покупать их необязательно.</p>
        <button class="btn go" type="button"><span>Следующий уровень</span>${ICON.play}</button>
      </section>
      <section class="scr panel map off" aria-label="Карта пути">
        <div class="head"><button class="back" type="button" aria-label="Назад">${ICON.back}</button><h2>Путь маяков</h2><span class="total"></span></div>
        <div class="scroll" role="region" aria-label="Главы и уровни" tabindex="0"></div>
      </section>
      <section class="scr panel help off" aria-label="Справка">
        <div class="head"><button class="back" type="button" aria-label="Назад">${ICON.back}</button><h2>Как играть</h2></div>
        <div class="scroll" role="region" aria-label="Правила и комбинации" tabindex="0"></div>
      </section>
      <section class="scr panel settings off" aria-label="Настройки">
        <div class="head"><button class="back" type="button" aria-label="Назад">${ICON.back}</button><h2>Настройки</h2></div>
        <div class="opt">
          <h3>Качество графики</h3>
          <div class="seg q" role="group" aria-label="Качество графики"><button type="button" data-q="high">Высокое</button><button type="button" data-q="mid">Среднее</button><button type="button" data-q="low">Низкое</button><button type="button" data-q="pixel">Пиксели</button></div>
          <p>На низком качестве меньше частиц. «Пиксели» снижают разрешение поля.</p>
          <h3>Громкость</h3>
          <label class="vol"><span>Музыка</span><input type="range" class="vm" min="0" max="100" step="5" aria-label="Громкость музыки"><output class="vmo"></output></label>
          <label class="vol"><span>Эффекты</span><input type="range" class="vs" min="0" max="100" step="5" aria-label="Громкость эффектов"><output class="vso"></output></label>
          <div class="swrow"><span id="sound">Звук в игре</span><button class="sw sound" type="button" role="switch" aria-checked="true" aria-labelledby="sound"></button></div>
          <div class="swrow"><span id="rm">Меньше анимации</span><button class="sw rm" type="button" role="switch" aria-checked="false" aria-labelledby="rm"></button></div>
          <p>Убирает тряску, вспышки и замедление.</p>
          <div class="swrow"><span id="ah">Автоподсказки</span><button class="sw ah" type="button" role="switch" aria-checked="true" aria-labelledby="ah"></button></div>
          <p>После девяти секунд без хода подсветится пара. Кнопка с лампочкой доступна всегда.</p>
          <p>Reverie, Moonlight, Sleep · Scott Buckley · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC&nbsp;BY&nbsp;4.0</a> · www.scottbuckley.com.au</p>
        </div>
      </section>
      <section class="scr panel records off" aria-label="Рекорды">
        <div class="head"><button class="back" type="button" aria-label="Назад">${ICON.back}</button><h2>Рекорды</h2></div>
        <ol class="recs"></ol>
        <p class="empty" hidden>Здесь появятся пять лучших результатов. Сыграй первую партию!</p>
      </section>
      <div class="fx"></div>
      <div class="sr" aria-live="polite" aria-atomic="true"></div>
    </div></div>
    <div class="grip" title="Изменить размер"></div>
  </div>`;

  // ---------- Записи стекла, эффекты и музыка. Источники в AUDIO.md ----------
  function createAudio(vol) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    const ctx = new AC();
    const master = ctx.createGain(); master.gain.value = 0;
    const comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -18; comp.knee.value = 14; comp.ratio.value = 4; comp.attack.value = 0.004; comp.release.value = 0.3;
    master.connect(comp); comp.connect(ctx.destination);
    const sfxBus = ctx.createGain(), musicBus = ctx.createGain();
    sfxBus.connect(master); musicBus.connect(master);
    const clips = {"tap": [0.0, 0.3], "ding": [0.42, 0.69], "wine": [1.23, 0.62], "sparkle": [1.97, 1.9], "shimmer": [3.99, 2.4], "tinkle": [6.51, 1.75]};
    let glass = null;
    // Два небольших банка: стекло и бонусы. Не загрузился один — играет другой, не загрузились оба — игра идёт без эффектов.
    const extra = {
      rumble: [0, 1.6], burst: [1.7, .72], rush: [2.52, .74], charge: [3.36, .87],
      latch: [4.33, .27], pulse: [4.7, .24447], turn: [5.04447, .5], swish: [5.64447, .21],
      coin: [5.95447, .47], crack: [6.52447, .33], chips: [6.95447, .30988],
    };
    let impacts, enabled = false;
    const pending = new AbortController();
    const bank = (url, put) => fetch(url, { signal: pending.signal })
      .then(r => r.ok ? r.arrayBuffer() : null)
      .then(data => data && ctx.decodeAudioData(data, put, () => {}))
      .catch(() => {});
    bank(chimesUrl, b => { glass = b; });
    bank(impactsUrl, b => { impacts = b; });

    const voices = new Set(), last = {};
    function play(id, volume, rate = 1, delay = 0) {
      if (!enabled || !vol.sfx || voices.size >= 24) return;
      if (!impacts && extra[id]) id = 'tap';
      const buffer = clips[id] ? glass : impacts;
      if (!buffer) return;
      const [start, duration] = clips[id] || extra[id];
      const voice = ctx.createBufferSource(), level = ctx.createGain();
      level.gain.value = volume;
      voice.buffer = buffer; voice.playbackRate.value = rate;
      voice.connect(level); level.connect(sfxBus);
      voices.add(voice);
      voice.onended = () => { voices.delete(voice); voice.disconnect(); level.disconnect(); };
      voice.start(ctx.currentTime + delay, start, duration);
    }
    function hush() {
      for (const voice of voices) voice.stop();
      voices.clear();
    }
    // Короткое арпеджио, высота звона растёт вместе с каскадом.
    const scale = [1, 1.12246, 1.25992, 1.49831, 1.68179, 2];
    function rise(n, volume) {
      for (let i = 0; i < n; i++) play('ding', volume, .74 * scale[i], .083 * i);
    }
    const sounds = {
      hint() { play('ding', .38, .9); play('ding', .24, 1.35, .12); },
      click() { play('tap', .32, .85); },
      select() { play('tap', .48, 1.12); },
      swap() { play('swish', .16, 1.25); },
      bad() { play('latch', .35, .68); play('tap', .29, .59, .08); },
      match(size, wave) {
        play('wine', .64, .83 * scale[Math.min(5, wave)]);
        if (size >= 4) play('tinkle', .2, 1.16);
      },
      shatter() { play('chips', .28, 1.42); },
      create() { play('sparkle', .3); },
      prism() { play('sparkle', .3); rise(4, .44); },
      rocket() { play('rush', .35, 1.2); play('chips', .35, 1.4, .085); },
      bomb(big) { play('burst', .36, big ? .82 : 1.12); play('rumble', big ? .49 : .32, 1.2); },
      prop() { play('turn', .27, .86); play('swish', .18, 1.3, .26); },
      beam() { play('pulse', .18, 1.22); },
      mega() { play('charge', .29); play('shimmer', .29, 1.18, .12); },
      combo() { play('rumble', .4); play('sparkle', .27, 1.3, .11); },
      megamega() { play('charge', .32, .89); play('rumble', .54, .88, .52); play('shimmer', .34, .94, .64); },
      ice() { play('chips', .34, 1.32); play('tap', .36, 1.26); },
      lock() { play('latch', .43); },
      gloom() { play('rumble', .24, .74); play('swish', .2, .6); },
      dispel() { play('swish', .2, .8); play('sparkle', .22, .8); },
      relic() { play('shimmer', .32, 1.1); rise(3, .4); },
      strike() { play('crack', .5, 1.15); play('burst', .22, 1.4); },
      stone() { play('crack', .59); },
      praise(tier) { play('sparkle', .24, .93 + .1 * tier); },
      star(k) { play('coin', .44, 1.12); play('ding', .48, [.91, 1.147, 1.363][k]); },
      win() { play('shimmer', .38); rise(6, .43); },
      lose() { play('wine', .48, .91); play('wine', .48, .68, .28); },
      shuffle() { play('swish', .21, .73); play('tinkle', .3, 1.2, .15); },
      tick() { play('tap', .34, .66); },
    };
    const gaps = { hint: .35, dispel: .09, beam: .083, create: .17, combo: .15, praise: .34, bomb: .13, rocket: .11, mega: .13 };
    function effect(name, ...args) {
      if (!enabled || !vol.sfx || ctx.state !== 'running' || ctx.currentTime - last[name] < (gaps[name] || .05)) return;
      last[name] = ctx.currentTime;
      sounds[name](...args);
    }

    // Длинные записи читаются по одной, без распаковки всего альбома в память телефона.
    const songs = [reverieUrl, moonlightUrl, sleepUrl];
    const track = new Audio();
    track.preload = 'none';
    ctx.createMediaElementSource(track).connect(musicBus);
    let song = Math.floor(Math.random() * songs.length), failures = 0;
    function resume() {
      if (!enabled) return;
      if (ctx.state !== 'running') ctx.resume().catch(() => {});
      if (!vol.music || !track.paused || failures >= songs.length) return;
      if (!track.src) track.src = songs[song];
      // При запуске с геймпада браузер может ждать первого касания или клавиши.
      track.play().catch(() => {});
    }
    function next() {
      song = (song + 1) % songs.length;
      track.src = songs[song];
      resume();
    }
    track.onended = next;
    track.onplaying = () => { failures = 0; };
    track.onerror = () => { if (++failures < songs.length) next(); };
    function volumes() {
      const t = ctx.currentTime;
      musicBus.gain.setTargetAtTime(vol.music * .7, t, .04);
      sfxBus.gain.setTargetAtTime(vol.sfx, t, .04);
      if (!vol.sfx) hush();
      if (vol.music) resume(); else track.pause();
    }
    volumes();
    return {
      effect, resume, volumes,
      enable(on) {
        enabled = on;
        master.gain.setTargetAtTime(on ? .88 : 0, ctx.currentTime, .02);
        if (on) resume();
        else { track.pause(); hush(); }
      },
      close() {
        enabled = false;
        pending.abort();
        track.onended = track.onerror = track.onplaying = null;
        track.pause(); track.removeAttribute('src'); track.load();
        if (ctx.state !== 'closed') ctx.close().catch(() => {});
      },
    };
  }

  // ---------- Окно игры (создаётся на каждое открытие, уничтожается целиком при закрытии) ----------
  let inst = null, frames = 0;
  // Удержание кнопки геймпада не должно сразу пропускать карточку уровня или выбирать камень на новом экране.
  const pad = { prev: {}, rep: {} };
  function readPad(ts) {
    let gp;
    try {
      const connected = Array.from(navigator.getGamepads?.() || []).filter(p => p?.connected);
      gp = connected.find(p => p.mapping === 'standard') || connected[0];
    } catch { return; }
    if (!gp) { pad.prev = {}; return; }
    const b = n => !!gp.buttons[n]?.pressed;
    const ax = gp.axes[0] || 0, ay = gp.axes[1] || 0;
    let dx = Number(b(15)) - Number(b(14)), dy = Number(b(13)) - Number(b(12));
    if (!dx && !dy && Math.max(Math.abs(ax), Math.abs(ay)) > .55) {
      if (Math.abs(ax) > Math.abs(ay)) dx = Math.sign(ax);
      else dy = Math.sign(ay);
    }
    const state = { dx: dy ? 0 : dx, dy, a: b(0), b: b(1), x: b(2), y: b(3), rb: b(5), start: b(9) };
    const fired = {dx:0, dy:0};
    for (const k in state) {
      if (!state[k]) continue;
      const changed = state[k] !== pad.prev[k];
      if (changed || ((k === 'dx' || k === 'dy') && ts >= pad.rep[k])) {
        fired[k] = state[k]; pad.rep[k] = ts + (changed ? 320 : 130);
      }
    }
    pad.prev = state;
    if (Object.values(fired).some(Boolean)) return fired;
  }
  function stepFocus(scope, focus, step, fallback) {
    if (!step) return;
    const choices = [...scope.querySelectorAll('button:enabled,input[type="range"],a[href]')].filter(el=>el.getClientRects().length);
    const i = choices.indexOf(choices.includes(focus) ? focus : fallback);
    choices[(i + step + choices.length) % choices.length]?.focus();
  }
  const menuKeys = { ArrowUp:-1, ArrowLeft:-1, ArrowDown:1, ArrowRight:1 };
  // В случае ошибки загрузки остаются векторные спрайты.
  const cuts = new Image(), marble = new Image(), bonusAtlas = new Image(), story = new Image();
  function textureStone(g, x, y, size, alpha) {
    if (!marble.naturalWidth) return;
    g.save(); g.clip(); g.globalCompositeOperation = 'soft-light'; g.globalAlpha = alpha;
    g.drawImage(marble, x, y, size, size); g.restore();
  }

  function createInstance() {
    const ac = new AbortController(), sig = { signal: ac.signal };
    const on = (el, ev, fn, opt) => el.addEventListener(ev, fn, Object.assign({}, sig, opt));
    const capture = (el, e) => { try { el.setPointerCapture(e.pointerId); } catch (err) { /* указатель уже отпущен */ } };
    const opener = document.activeElement;
    const host = document.createElement('div');
    host.setAttribute('data-crystals', '');
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = HTML;
    // Конструируемая таблица стилей: страница работает с CSP без 'unsafe-inline', обычный <style> там был бы заблокирован
    try { const sh = new CSSStyleSheet(); sh.replaceSync(CSS); shadow.adoptedStyleSheets = [sh]; }
    catch (err) { const st = document.createElement('style'); st.textContent = CSS; shadow.prepend(st); }
    on(shadow, 'contextmenu', (e) => e.preventDefault());
    document.body.appendChild(host);
    const $ = (s) => shadow.querySelector(s), $$ = (s) => [...shadow.querySelectorAll(s)];
    const win = $('.win'), bar = $('.bar'), cv = $('canvas.main');
    let x = cv.getContext('2d');
    const fxLayer = $('.fx'), live = $('.sr'), probe = $('.probe');

    // Настройки v2: по умолчанию низкое качество (офисные компьютеры), музыка и эффекты — отдельные громкости
    const savedSettings = store.get('settings.v2', {}) || {};
    const settings = {
      quality: ['high', 'mid', 'low', 'pixel'].includes(savedSettings.quality) ? savedSettings.quality : 'low',
      reduce: typeof savedSettings.reduce === 'boolean' ? savedSettings.reduce : matchMedia('(prefers-reduced-motion: reduce)').matches,
      autoHint: savedSettings.autoHint !== false,
      full: savedSettings.full === true,
      sound: savedSettings.sound === true,
      music: Number.isFinite(savedSettings.music) ? clamp(savedSettings.music, 0, 1) : 0.5,
      sfx: Number.isFinite(savedSettings.sfx) ? clamp(savedSettings.sfx, 0, 1) : 0.8,
    };
    const saveSettings = () => store.set('settings.v2', settings);
    const PIXEL = 0.36; // «пиксель-арт»: холст в ~3 раза грубее и растягивается без сглаживания
    let destroyed = false, minimized = false, raf = 0, lastFrame = 0, beforeMin = null;
    let u = 1, dpr = 1, k = 1, wx = 0, wy = 0;
    let menuK = 1, playing = false, paths = null, theme = THEMES.length - 1;
    let menuY = 0; // на высоком экране меню опускается к середине
    const cramped = () => innerWidth <= 600 || innerHeight <= 480; // на телефоне плавающему окну тесно
    const isFull = () => !minimized && (settings.full || cramped());
    let audio = null, lean = false;
    let sprites = null, spritesDirty = true, icons = null, dragGrip = null;
    let cellObs = [], gameGoals = null; // видимые препятствия поля и цели уровня
    const sfx = (name, ...args) => audio?.effect(name, ...args);

    // ----- Размер и положение окна -----
    const windowHeight = (scale, collapsed = false) => Math.max(TAP, BAR * scale) + (collapsed ? 0 : WIN_H * scale);
    function fitU(want) {
      const maxU = Math.min((innerWidth - 16) / W0, (innerHeight - 16) / (WIN_H + BAR), (innerHeight - 16 - TAP) / WIN_H);
      const ceiling = clamp(maxU, .1, MAX_U);
      return clamp(want, Math.min(MIN_U, ceiling), ceiling);
    }
    const px = (name, value) => win.style.setProperty(name, Math.round(value * 100) / 100 + 'px');
    // Во всё окно браузера. В высоту — поле под показателями, в ширину — поле справа от панели с целями.
    function fillScreen() {
      const vv = window.visualViewport, plain = vv && vv.scale < 1.01;
      px('--x', plain ? vv.offsetLeft : 0); px('--y', plain ? vv.offsetTop : 0);
      win.style.width = (plain ? vv.width : innerWidth) + 'px';
      win.style.height = (plain ? vv.height : innerHeight) + 'px';
      const W = probe.offsetWidth, H = probe.offsetHeight, bar = Math.round(clamp(H * .056, TAP, 56));
      const land = W > H * 1.12;
      let side = 0, sx, tall = false;
      if (land) {
        u = Math.min(H / (BS + 28), W / (W0 + 236), 2.7);
        const free = W / u - W0;
        side = Math.min(free, 300);
        sx = playing ? (free + side) / 2 : free / 2;
        H0 = H / u; BY = (H0 - BS) / 2;
        menuK = Math.min(1, H / WIN_H / u);
      } else {
        u = Math.min(W / W0, (H - bar) / WIN_H, 2.7);
        sx = (W / u - W0) / 2;
        H0 = (H - bar) / u;
        tall = H0 >= 606;
        BY = tall ? 118 + Math.min((H0 - 606) * .42, 80) : WIN_BY + (H0 - WIN_H) / 2;
        menuK = 1;
        menuY = Math.max(0, (H0 - WIN_H) * .34);
      }
      px('--bar', bar); px('--side', side * u); px('--sx', sx * u);
      px('--bl', probe.offsetLeft); px('--bt', probe.offsetTop + (land ? 0 : bar)); px('--bw', W); px('--bh', H - (land ? 0 : bar));
      win.classList.toggle('land', land);
      win.classList.toggle('tall', tall);
      win.classList.toggle('snug', side * u < 350); // рядом с кнопками нет места заголовку
      wx = wy = 0;
    }
    function applyGeometry(want, nx, ny) {
      const full = isFull();
      win.classList.toggle('full', full);
      menuY = 0;
      if (full) fillScreen();
      else {
        win.classList.remove('land', 'tall');
        for (const name of ['width', 'height', '--bar', '--side', '--sx', '--bl', '--bt', '--bw', '--bh']) win.style.removeProperty(name);
        u = fitU(want); H0 = WIN_H; BY = WIN_BY; menuK = 1;
        const w = W0 * u, h = windowHeight(u, minimized);
        wx = clamp(nx, 8, Math.max(8, innerWidth - w - 8));
        wy = clamp(ny, 8, Math.max(8, innerHeight - h - 8));
        win.style.setProperty('--x', Math.round(wx) + 'px');
        win.style.setProperty('--y', Math.round(wy) + 'px');
      }
      win.classList.toggle('compact', u * menuK < .8);
      win.classList.toggle('tiny', u * menuK < .56);
      win.style.setProperty('--u', u + 'px');
      win.style.setProperty('--mu', u * menuK + 'px');
      px('--by', BY * u); px('--h0', H0 * u); px('--my', menuY * u);
      win.classList.toggle('cramped', cramped());
      paths = null;
      resizeCanvas();
    }
    function resizeCanvas() {
      dpr = Math.min(3, window.devicePixelRatio || 1);
      const pixel = settings.quality === 'pixel';
      // Во весь экран холст большой: плотность ограничена, а на слабой видеокарте снижается ещё раз.
      const cap = settings.quality === 'high' ? 3.4 : lean ? 1.5 : 2.4;
      const nk = Math.min(u * (pixel ? PIXEL : dpr), pixel ? .8 : cap);
      const pw = Math.round(W0 * nk), ph = Math.round(H0 * nk);
      if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
      cv.classList.toggle('pixel', pixel);
      if (Math.abs(nk - k) > 0.001 || !sprites) { k = nk; spritesDirty = true; }
    }
    const saved = store.get('win', null) || {};
    let wantU = Number.isFinite(saved.u) && saved.u > 0 ? Math.min(saved.u, MAX_U) : 1;
    function fitWindow(x, y) {
      const scale = fitU(wantU), space = innerWidth - W0 * scale;
      const autoX = innerWidth <= 930 ? space / 2 : space - innerWidth * .06;
      applyGeometry(wantU, Number.isFinite(x) ? x : autoX,
        Number.isFinite(y) ? y : (innerHeight - windowHeight(scale, minimized)) / 2);
    }
    fitWindow(saved.x, saved.y);
    const saveWin = () => store.set('win', { x: Math.round(wx), y: Math.round(wy), u: +wantU.toFixed(3) });

    // Перетаскивание за заголовок
    let dragWin = null;
    on(bar, 'pointerdown', (e) => {
      if (e.button !== 0 || dragWin || isFull() || e.target.closest('button')) return;
      dragWin = { id: e.pointerId, dx: e.clientX - wx, dy: e.clientY - wy };
      capture(bar, e); bar.classList.add('drag'); e.preventDefault();
    });
    on(bar, 'pointermove', (e) => { if (dragWin && e.pointerId === dragWin.id) applyGeometry(u, e.clientX - dragWin.dx, e.clientY - dragWin.dy); });
    const endDrag = (e) => { if (dragWin && e.pointerId === dragWin.id) { dragWin = null; bar.classList.remove('drag'); saveWin(); } };
    on(bar, 'pointerup', endDrag); on(bar, 'pointercancel', endDrag); on(bar, 'lostpointercapture', endDrag);
    on(bar, 'dblclick', (e) => { if (!isFull() && !e.target.closest('button')) toggleMin(); });

    // Изменение размера за уголок — пропорционально, чтобы поле оставалось квадратным
    const grip = $('.grip');
    on(grip, 'pointerdown', (e) => { if (e.button !== 0 || dragGrip) return; dragGrip = { id: e.pointerId, x0: e.clientX, y0: e.clientY, u0: u }; capture(grip, e); e.preventDefault(); e.stopPropagation(); });
    on(grip, 'pointermove', (e) => {
      if (!dragGrip || e.pointerId !== dragGrip.id) return;
      const d = Math.max((e.clientX - dragGrip.x0) / W0, (e.clientY - dragGrip.y0) / (WIN_H + BAR));
      applyGeometry(dragGrip.u0 + d, wx, wy);
    });
    const endGrip = (e) => { if (dragGrip && e.pointerId === dragGrip.id) { dragGrip = null; wantU = u; saveWin(); } };
    on(grip, 'pointerup', endGrip); on(grip, 'pointercancel', endGrip); on(grip, 'lostpointercapture', endGrip);
    function refit() {
      if (innerWidth <= 930 && !minimized) fitWindow();
      else fitWindow(wx, wy);
    }
    on(window, 'resize', refit); // окно вернётся к выбранному размеру, когда место появится
    if (window.visualViewport) for (const ev of ['resize', 'scroll']) on(window.visualViewport, ev, () => { if (isFull()) applyGeometry(wantU, wx, wy); });
    function syncFull() {
      const b = $('.fs'), text = settings.full ? 'Играть в окне' : 'Развернуть на весь экран';
      b.setAttribute('aria-label', text); b.title = text; b.classList.toggle('on', settings.full);
    }
    on($('.fs'), 'click', () => {
      settings.full = !settings.full;
      saveSettings(); syncFull();
      if (minimized) toggleMin(); else { fitWindow(saved.x, saved.y); }
      sfx('click');
    });
    syncFull();

    function toggleMin() {
      closeBrief();
      minimized = !minimized;
      syncAudio();
      if (minimized) beforeMin = shadow.activeElement;
      win.classList.toggle('min', minimized);
      if (minimized && settings.full) { wx = innerWidth; wy = innerHeight; } // значок уходит в угол и не закрывает заставку
      $('.mn').setAttribute('aria-label', minimized ? 'Развернуть' : 'Свернуть');
      $('.mn').title = minimized ? 'Развернуть' : 'Свернуть';
      applyGeometry(wantU, wx, wy);
      if (minimized) {
        drag = null;
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        $('.mn').focus({ preventScroll: true });
      } else {
        if (beforeMin !== $('.mn')) focusScreen(screen, beforeMin);
        wake();
      }
    }
    on($('.mn'), 'click', toggleMin);
    on($('.cls'), 'click', () => destroy());
    function syncAudio() {
      const soundOn = settings.sound;
      if (soundOn && !audio) audio = createAudio(settings);
      audio?.enable(soundOn && !minimized && !document.hidden);
      const b = $('.snd');
      b.classList.toggle('on', soundOn); b.setAttribute('aria-pressed', String(soundOn));
      b.setAttribute('aria-label', soundOn ? 'Выключить звук' : 'Включить звук');
      b.innerHTML = soundOn ? ICON.sndOn : ICON.sndOff;
      $('.sw.sound').setAttribute('aria-checked', String(soundOn));
    }
    for (const button of $$('.snd, .sw.sound')) on(button, 'click', () => {
      settings.sound = !settings.sound;
      saveSettings(); syncAudio();
      if (settings.sound) sfx('click');
    });

    // ----- Спрайты: рисуются программно один раз под текущий масштаб -----
    function mk(w, h) { const c = document.createElement('canvas'); c.width = Math.max(1, Math.ceil(w)); c.height = Math.max(1, Math.ceil(h)); return c; }
    function gemSprite(shape, p, S) {
      const c = mk(S, S), g = c.getContext('2d');
      g.translate(S / 2, S / 2); drawGem(g, shape, p, S / SPR * 0.43);
      return c;
    }
    function shineFrames(shape, S) {
      const out = [];
      for (let f = 0; f < 10; f++) {
        const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.43;
        g.translate(S / 2, S / 2);
        if (cuts.naturalWidth) paintCut(g, shape, R);
        else { poly(g, SHAPES[shape], R); g.fillStyle = '#fff'; g.fill(); }
        g.globalCompositeOperation = 'source-in'; g.rotate(-0.65);
        const pos = (-1.5 + 3 * f / 9) * R, gr = g.createLinearGradient(pos - R * 0.4, 0, pos + R * 0.4, 0);
        gr.addColorStop(0, 'rgba(255,255,255,0)'); gr.addColorStop(0.5, 'rgba(255,255,255,.8)'); gr.addColorStop(1, 'rgba(255,255,255,0)');
        g.fillStyle = gr; g.fillRect(-R * 2, -R * 2, R * 4, R * 4);
        out.push(c);
      }
      return out;
    }
    // Один раз подгоняем рендеры Blender под фактическую плотность экрана.
    // В оправу ракеты и бомбы вставляем тот же самоцвет, что и на поле.
    function atlasSprite(col, row, S, crop = 1) {
      const c = mk(S, S), g = c.getContext('2d');
      const tile = bonusAtlas.naturalWidth / 6, d = tile * crop, margin = (tile - d) / 2;
      g.imageSmoothingQuality = 'high';
      // Оставляем запас под пламя и кольцо усиления у носа и хвоста ракеты.
      if (row === 0) { g.translate(S * .045, 0); g.scale(.91, 1); }
      g.save();
      g.shadowColor = row < 3 ? PAL[col].glow + '91' : '#040620ad';
      g.shadowBlur = S * (row < 3 ? .07 : .025);
      g.drawImage(bonusAtlas, col * tile + margin, row * tile + margin, d, d, 0, 0, S, S);
      g.restore();
      if (row === 0 || row === 1) {
        g.translate(S * (row ? .5 : .485), S * (row ? .56 : .5));
        drawGem(g, col, PAL[col], S * (row ? .118 : .058));
      }
      return c;
    }
    function rocketSprite(p, S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.45;
      g.translate(S / 2, S / 2);
      g.save(); g.shadowColor = p.glow; g.shadowBlur = R * 0.45;
      // хвостовые стабилизаторы
      g.fillStyle = p.dark;
      g.beginPath(); g.moveTo(-0.45 * R, -0.18 * R); g.lineTo(-0.85 * R, -0.52 * R); g.lineTo(-0.78 * R, -0.12 * R); g.closePath(); g.fill();
      g.beginPath(); g.moveTo(-0.45 * R, 0.18 * R); g.lineTo(-0.85 * R, 0.52 * R); g.lineTo(-0.78 * R, 0.12 * R); g.closePath(); g.fill();
      // корпус
      const bg = g.createLinearGradient(0, -0.26 * R, 0, 0.26 * R);
      bg.addColorStop(0, '#ffffff'); bg.addColorStop(0.5, '#dfe5f5'); bg.addColorStop(1, '#8b95bd');
      g.beginPath(); g.moveTo(-0.7 * R, -0.25 * R); g.lineTo(0.4 * R, -0.25 * R); g.quadraticCurveTo(0.95 * R, -0.12 * R, 1.0 * R, 0); g.quadraticCurveTo(0.95 * R, 0.12 * R, 0.4 * R, 0.25 * R); g.lineTo(-0.7 * R, 0.25 * R); g.closePath();
      g.fillStyle = bg; g.fill(); g.restore();
      // нос и полосы цвета кристалла
      g.save(); g.clip();
      const ng = g.createLinearGradient(0, -0.26 * R, 0, 0.26 * R); ng.addColorStop(0, p.light); ng.addColorStop(0.5, p.base); ng.addColorStop(1, p.dark);
      g.fillStyle = ng; g.fillRect(0.45 * R, -R, R, 2 * R); g.fillRect(-0.32 * R, -R, 0.16 * R, 2 * R); g.fillRect(-0.62 * R, -R, 0.12 * R, 2 * R);
      g.restore();
      g.beginPath(); g.moveTo(-0.7 * R, -0.25 * R); g.lineTo(0.4 * R, -0.25 * R); g.quadraticCurveTo(0.95 * R, -0.12 * R, 1.0 * R, 0); g.quadraticCurveTo(0.95 * R, 0.12 * R, 0.4 * R, 0.25 * R); g.lineTo(-0.7 * R, 0.25 * R); g.closePath();
      g.strokeStyle = 'rgba(30,20,70,.75)'; g.lineWidth = R * 0.05; g.stroke();
      // иллюминатор
      g.beginPath(); g.arc(0.14 * R, 0, 0.12 * R, 0, Math.PI * 2);
      const wg = g.createRadialGradient(0.1 * R, -0.04 * R, 0, 0.14 * R, 0, 0.12 * R); wg.addColorStop(0, '#e9fbff'); wg.addColorStop(1, '#2a6fd6');
      g.fillStyle = wg; g.fill(); g.strokeStyle = '#5c6790'; g.lineWidth = R * 0.04; g.stroke();
      // сопло
      g.fillStyle = '#4b4f6a'; g.fillRect(-0.82 * R, -0.16 * R, 0.13 * R, 0.32 * R);
      g.fillStyle = 'rgba(255,255,255,.55)'; g.fillRect(-0.6 * R, -0.2 * R, 0.95 * R, 0.05 * R);
      return c;
    }
    function propBlades(p, S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.46;
      g.translate(S / 2, S / 2);
      g.shadowColor = p.glow; g.shadowBlur = R * 0.35;
      for (let q = 0; q < 4; q++) {
        g.save(); g.rotate(q * Math.PI / 2 + Math.PI / 4);
        const bg = g.createLinearGradient(-0.3 * R, 0, 0.3 * R, 0); bg.addColorStop(0, p.light); bg.addColorStop(0.5, p.base); bg.addColorStop(1, p.dark);
        g.beginPath(); g.moveTo(0, -0.1 * R); g.bezierCurveTo(0.42 * R, -0.35 * R, 0.36 * R, -0.95 * R, 0, -0.98 * R); g.bezierCurveTo(-0.3 * R, -0.95 * R, -0.25 * R, -0.35 * R, 0, -0.1 * R);
        g.fillStyle = bg; g.fill(); g.shadowBlur = 0; g.strokeStyle = p.dark; g.lineWidth = R * 0.05; g.stroke();
        g.beginPath(); g.moveTo(-0.05 * R, -0.3 * R); g.quadraticCurveTo(-0.12 * R, -0.65 * R, -0.04 * R, -0.85 * R); g.strokeStyle = 'rgba(255,255,255,.6)'; g.lineWidth = R * 0.06; g.lineCap = 'round'; g.stroke();
        g.restore();
      }
      return c;
    }
    function hubSprite(S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.46;
      g.translate(S / 2, S / 2);
      const hg = g.createRadialGradient(-0.06 * R, -0.08 * R, 0, 0, 0, 0.24 * R); hg.addColorStop(0, '#fff7c0'); hg.addColorStop(0.6, '#ffc61f'); hg.addColorStop(1, '#a65a00');
      g.beginPath(); g.arc(0, 0, 0.22 * R, 0, Math.PI * 2); g.fillStyle = hg; g.fill(); g.strokeStyle = '#7a3b00'; g.lineWidth = R * 0.04; g.stroke();
      return c;
    }
    function bombSprite(p, S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.44;
      g.translate(S / 2, S / 2 + 0.06 * R);
      g.save(); g.shadowColor = p.glow; g.shadowBlur = R * 0.55;
      const bg = g.createRadialGradient(-0.25 * R, -0.3 * R, 0.05 * R, 0, 0, 0.78 * R);
      bg.addColorStop(0, '#7b7fc0'); bg.addColorStop(0.35, '#2c2766'); bg.addColorStop(1, '#07051a');
      g.beginPath(); g.arc(0, 0.04 * R, 0.72 * R, 0, Math.PI * 2); g.fillStyle = bg; g.fill(); g.restore();
      g.beginPath(); g.arc(0, 0.04 * R, 0.66 * R, 0.1 * Math.PI, 0.75 * Math.PI); g.strokeStyle = p.glow; g.lineWidth = R * 0.08; g.globalAlpha = 0.85; g.stroke(); g.globalAlpha = 1;
      // цветная вставка — по ней видно цвет бомбы
      g.save(); g.translate(0.02 * R, 0.12 * R); drawGem(g, PAL.indexOf(p), p, 0.27 * R); g.restore();
      g.beginPath(); g.ellipse(-0.3 * R, -0.33 * R, 0.2 * R, 0.11 * R, -0.7, 0, Math.PI * 2); g.fillStyle = 'rgba(255,255,255,.55)'; g.fill();
      g.save(); g.translate(0.38 * R, -0.55 * R); g.rotate(0.7);
      g.fillStyle = '#8e93b5'; g.fillRect(-0.14 * R, -0.1 * R, 0.28 * R, 0.2 * R); g.fillStyle = '#c8cce4'; g.fillRect(-0.14 * R, -0.1 * R, 0.28 * R, 0.05 * R); g.restore();
      g.beginPath(); g.moveTo(0.46 * R, -0.66 * R); g.quadraticCurveTo(0.7 * R, -0.95 * R, 0.62 * R, -1.08 * R); g.strokeStyle = '#e9d3a0'; g.lineWidth = R * 0.07; g.lineCap = 'round'; g.stroke();
      return c;
    }
    function megaFacets(S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S / SPR * 0.42;
      g.translate(S / 2, S / 2);
      const ring = circ(10, R, 0), inner = circ(5, R * 0.48, Math.PI / 10);
      for (let i = 0; i < 10; i++) {
        const a = ring[i], b = ring[(i + 1) % 10], m = inner[Math.floor(i / 2)];
        g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.lineTo(m[0], m[1]); g.closePath();
        g.fillStyle = i % 2 ? 'rgba(255,255,255,.22)' : 'rgba(20,0,60,.18)'; g.fill(); g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = R * 0.025; g.stroke();
      }
      g.beginPath(); inner.forEach(([a, b], i) => (i ? g.lineTo(a, b) : g.moveTo(a, b))); g.closePath(); g.fillStyle = 'rgba(255,255,255,.28)'; g.fill(); g.stroke();
      return c;
    }
    function glowSprite(col) {
      const c = mk(64, 64), g = c.getContext('2d'), gr = g.createRadialGradient(32, 32, 0, 32, 32, 32);
      gr.addColorStop(0, 'rgba(255,255,255,1)'); gr.addColorStop(0.22, col); gr.addColorStop(0.55, col.replace('rgb', 'rgba').replace(')', ',.25)')); gr.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = gr; g.fillRect(0, 0, 64, 64);
      return c;
    }
    function rr(g, x0, y0, w, h, r) { g.beginPath(); g.roundRect ? g.roundRect(x0, y0, w, h, r) : g.rect(x0, y0, w, h); }
    function iceSprite(lv, S) {
      const c = mk(S, S), g = c.getContext('2d'), m = S * 0.05, w = S - m * 2;
      rr(g, m, m, w, w, S * 0.16);
      const gr = g.createLinearGradient(0, m, 0, S - m);
      gr.addColorStop(0, lv > 1 ? 'rgba(225,248,255,.78)' : 'rgba(200,238,255,.5)'); gr.addColorStop(1, lv > 1 ? 'rgba(120,190,255,.62)' : 'rgba(110,180,255,.32)');
      g.fillStyle = gr; g.fill();
      g.strokeStyle = lv > 1 ? 'rgba(240,252,255,.95)' : 'rgba(220,246,255,.75)'; g.lineWidth = S * (lv > 1 ? 0.05 : 0.03); g.stroke();
      g.save(); g.clip();
      g.fillStyle = 'rgba(255,255,255,.35)'; g.beginPath(); g.moveTo(m, S * 0.42); g.lineTo(S * 0.42, m); g.lineTo(S * 0.58, m); g.lineTo(m, S * 0.58); g.closePath(); g.fill();
      g.strokeStyle = 'rgba(255,255,255,.55)'; g.lineWidth = S * 0.015;
      const cr = lv > 1 ? [[0.2, 0.75, 0.45, 0.6, 0.55, 0.85], [0.7, 0.2, 0.62, 0.42, 0.85, 0.5], [0.3, 0.3, 0.42, 0.45]] : [[0.65, 0.7, 0.78, 0.86]];
      for (const l of cr) { g.beginPath(); g.moveTo(l[0] * S, l[1] * S); for (let q = 2; q < l.length; q += 2) g.lineTo(l[q] * S, l[q + 1] * S); g.stroke(); }
      if (lv > 1) for (let q = 0; q < 14; q++) { g.fillStyle = 'rgba(255,255,255,.5)'; g.beginPath(); g.arc(rnd(0.1, 0.9) * S, rnd(0.1, 0.9) * S, S * rnd(0.008, 0.02), 0, Math.PI * 2); g.fill(); }
      g.restore();
      return c;
    }
    function lockSprite(S) {
      const c = mk(S, S), g = c.getContext('2d');
      const link = (cx, cy, ang) => { g.save(); g.translate(cx, cy); g.rotate(ang); g.beginPath(); g.ellipse(0, 0, S * 0.075, S * 0.045, 0, 0, Math.PI * 2);
        g.strokeStyle = '#4b4f68'; g.lineWidth = S * 0.04; g.stroke(); g.strokeStyle = '#d9deef'; g.lineWidth = S * 0.022; g.stroke(); g.restore(); };
      for (const dir of [1, -1]) for (let q = 0; q <= 6; q++) { const t = q / 6; link(S * (0.08 + 0.84 * t), S * (dir > 0 ? 0.08 + 0.84 * t : 0.92 - 0.84 * t), dir * Math.PI / 4 + (q % 2 ? Math.PI / 2 : 0)); }
      g.save(); g.translate(S * 0.5, S * 0.56);
      g.beginPath(); g.arc(0, -S * 0.07, S * 0.075, Math.PI, 0); g.strokeStyle = '#8d6a1e'; g.lineWidth = S * 0.04; g.stroke();
      const lg = g.createLinearGradient(0, -S * 0.06, 0, S * 0.12); lg.addColorStop(0, '#ffe27a'); lg.addColorStop(1, '#c47d00');
      rr(g, -S * 0.11, -S * 0.07, S * 0.22, S * 0.18, S * 0.04); g.fillStyle = lg; g.fill(); g.strokeStyle = '#7a4a00'; g.lineWidth = S * 0.02; g.stroke();
      g.fillStyle = '#5a3400'; g.beginPath(); g.arc(0, 0, S * 0.025, 0, Math.PI * 2); g.fill(); g.fillRect(-S * 0.01, 0, S * 0.02, S * 0.06);
      g.restore();
      return c;
    }
    function stoneSprite(lv, S) {
      const c = mk(S, S), g = c.getContext('2d'), R = S * 0.46;
      g.translate(S / 2, S / 2);
      const pts = [[-0.95, -0.55], [-0.55, -0.95], [0.5, -0.92], [0.95, -0.5], [0.92, 0.55], [0.55, 0.95], [-0.5, 0.92], [-0.93, 0.5]];
      const base = { base: lv > 1 ? '#6b5a9c' : '#7d6ca8', light: '#c9bdf0', dark: '#2c2150' };
      g.save(); g.shadowColor = 'rgba(0,0,0,.55)'; g.shadowBlur = R * 0.2; g.shadowOffsetY = R * 0.08; poly(g, pts, R); g.fillStyle = base.dark; g.fill(); g.restore();
      const tab = pts.map(([a, b]) => [a * 0.62, b * 0.62 - 0.04]);
      for (let i = 0; i < 8; i++) {
        const P = pts[i], P2 = pts[(i + 1) % 8], Q = tab[i], Q2 = tab[(i + 1) % 8], M = [(P[0] + P2[0]) / 2, (P[1] + P2[1]) / 2], l = Math.hypot(M[0], M[1]);
        g.beginPath(); g.moveTo(P[0] * R, P[1] * R); g.lineTo(P2[0] * R, P2[1] * R); g.lineTo(Q2[0] * R, Q2[1] * R); g.lineTo(Q[0] * R, Q[1] * R); g.closePath();
        g.fillStyle = shade(base, (M[0] / l) * -0.55 + (M[1] / l) * -0.83); g.fill();
      }
      poly(g, tab, R); const tg = g.createLinearGradient(-R * 0.5, -R * 0.5, R * 0.5, R * 0.5); tg.addColorStop(0, '#a796d6'); tg.addColorStop(1, base.base); g.fillStyle = tg; g.fill();
      poly(g, pts, R); textureStone(g, -R, -R, R * 2, .74);
      g.strokeStyle = '#1f1640'; g.lineWidth = R * 0.06; g.stroke();
      if (lv > 1) { // металлические скобы — крепкий камень
        g.strokeStyle = '#c9cfe6'; g.lineWidth = R * 0.14; g.beginPath(); g.moveTo(-0.62 * R, -0.62 * R); g.lineTo(0.62 * R, 0.62 * R); g.moveTo(0.62 * R, -0.62 * R); g.lineTo(-0.62 * R, 0.62 * R); g.stroke();
        g.strokeStyle = '#5c6283'; g.lineWidth = R * 0.04; g.stroke();
        for (const [a, b] of [[-0.62, -0.62], [0.62, 0.62], [0.62, -0.62], [-0.62, 0.62]]) { g.beginPath(); g.arc(a * R, b * R, R * 0.07, 0, Math.PI * 2); g.fillStyle = '#eef1fb'; g.fill(); }
      } else {
        g.strokeStyle = 'rgba(20,10,40,.8)'; g.lineWidth = R * 0.05; g.beginPath(); g.moveTo(-0.1 * R, -0.85 * R); g.lineTo(0.05 * R, -0.3 * R); g.lineTo(-0.2 * R, 0.1 * R); g.lineTo(0.15 * R, 0.5 * R); g.moveTo(0.05 * R, -0.3 * R); g.lineTo(0.5 * R, -0.15 * R); g.stroke();
      }
      g.beginPath(); g.ellipse(-0.35 * R, -0.45 * R, 0.25 * R, 0.1 * R, -0.6, 0, Math.PI * 2); g.fillStyle = 'rgba(255,255,255,.25)'; g.fill();
      return c;
    }
    const holeAt = (r, c) => r < 0 || c < 0 || r >= NN || c >= NN || !!cellObs[r * NN + c]?.hole;
    // Силуэт поля: целые клетки с запасом pad. Вырезы остаются снаружи.
    function outline(pad, radius, top = BY) {
      const p = new Path2D();
      for (let i = 0; i < NN * NN; i++) {
        const [r, c] = rc(i);
        if (holeAt(r, c)) continue;
        // К целому соседу клетка дотягивается вплотную, скругление остаётся только на краю.
        const a = [holeAt(r - 1, c), holeAt(r, c + 1), holeAt(r + 1, c), holeAt(r, c - 1)].map((edge) => edge ? pad : 1);
        const box = [BX + c * CS - a[3], top + r * CS - a[0], CS + a[3] + a[1], CS + a[0] + a[2]];
        const round = [[0, 3], [0, 1], [2, 1], [2, 3]].map(([p1, p2]) => a[p1] > 1 && a[p2] > 1 ? radius : 0);
        if (p.roundRect) p.roundRect(...box, round); else p.rect(...box);
      }
      return p;
    }
    const board = () => paths ||= { clip: outline(2, 10), frame: outline(7, 14) };
    const PANEL = 24;
    function boardPanel() {
      const c = mk(W0 * k, (BS + PANEL * 2) * k), g = c.getContext('2d'), [cellA, cellB, frame] = THEMES[theme];
      g.scale(k, k);
      g.save(); g.shadowColor = 'rgba(3,6,16,.6)'; g.shadowBlur = 14 * k; g.shadowOffsetY = 5 * k;
      g.fillStyle = frame; g.fill(outline(8, 15, PANEL)); g.restore();
      g.fillStyle = mix(frame, '#0b1020', .55); g.fill(outline(6.6, 14, PANEL));
      g.fillStyle = '#0c1120'; g.fill(outline(3, 11, PANEL));
      for (let r = 0; r < NN; r++) for (let cc = 0; cc < NN; cc++) {
        if (holeAt(r, cc)) continue;
        const x0 = BX + cc * CS + 1.5, y0 = PANEL + r * CS + 1.5, w = CS - 3, odd = (r + cc) % 2;
        rr(g, x0, y0, w, w, 8);
        const cg = g.createLinearGradient(0, y0, 0, y0 + w);
        cg.addColorStop(0, mix(odd ? cellA : cellB, '#ffffff', .05));
        cg.addColorStop(1, mix(odd ? cellA : cellB, '#000000', .2));
        g.fillStyle = cg; g.fill();
        textureStone(g, BX, PANEL, BS, .44);
        g.strokeStyle = mix(frame, cellB, .55); g.stroke();
      }
      if (gameGoals?.relics) for (let cc = 0; cc < NN; cc++) { // куда спускать фонари
        let r = NN - 1; while (r >= 0 && holeAt(r, cc)) r--;
        const cx = BX + (cc + .5) * CS, y = PANEL + (r + 1) * CS + 3.5;
        g.fillStyle = '#ffd877'; g.beginPath(); g.moveTo(cx - 9, y - 3); g.lineTo(cx + 9, y - 3); g.lineTo(cx, y + 5); g.closePath(); g.fill();
      }
      return c;
    }
    function freshPanel() { if (!sprites) return; sprites.panel.width = 0; sprites.panel = boardPanel(); }
    function storySprite(col, S, scale) {
      const c = mk(S, S), g = c.getContext('2d'), D = S * scale;
      g.imageSmoothingQuality = 'high';
      if (story.naturalWidth) g.drawImage(story, col * 192, 0, 192, 192, (S - D) / 2, (S - D) / 2, D, D);
      else { // без атласа остаётся понятная цветная фишка
        g.translate(S / 2, S / 2); g.fillStyle = ['#ffc85a', '#5b2a92', '#a9c7e8'][col];
        g.beginPath(); g.arc(0, 0, S * .3, 0, 6.29); g.fill();
        g.strokeStyle = '#fff'; g.lineWidth = S * .03; g.stroke();
      }
      return c;
    }
    // Декоративный кристалл-призма для фона
    function prism(g, cx, by, w, h, ang, p) {
      g.save(); g.translate(cx, by); g.rotate(ang);
      g.shadowColor = p.glow; g.shadowBlur = w * 0.9;
      const top = -h, sh = -h * 0.72;
      g.beginPath(); g.moveTo(-w / 2, 0); g.lineTo(-w / 2, sh); g.lineTo(0, top); g.lineTo(w / 2, sh); g.lineTo(w / 2, 0); g.closePath(); g.fillStyle = p.dark; g.fill();
      g.shadowBlur = 0;
      g.beginPath(); g.moveTo(-w / 2, 0); g.lineTo(-w / 2, sh); g.lineTo(0, top); g.lineTo(-w * 0.08, sh); g.lineTo(-w * 0.08, 0); g.closePath(); g.fillStyle = mix(p.base, p.dark, 0.25); g.fill();
      g.beginPath(); g.moveTo(-w * 0.08, 0); g.lineTo(-w * 0.08, sh); g.lineTo(0, top); g.lineTo(w * 0.22, sh); g.lineTo(w * 0.22, 0); g.closePath();
      const lg = g.createLinearGradient(0, top, 0, 0); lg.addColorStop(0, p.light); lg.addColorStop(1, p.base); g.fillStyle = lg; g.fill();
      g.beginPath(); g.moveTo(w * 0.22, 0); g.lineTo(w * 0.22, sh); g.lineTo(0, top); g.lineTo(w / 2, sh); g.lineTo(w / 2, 0); g.closePath(); g.fillStyle = mix(p.base, p.light, 0.25); g.fill();
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1; g.beginPath(); g.moveTo(-w * 0.08, -2); g.lineTo(-w * 0.08, sh); g.lineTo(0, top); g.stroke();
      g.restore();
    }
    const CRYS = [
      { base: '#498d98', light: '#d6fff0', dark: '#1a3f59', glow: '#74cbbd' },
      { base: '#5176b1', light: '#c0d8fb', dark: '#263452', glow: '#819cdc' },
      { base: '#8b75ac', light: '#e8d9ed', dark: '#3b335e', glow: '#9c89cc' },
    ];
    function background(menu) {
      const c = mk(W0 * k, WIN_H * k), g = c.getContext('2d');
      g.scale(k, k);
      const bg = g.createRadialGradient(W0 * .46, 123, 21, W0 / 2, 235, 356);
      bg.addColorStop(0, menu ? '#2b455a' : '#222d46'); bg.addColorStop(.47, '#19253b'); bg.addColorStop(1, '#101624');
      g.fillStyle = bg; g.fillRect(0, 0, W0, WIN_H);
      if (!menu) return c;
      const strata = [
        ['#1c2a3e', [[0, 66], [71, 155], [36, 306], [0, 418]]],
        ['#1d2e45', [[440, 27], [365, 147], [393, 232], [440, 299]]],
        ['#142235', [[0, 217], [66, 337], [39, 423], [0, 478]]],
        ['#172638', [[440, 196], [396, 310], [373, 389], [440, 475]]],
      ];
      for (const [fill, points] of strata) {
        poly(g, points, 1); g.fillStyle = fill; g.fill();
        g.strokeStyle = '#344359'; g.lineWidth = .75; g.stroke();
      }
      g.globalAlpha = .57;
      const veins = [[0, 375, 29, 126, -.40, 1], [27, 382, 22, 84, .31, 0],
        [429, 405, 31, 123, .34, 2], [401, 405, 20, 67, -.48, 0]];
      for (const [cx, by, w, h, a, p] of veins) prism(g, cx, by, w, h, a, CRYS[p]);
      g.globalAlpha = 1;
      g.strokeStyle = '#88abb947'; g.lineWidth = 1;
      for (const [rx, ry, angle] of [[112, 55, -.29], [126, 68, .22]]) {
        g.beginPath(); g.ellipse(W0 / 2, 115, rx, ry, angle, 0, Math.PI * 2); g.stroke();
      }
      const dust = ENG.makeRng(7);
      for (let q = 0; q < 30; q++) {
        g.fillStyle = `rgba(213,244,243,${.15 + dust.next() * .3})`;
        g.beginPath(); g.arc(75 + dust.next() * 290, 20 + dust.next() * 160, .45 + dust.next() * 1.05, 0, Math.PI * 2); g.fill();
      }
      return c;
    }
    function buildSprites() {
      freeSprites();
      const S = Math.ceil(CS * SPR * k), C = Math.ceil(CS * k);
      const baked = bonusAtlas.complete && bonusAtlas.naturalWidth > 0;
      sprites = {
        gem: PAL.map((p, i) => gemSprite(i, p, S)),
        shine: PAL.map((p, i) => shineFrames(i, S)),
        rocket: PAL.map((p, i) => baked ? atlasSprite(i, 0, S) : rocketSprite(p, S)),
        blades: PAL.map((p, i) => baked ? atlasSprite(i, 2, S) : propBlades(p, S)),
        hub: baked ? atlasSprite(0, 3, S) : hubSprite(S),
        bomb: PAL.map((p, i) => baked ? atlasSprite(i, 1, S) : bombSprite(p, S)),
        mega: baked ? atlasSprite(1, 3, S) : null,
        facets: baked ? null : megaFacets(S),
        glow: [...PAL.map((p) => mix(p.glow, p.glow, 0)), ...EXTRA.map((e) => mix(e, e, 0))].map(glowSprite),
        ice: [null, iceSprite(1, C), iceSprite(2, C)],
        lock: baked ? atlasSprite(4, 3, C, .72) : lockSprite(C),
        stone: baked ? [null, atlasSprite(2, 3, C, 2/3), atlasSprite(3, 3, C, 2/3)] : [null, stoneSprite(1, C), stoneSprite(2, C)],
        relic: storySprite(0, S, .84), gloom: storySprite(1, S, .82), hammer: storySprite(2, S, 1),
        panel: boardPanel(),
        ...(isFull() ? {} : { bgMenu: background(true), bgGame: background(false) }),
      };
      icons = null;
      spritesDirty = false;
    }
    function freeSprites() {
      if (!sprites) return;
      const kill = (c) => { if (c && c.getContext) { c.width = 0; c.height = 0; } else if (Array.isArray(c)) c.forEach(kill); };
      Object.values(sprites).forEach(kill);
      sprites = null;
    }
    // Иконки для DOM (цели уровня) — из тех же спрайтов
    function getIcons() {
      if (!sprites) buildSprites();
      if (icons) return icons;
      const at = (src, sz = 64, crop = 1) => { const c = mk(sz, sz), g = c.getContext('2d'); const s = src.width * crop; g.drawImage(src, (src.width - s) / 2, (src.height - s) / 2, s, s, 0, 0, sz, sz); return c.toDataURL(); };
      icons = { gem: sprites.gem.map((s) => at(s, 64, 0.72)), ice: at(sprites.ice[2]), lock: at(sprites.lock, 64, 0.55), stone: at(sprites.stone[2], 64, 0.9), relic: at(sprites.relic, 64, .6), gloom: at(sprites.gloom, 64, .6), hammer: at(sprites.hammer, 64, .78), score: 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><path d="M50 5l12.6 30 32.4 2.7-24.6 21.2 7.5 31.6L50 73.6 22.1 90.5l7.5-31.6L5 37.7l32.4-2.7z" fill="#ffd23a" stroke="#a65a00" stroke-width="6" stroke-linejoin="round"/></svg>') };
      return icons;
    }

    // ----- Видимое состояние поля -----
    let g = null; // текущая партия движка
    const views = new Map();
    const disp = { score: 0, moves: 0, relics: 0, collected: [0, 0, 0, 0, 0, 0] };
    let shownScore = 0;
    const fxList = [], parts = [], pool = [], popups = [];
    let vis = 0; // визуальное время (мс), замедляется в «слоу-мо», стоит на паузе
    let timeScale = 1, slowUntil = 0, shakeAmp = 0, shakeUntil = 0, shakeDur = 1, flashA = 0, dimA = 0, dimUntil = 0, dimCell = -1;
    let autoDrop = 0, frameAvg = 16.7, slowFrames = 0, testSpeed = 1;
    const timers = [];
    const after = (ms, fn) => timers.push({ at: vis + ms, fn });
    const reduce = () => settings.reduce;
    const qf = () => ({ high: 1, mid: 0.65, low: 0.42, pixel: 0.3 }[settings.quality] || 0.42) * (autoDrop ? 0.6 / autoDrop : 1) * (reduce() ? 0.6 : 1);
    const pmax = () => Math.round(900 * qf());

    function makeView(p, i, fromRow) {
      const [r, c] = rc(i);
      const v = { id: p.id, kind: p.kind, color: p.color, up: p.up || 0, x: c, y: fromRow ?? r, tw: null, ph: Math.random(), born: vis, die: 0, toward: -1, flash: 0, land: 0, shards: false };
      views.set(p.id, v);
      return v;
    }
    function tween(v, x1, y1, dur, kind, delay = 0) { v.tw = { x0: v.x, y0: v.y, x1, y1, t0: vis + delay, dur, kind }; }
    function syncFromEngine(intro) {
      views.clear();
      cellObs = g.cells.map((c) => ({ ice: c.ice, lock: c.lock, stone: c.stone, gloom: c.gloom, hole: c.hole, shake: 0 }));
      gameGoals = g.level.goals;
      paths = null; freshPanel();
      let maxEnd = 0;
      g.cells.forEach((c, i) => {
        if (!c.piece) return;
        const [r, cc] = rc(i);
        const v = makeView(c.piece, i, intro ? r - NN - 1 - ((NN - 1 - r) * 0.12) : r);
        if (intro) { const delay = (NN - 1 - r) * 55 + cc * 22 + 120, dur = 160 * Math.sqrt(NN + 1) + 90; tween(v, cc, r, dur, 'fall', delay); maxEnd = Math.max(maxEnd, delay + dur); }
      });
      disp.score = g.score; disp.moves = g.moves; disp.relics = g.relics; disp.collected = g.collected.slice();
      return maxEnd;
    }
    // Страховка: после всех анимаций картинка совпадает с движком
    function reconcile() {
      const seen = new Set();
      g.cells.forEach((c, i) => {
        cellObs[i].ice = c.ice; cellObs[i].lock = c.lock; cellObs[i].stone = c.stone; cellObs[i].gloom = c.gloom;
        if (!c.piece) return;
        seen.add(c.piece.id);
        let v = views.get(c.piece.id);
        if (!v || v.die) v = makeView(c.piece, i);
        const [r, cc] = rc(i);
        v.kind = c.piece.kind; v.color = c.piece.color; v.up = c.piece.up || 0;
        if (!v.tw) { v.x = cc; v.y = r; }
      });
      for (const [id, v] of views) if (!seen.has(id) && !v.die) views.delete(id);
      disp.score = g.score; disp.moves = g.moves; disp.relics = g.relics; disp.collected = g.collected.slice();
    }

    // ----- Частицы (пул без выделения памяти в кадре) -----
    function emit(type, px, py, vx, vy, life, size, col, grav = 0, essential = false) {
      if (parts.length >= (essential ? 1400 : pmax())) return;
      const p = pool.pop() || {};
      p.type = type; p.x = px; p.y = py; p.vx = vx; p.vy = vy; p.life = life; p.max = life; p.size = size; p.col = col; p.g = grav; p.rot = Math.random() * 6.28; p.vr = rnd(-10, 10);
      parts.push(p);
    }
    function shatter(px, py, col, n = 1) {
      const q = qf(), cnt = Math.max(3, Math.round(10 * q * n));
      for (let s = 0; s < cnt; s++) { const a = Math.random() * 6.28, sp = rnd(80, 230); emit(0, px, py, Math.cos(a) * sp, Math.sin(a) * sp - 60, rnd(0.4, 0.7), rnd(3.5, 7), col, 520); }
      for (let s = 0; s < Math.round(6 * q * n); s++) { const a = Math.random() * 6.28, sp = rnd(30, 140); emit(1, px, py, Math.cos(a) * sp, Math.sin(a) * sp, rnd(0.25, 0.5), rnd(12, 22), col, 60); }
      emit(1, px, py, 0, 0, 0.2, 54, 6, 0, true);
    }
    function sparks(px, py, col, n, speed = 160, life = 0.55, size = 16) {
      const cnt = Math.round(n * qf());
      for (let s = 0; s < cnt; s++) { const a = Math.random() * 6.28, sp = rnd(speed * 0.3, speed); emit(1, px, py, Math.cos(a) * sp, Math.sin(a) * sp, rnd(life * 0.6, life), rnd(size * 0.6, size), col, 90); }
    }
    function updateParts(dt) {
      for (let q = parts.length - 1; q >= 0; q--) {
        const p = parts[q];
        p.life -= dt;
        if (p.life <= 0) { pool.push(p); parts[q] = parts[parts.length - 1]; parts.pop(); continue; }
        const drag = 1 - Math.min(0.9, 1.8 * dt);
        p.vx *= drag; p.vy = p.vy * drag + p.g * dt; p.x += p.vx * dt; p.y += p.vy * dt; p.rot += p.vr * dt;
      }
    }
    function drawParts() {
      for (const p of parts) {
        if (p.type !== 0 && p.type !== 3) continue;
        const a = p.life / p.max;
        x.globalAlpha = a;
        if (p.type === 0) {
          x.save(); x.translate(p.x, p.y); x.rotate(p.rot); x.fillStyle = a > 0.5 ? lightOf(p.col) : colorOf(p.col);
          x.beginPath(); x.moveTo(0, -p.size); x.lineTo(p.size * 0.7, p.size * 0.6); x.lineTo(-p.size * 0.6, p.size * 0.4); x.closePath(); x.fill(); x.restore();
        } else { // мягкая пыль
          const d = p.size * (3.2 - a * 1.4); x.globalAlpha = a * 0.45; x.drawImage(sprites.glow[p.col], p.x - d / 2, p.y - d / 2, d, d);
        }
      }
      x.globalCompositeOperation = 'lighter';
      for (const p of parts) {
        if (p.type !== 1 && p.type !== 2) continue;
        const a = p.life / p.max, s = p.size * (p.type === 2 ? 1 : 0.5 + a * 0.5);
        x.globalAlpha = Math.min(1, a * 1.4);
        if (p.type === 1) x.drawImage(sprites.glow[p.col], p.x - s / 2, p.y - s / 2, s, s);
        else star4(x, p.x, p.y, s * (0.4 + 0.6 * Math.sin(a * Math.PI)), 1);
      }
      x.globalCompositeOperation = 'source-over'; x.globalAlpha = 1;
    }
    // Близкие по месту и времени очки сливаются в одно растущее число — без столбиков из цифр
    function popup(px, py, pts) {
      px = clamp(px, 50, W0 - 50);
      py = Math.max(py, BY + 37);
      for (const p of popups) {
        if (vis - p.t0 >= 860 || Math.abs(p.x - px) >= 92 || Math.abs(p.y - py) >= 48) continue;
        p.pts += pts;
        p.t0 = vis - 120;
        p.size = p.pts >= 1000 ? 21 : 17;
        return;
      }
      popups.push({ x: px, y: py, pts, t0: vis, size: pts >= 1000 ? 21 : 17 });
    }
    function shake(amp, ms) { if (reduce()) return; if (amp >= shakeAmp * (shakeUntil - vis) / shakeDur || vis > shakeUntil) { shakeAmp = amp; shakeUntil = vis + ms; shakeDur = ms; } }
    function flash(a) { if (reduce()) return; flashA = Math.max(flashA, a); }
    function slowmo(ms) { if (reduce()) return; slowUntil = performance.now() + ms; }
    function dim(i, ms, a = 0.55) { dimCell = i; dimUntil = vis + ms; dimA = Math.max(dimA, a); }

    // ----- Отрисовка фигур -----
    function drawPiece(v, cx, cy, sc, now) {
      if (reduce()) now = 0;
      if (v.up && v.kind !== 'n') { // супер-бонус: золотое сияние, вращающееся кольцо и чуть крупнее
        const pulse = 0.75 + 0.25 * Math.sin(now * 0.006 + v.ph * 6), gs = CS * 1.55 * sc * pulse;
        x.save(); x.globalCompositeOperation = 'lighter'; x.globalAlpha *= 0.75; x.drawImage(sprites.glow[7], cx - gs / 2, cy - gs / 2, gs, gs);
        x.translate(cx, cy); x.rotate(now * 0.002); x.strokeStyle = '#ffe27a'; x.lineWidth = 2; x.setLineDash([5, 4]); x.beginPath(); x.arc(0, 0, CS * 0.47 * sc, 0, 6.28); x.stroke();
        x.setLineDash([]); star4(x, CS * 0.47 * sc, 0, 5 * sc, 1); x.restore();
        sc *= 1.07;
      }
      const S = CS * SPR * sc;
      if (v.kind === 'n') {
        x.drawImage(sprites.gem[v.color], cx - S / 2, cy - S / 2, S, S);
        if (!reduce() && settings.quality !== 'pixel') {
          const ph = (now / 6800 + v.ph) % 1;
          if (ph < 0.085) { x.save(); x.globalAlpha *= 0.85; x.drawImage(sprites.shine[v.color][Math.floor(ph / 0.085 * 10)], cx - S / 2, cy - S / 2, S, S); x.restore(); }
        }
      } else if (v.kind === 'rh' || v.kind === 'rv') {
        x.save(); x.translate(cx, cy); if (v.kind === 'rv') x.rotate(-Math.PI / 2);
        const fl = 0.75 + 0.25 * Math.sin(now * 0.04 + v.ph * 9);
        x.save(); x.globalCompositeOperation = 'lighter'; x.globalAlpha *= 0.9;
        const gs = CS * 0.55 * fl * sc; x.drawImage(sprites.glow[7], -CS * 0.4 * sc - gs / 2, -gs / 2, gs, gs);
        x.restore();
        const bob = Math.sin(now * 0.005 + v.ph * 6) * 1.2;
        x.drawImage(sprites.rocket[v.color], -S / 2 + bob, -S / 2, S, S); x.restore();
      } else if (v.kind === 'p') {
        x.save(); x.translate(cx, cy - Math.sin(now * 0.004 + v.ph * 6) * 1.5);
        x.save(); x.rotate(now * 0.006 + v.ph * 6); x.drawImage(sprites.blades[v.color], -S / 2, -S / 2, S, S); x.restore();
        x.drawImage(sprites.hub, -S / 2, -S / 2, S, S); x.restore();
      } else if (v.kind === 'b') {
        const pulse = 1 + Math.sin(now * 0.006 + v.ph * 6) * 0.025;
        x.drawImage(sprites.bomb[v.color], cx - S / 2 * pulse, cy - S / 2 * pulse, S * pulse, S * pulse);
        const fx0 = cx + CS * 0.27 * sc, fy0 = cy - CS * 0.42 * sc, fl = 0.6 + 0.4 * Math.abs(Math.sin(now * 0.03 + v.ph * 7));
        x.globalCompositeOperation = 'lighter'; const gs = CS * 0.42 * fl * sc; x.drawImage(sprites.glow[7], fx0 - gs / 2, fy0 - gs / 2, gs, gs); x.globalCompositeOperation = 'source-over';
        if (!reduce() && x.canvas === cv && Math.random() < 0.08 * qf()) emit(1, fx0, fy0, rnd(-40, 40), rnd(-70, -20), 0.35, 8, 7, 120);
      } else if (v.kind === 'm') drawMega(cx, cy, CS * 0.4 * sc, now, v.ph);
      else if (v.kind === 'o') { // фонарь: тёплый свет дышит, сам он чуть покачивается
        x.save(); x.translate(cx, cy);
        const gs = CS * 1.5 * sc * (.92 + .08 * Math.sin(now * .003 + v.ph * 6));
        x.globalCompositeOperation = 'lighter'; x.globalAlpha *= .55; x.drawImage(sprites.glow[7], -gs / 2, -gs / 2, gs, gs);
        x.globalCompositeOperation = 'source-over'; x.globalAlpha /= .55;
        x.translate(0, -CS * .38); x.rotate(Math.sin(now * .0021 + v.ph * 6) * .07); x.translate(0, CS * .38);
        x.drawImage(sprites.relic, -S / 2, -S / 2, S, S); x.restore();
      }
    }
    // Морок: клубок дышит, моргает и косится на соседей. Новый клочок вытекает из старого.
    function drawGloom(i, o, now) {
      if (reduce()) now = 0;
      const [r, c] = rc(i), S = CS * SPR, ph = i * 1.7;
      const grown = o.born && !reduce() ? clamp((vis - o.born) / 420, 0, 1) : 1, e = easeOut(grown);
      let cx = cellX(c), cy = cellY(r);
      if (grown < 1) { const [fr, fc] = rc(o.from); cx += (cellX(fc) - cx) * (1 - e); cy += (cellY(fr) - cy) * (1 - e); }
      const breathe = Math.sin(now * .0026 + ph) * .035;
      x.save(); x.translate(cx, cy); x.scale(e * (1 + breathe), e * (1 - breathe));
      x.drawImage(sprites.gloom, -S / 2, -S / 2, S, S);
      const blink = (now / 3400 + ph * .37) % 1 < .045 ? .12 : 1, look = Math.sin(now * .0009 + ph) * CS * .035;
      x.fillStyle = '#ffe9a6';
      for (const side of [-1, 1]) { x.beginPath(); x.ellipse(side * CS * .115 + look, CS * .02, CS * .062, CS * .085 * blink, 0, 0, 6.29); x.fill(); }
      x.fillStyle = '#2a0b44';
      if (blink === 1) for (const side of [-1, 1]) { x.beginPath(); x.arc(side * CS * .115 + look * 1.7, CS * .03, CS * .03, 0, 6.29); x.fill(); }
      x.restore();
    }
    function drawMega(cx, cy, rad, now, ph = 0) {
      if (reduce()) now = 0;
      x.save(); x.translate(cx, cy);
      x.save(); x.globalCompositeOperation = 'lighter'; x.globalAlpha *= 0.55 + 0.2 * Math.sin(now * 0.004);
      x.drawImage(sprites.glow[6], -rad * 2, -rad * 2, rad * 4, rad * 4);
      x.restore();
      if (sprites.mega) {
        const D = rad * SPR / .4;
        x.save();
        if (!reduce()) x.rotate(now * .00053 + ph * 6);
        x.drawImage(sprites.mega, -D / 2, -D / 2, D, D);
        x.restore();
      } else {
        x.beginPath(); x.arc(0, 0, rad, 0, Math.PI * 2); x.save(); x.clip();
        let fill;
        if (x.createConicGradient) { fill = x.createConicGradient(now * 0.0013 + ph * 6, 0, 0); ['#ff3d5e', '#ffd84a', '#3cf079', '#56f3ff', '#4a90ff', '#c06bff', '#ff3d5e'].forEach((c, q) => fill.addColorStop(q / 6, c)); }
        else { fill = x.createLinearGradient(-rad, -rad, rad, rad); ['#ff3d5e', '#ffd84a', '#3cf079', '#4a90ff', '#c06bff'].forEach((c, q) => fill.addColorStop(q / 4, c)); }
        x.fillStyle = fill; x.fillRect(-rad, -rad, rad * 2, rad * 2);
        const sg = x.createRadialGradient(-rad * 0.3, -rad * 0.35, rad * 0.1, 0, 0, rad);
        sg.addColorStop(0, 'rgba(255,255,255,.5)'); sg.addColorStop(0.45, 'rgba(255,255,255,0)'); sg.addColorStop(1, 'rgba(30,0,70,.6)');
        x.fillStyle = sg; x.fillRect(-rad, -rad, rad * 2, rad * 2);
        x.rotate(-now * 0.0006); const D = rad * 1.04 * SPR / 0.42; x.drawImage(sprites.facets, -D / 2, -D / 2, D, D);
        x.restore();
        x.beginPath(); x.arc(0, 0, rad, 0, Math.PI * 2); x.strokeStyle = 'rgba(255,255,255,.7)'; x.lineWidth = 1.6; x.stroke();
      }
      star4(x, -rad * 0.35, -rad * 0.4, rad * 0.35, 0.9);
      if (!reduce() && settings.quality === 'high' && ((now * 0.001 + ph * 5) % 1.3) < 0.12) { // тонкие электрические разряды
        x.strokeStyle = 'rgba(200,250,255,.9)'; x.lineWidth = 1.2; x.beginPath();
        const a = (Math.floor(now / 90) * 2.39 + ph * 9) % 6.28;
        let px0 = Math.cos(a) * rad, py0 = Math.sin(a) * rad; x.moveTo(px0, py0);
        for (let q = 1; q <= 4; q++) { px0 = Math.cos(a) * rad * (1 + q * 0.12) + rnd(-3, 3); py0 = Math.sin(a) * rad * (1 + q * 0.12) + rnd(-3, 3); x.lineTo(px0, py0); }
        x.stroke();
      }
      x.restore();
    }
    function viewPos(v, now) {
      if (v.tw) {
        const t = v.tw, p = clamp((now - t.t0) / t.dur, 0, 1);
        let e;
        if (t.kind === 'fall') {
          e = p < 0.78 ? Math.pow(p / 0.78, 2) : 1 - Math.sin((p - 0.78) / 0.22 * Math.PI) * 0.09 / Math.max(1, Math.abs(t.y1 - t.y0));
          if (p >= 0.78 && !v.land) v.land = now;
        } else if (t.kind === 'shuffle') e = easeInOut(p);
        else if (t.kind === 'back') e = Math.sin(p * Math.PI) * 0.5;
        else e = easeInOut(p);
        v.x = t.x0 + (t.x1 - t.x0) * e; v.y = t.y0 + (t.y1 - t.y0) * e;
        if (t.kind === 'shuffle') { const s = Math.sin(p * Math.PI) * 1.4, ang = p * Math.PI * 2 + v.ph * 6; v.x += Math.cos(ang) * s; v.y += Math.sin(ang) * s * 0.8; }
        if (p >= 1) { v.x = t.kind === 'back' ? t.x0 : t.x1; v.y = t.kind === 'back' ? t.y0 : t.y1; v.tw = null; }
      }
    }

    // ----- Эффекты бонусов -----
    // Грани расходятся от центра, оставляя за собой тонкие нити света.
    function corona(i, color, radius, dur) {
      if (reduce() || (autoDrop > 1 && radius < 1.1)) return;
      const [r, c] = rc(i), cx = cellX(c), cy = cellY(r), t0 = vis;
      const n = Math.ceil(3 + 4 * qf()) * 2, reach = radius * CS;
      fxList.push({ end: t0 + dur, layer: 2, draw(now) {
        const p = (now - t0) / dur, fade = 1 - p, t = easeOut(p);
        x.save();
        rr(x, BX - 3, BY - 3, BS + 6, BS + 6, 14); x.clip();
        x.translate(cx, cy); x.rotate(t * 0.45 + i);
        x.globalCompositeOperation = 'lighter';
        for (let k = 0; k < n; k++) {
          const tint = color < 0 ? PAL[k % 6].glow : k % 2 ? '#ffce67' : colorOf(color);
          const d = (0.18 + 0.82 * t) * reach * (k % 2 ? 0.72 : 1);
          x.rotate(2 * Math.PI / n);
          x.globalAlpha = fade * 0.65; x.strokeStyle = tint; x.lineWidth = 1.6;
          x.beginPath(); x.moveTo(d * (0.38 + p * 0.6), -d * 0.12 * fade);
          x.quadraticCurveTo(d * 0.83, -d * 0.1 * fade, d, 0); x.stroke();
          const h = (k % 2 ? 7 : 12) * Math.sin(Math.PI * (0.22 + 0.78 * p));
          x.globalAlpha = Math.min(1, fade * 1.6); x.fillStyle = tint;
          x.beginPath(); x.moveTo(d - h, 0); x.lineTo(d, h * 0.33); x.lineTo(d + h, 0);
          x.lineTo(d, -h * 0.33); x.closePath(); x.fill();
          x.fillStyle = '#fff6db'; x.fillRect(d - 1, -h * 0.68, 2, h * 1.36);
        }
        x.restore();
      } });
    }
    function fxRocket(i, h, vv, color, diag) {
      const [r, c] = rc(i), t0 = vis, dirs = [];
      if (h) dirs.push([1, 0], [-1, 0]);
      if (vv) dirs.push([0, 1], [0, -1]);
      if (diag) dirs.push([1, 1], [1, -1], [-1, 1], [-1, -1]);
      const ox = cellX(c), oy = cellY(r);
      const cellT = diag ? T.rocketCell * 1.3 : T.rocketCell;
      fxList.push({ end: t0 + (NN + 2) * cellT + 260, layer: 1, draw(now, dt) {
        const d = (now - t0) / cellT;
        x.save(); rr(x, BX - 4, BY - 4, BS + 8, BS + 8, 16); x.clip();
        for (const [dx, dy] of dirs) {
          const hx = ox + dx * d * CS, hy = oy + dy * d * CS, tail = Math.max(0, d - 3.2);
          const tx = ox + dx * tail * CS, ty = oy + dy * tail * CS, fade = clamp(1 - (d - NN) / 2, 0, 1);
          const gr = x.createLinearGradient(tx, ty, hx, hy);
          gr.addColorStop(0, 'rgba(255,120,40,0)'); gr.addColorStop(0.7, `rgba(255,170,60,${0.55 * fade})`); gr.addColorStop(1, `rgba(255,255,220,${0.95 * fade})`);
          x.globalCompositeOperation = 'lighter'; x.strokeStyle = gr; x.lineCap = 'round';
          if (!reduce()) {
            x.save(); x.strokeStyle = colorOf(color); x.lineWidth = 2.5;
            for (const sign of [-1, 1]) {
              const offset = sign * CS * (0.16 + 0.05 * Math.sin(d * 4));
              x.globalAlpha = fade * 0.8;
              x.beginPath(); x.moveTo(tx - dy * offset, ty + dx * offset);
              x.quadraticCurveTo((tx + hx) / 2 - dy * offset * 1.6, (ty + hy) / 2 + dx * offset * 1.6, hx, hy);
              x.stroke();
            }
            x.restore();
          }
          x.beginPath(); x.moveTo(tx, ty); x.lineTo(hx, hy);
          x.lineWidth = CS * 0.34; x.globalAlpha = 0.45; x.stroke();
          x.lineWidth = CS * 0.12; x.globalAlpha = 1; x.stroke();
          x.globalCompositeOperation = 'source-over';
          if (d < NN + 1) {
            x.save(); x.translate(hx, hy); x.rotate(Math.atan2(dy, dx)); const S = CS * SPR * 0.85; x.drawImage(sprites.rocket[color], -S / 2, -S / 2, S, S); x.restore();
            if (Math.random() < 0.9 * qf()) emit(1, hx - dx * CS * 0.35, hy - dy * CS * 0.35, -dx * rnd(20, 90) + rnd(-40, 40), -dy * rnd(20, 90) + rnd(-40, 40), 0.45, rnd(10, 18), Math.random() < 0.5 ? 7 : color, 0);
          }
        }
        x.restore();
      } });
      const fl = 0.18; flash(fl * 0.5); shake(2.5, 160); sfx('rocket');
      sparks(ox, oy, 7, 14, 200);
    }
    function fxBomb(i, rad, color) {
      const [r, c] = rc(i), cx = cellX(c), cy = cellY(r), t0 = vis + T.bombDelay * 0.6, R = (rad + 0.6) * CS;
      fxList.push({ end: t0 + 620, layer: 1, draw(now) {
        const p = clamp((now - t0) / 560, 0, 1);
        if (now < t0) return;
        x.globalCompositeOperation = 'lighter';
        const rr0 = easeOut(p) * R;
        x.globalAlpha = (1 - p) * 0.9; x.strokeStyle = '#ffe9b0'; x.lineWidth = CS * 0.35 * (1 - p) + 2; x.beginPath(); x.arc(cx, cy, rr0, 0, 6.28); x.stroke();
        x.globalAlpha = (1 - p) * 0.6; x.strokeStyle = colorOf(color); x.lineWidth = CS * 0.2 * (1 - p) + 1; x.beginPath(); x.arc(cx, cy, rr0 * 0.72, 0, 6.28); x.stroke();
        if (p < 0.35) { const fs = R * 2.2 * (0.5 + p); x.globalAlpha = (0.35 - p) / 0.35; x.drawImage(sprites.glow[7], cx - fs / 2, cy - fs / 2, fs, fs); }
        x.globalAlpha = 1; x.globalCompositeOperation = 'source-over';
      } });
      after(T.bombDelay * 0.6, () => {
        corona(i, color, rad + 0.48, 620); flash(rad > 2 ? 0.18 : 0.12); shake(rad > 2 ? 6 : 4, 320); sfx('bomb', rad > 2);
        sparks(cx, cy, 7, 40 * (rad / 2), 340, 0.8, 22); sparks(cx, cy, color, 24, 260, 0.7, 18);
        for (let q = 0; q < 12 * qf(); q++) { const a = Math.random() * 6.28, sp = rnd(30, 110); emit(3, cx, cy, Math.cos(a) * sp, Math.sin(a) * sp, rnd(0.6, 1), rnd(10, 18), 9, -20); }
      });
    }
    function fxPropUp(i, color) {
      const [r, c] = rc(i), cx = cellX(c), cy = cellY(r), t0 = vis;
      fxList.push({ end: t0 + T.propLift + 20, layer: 2, draw(now) {
        const p = clamp((now - t0) / T.propLift, 0, 1), S = CS * SPR * (1 + p * 0.25);
        x.save(); x.translate(cx, cy - p * CS * 0.2); x.save(); x.rotate(now * 0.03); x.drawImage(sprites.blades[color], -S / 2, -S / 2, S, S); x.restore(); x.drawImage(sprites.hub, -S / 2, -S / 2, S, S); x.restore();
      } });
      sparks(cx, cy, color, 10, 150);
    }
    function fxPropFly(from, to, dur, carry, color) {
      const [r0, c0] = rc(from), [r1, c1] = rc(to);
      const ax = cellX(c0), ay = cellY(r0) - CS * 0.2, bx = cellX(c1), by = cellY(r1), t0 = vis;
      const mx = (ax + bx) / 2, my = (ay + by) / 2, dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
      const side = (from + to) % 2 ? 1 : -1, bend = Math.min(2.2 * CS, len * 0.6) + CS * 0.6;
      const qx = mx - dy / len * bend * side, qy = my + dx / len * bend * side - CS * 0.8;
      sfx('prop');
      fxList.push({ end: t0 + dur + 30, layer: 2, draw(now) {
        const p = easeInOut(clamp((now - t0) / dur, 0, 1)), ip = 1 - p;
        const px = ip * ip * ax + 2 * ip * p * qx + p * p * bx, py = ip * ip * ay + 2 * ip * p * qy + p * p * by;
        if (!reduce()) {
          // Касательный хвост на том же участке кривой Безье, что и пропеллер.
          const span = Math.min(p, 0.36), a = p - span, b = 1 - a;
          const sx = b*b*ax + 2*a*b*qx + a*a*bx, sy = b*b*ay + 2*a*b*qy + a*a*by;
          const tail = x.createLinearGradient(sx, sy, px, py);
          tail.addColorStop(0, 'transparent'); tail.addColorStop(0.7, colorOf(color)); tail.addColorStop(1, '#fffac6');
          x.save(); x.globalCompositeOperation = 'lighter'; x.strokeStyle = tail;
          x.beginPath(); x.moveTo(sx, sy);
          x.quadraticCurveTo(sx + span*(b*(qx-ax)+a*(bx-qx)), sy + span*(b*(qy-ay)+a*(by-qy)), px, py);
          x.lineWidth = 10; x.globalAlpha = 0.27; x.stroke(); x.lineWidth = 2; x.globalAlpha = 0.95; x.stroke(); x.restore();
        }
        const tx = 2 * ip * (qx - ax) + 2 * p * (bx - qx);
        const S = CS * SPR * (1.2 - 0.2 * Math.abs(p - 0.5) * 2);
        if (Math.random() < 0.95 * qf()) { emit(1, px + rnd(-6, 6), py + rnd(-6, 6), rnd(-30, 30), rnd(-30, 30), 0.5, rnd(10, 18), Math.random() < 0.4 ? 6 : color, 40); if (Math.random() < 0.3) emit(2, px, py, rnd(-40, 40), rnd(-40, 40), 0.5, 7, 6, 0); }
        x.save(); x.translate(px, py); x.rotate(clamp(tx / 900, -0.5, 0.5));
        if (carry) { const cs = CS * SPR * 0.62; x.save(); x.translate(0, CS * 0.32); if (carry === 'rv') x.rotate(-Math.PI / 2); x.drawImage(carry === 'b' ? sprites.bomb[color] : sprites.rocket[color], -cs / 2, -cs / 2, cs, cs); x.restore(); }
        x.save(); x.rotate(now * 0.035); x.drawImage(sprites.blades[color], -S / 2, -S / 2, S, S); x.restore(); x.drawImage(sprites.hub, -S / 2, -S / 2, S, S);
        x.restore();
      } });
    }
    function fxBeam(i, targets, color, transform) {
      const [r, c] = rc(i), cx = cellX(c), cy = cellY(r), t0 = vis, end = t0 + (transform ? T.megaBeam + targets.length * T.megaChain : T.megaBeam) + 120;
      const step = Math.min(26, 300 / Math.max(1, targets.length));
      sfx('mega');
      if (targets.length > 6 || transform) { dim(i, end - t0, 0.5); }
      let segSeed = 0, lastSeg = 0;
      fxList.push({ end, layer: 2, draw(now) {
        const p = clamp((now - t0) / 260, 0, 1), rise = easeOut(p) * CS * 0.3;
        if (now - lastSeg > 55) { segSeed++; lastSeg = now; }
        const r0 = ENG.makeRng(segSeed * 977 + i);
        x.globalCompositeOperation = 'lighter';
        targets.forEach((j, q) => {
          const ts = t0 + 80 + q * step;
          if (now < ts || now > t0 + T.megaBeam + 60 + (transform ? q * T.megaChain : 0)) return;
          const [rj, cj] = rc(j), tx = cellX(cj), ty = cellY(rj);
          x.strokeStyle = colorOf(color); x.lineWidth = 5; x.globalAlpha = 0.35; x.beginPath(); x.moveTo(cx, cy - rise);
          const segs = 6; for (let s = 1; s < segs; s++) { const f = s / segs; x.lineTo(cx + (tx - cx) * f + (r0.next() - 0.5) * 12, cy - rise + (ty - cy + rise) * f + (r0.next() - 0.5) * 12); } x.lineTo(tx, ty); x.stroke();
          x.strokeStyle = '#ffffff'; x.lineWidth = 1.6; x.globalAlpha = 0.95; x.stroke();
          const gs = CS * 0.9; x.globalAlpha = 0.6; x.drawImage(sprites.glow[color], tx - gs / 2, ty - gs / 2, gs, gs);
        });
        x.globalCompositeOperation = 'source-over'; x.globalAlpha = 1;
        if (now < t0 + T.megaBeam + 40) drawMega(cx, cy - rise, CS * 0.4 * (1 + p * 0.3), now * 3);
      } });
      targets.forEach((j, q) => after(80 + q * step, () => sfx('beam')));
    }
    function fxMegaMega(i) {
      const [r, c] = rc(i), cx = cellX(c), cy = cellY(r), t0 = vis, dur = T.mmDelay + NN * 2 * T.mmStep + 300;
      dim(i, dur, 0.65); slowmo(450); sfx('megamega');
      fxList.push({ end: t0 + dur, layer: 2, draw(now) {
        if (now < t0 + T.mmDelay) drawMega(cx, cy - CS * 0.3, CS * 0.45 * (1 + (now - t0) / T.mmDelay * 0.6), now * 4);
        const q = clamp((now - t0 - T.mmDelay) / (dur - T.mmDelay), 0, 1);
        if (q > 0) {
          x.globalCompositeOperation = 'lighter';
          const R = q * CS * NN * 1.5;
          x.globalAlpha = Math.min(1, q * 6) * (1 - q); x.lineWidth = CS * 0.4 * (1 - q) + 2;
          ['#ff3d5e', '#ffd84a', '#3cf079', '#4a90ff', '#c06bff'].forEach((col, s) => { const rr0 = R - s * 10; if (rr0 < CS * 0.5) return; x.strokeStyle = col; x.beginPath(); x.arc(cx, cy, rr0, 0, 6.28); x.stroke(); });
          x.globalAlpha = 1; x.globalCompositeOperation = 'source-over';
        }
      } });
      after(T.mmDelay, () => { corona(i, -1, 4.1, 780); flash(0.2); shake(4, 360); });
    }

    // ----- Проигрыватель шагов движка -----
    const queue = [];
    let cur = null;
    const busy = () => cur !== null || queue.length > 0;
    function enqueue(...steps) { queue.push(...steps); }
    function beginStep(st) {
      cur = { st, t0: vis, ev: 0, dur: 0 };
      if (st.type === 'swap') {
        const va = views.get(st.ida), vb = views.get(st.idb), [ra, ca] = rc(st.a), [rb, cb] = rc(st.b);
        if (st.bounce) { if (va) tween(va, cb, rb, 300, 'back'); if (vb) tween(vb, ca, ra, 300, 'back'); cur.dur = 300; sfx('bad'); }
        else { if (va) tween(va, cb, rb, 170, 'swap'); if (vb && !st.merge) tween(vb, ca, ra, 170, 'swap'); cur.dur = 175; sfx('swap'); }
      } else if (st.type === 'wave') {
        cur.dur = st.duration + 300;
        if (st.index > 0 && st.points > 0) sfx('match', 3, st.index);
      } else if (st.type === 'fall') {
        let mx = 0;
        for (const m of st.moves) { const v = views.get(m.id); if (!v) continue; const [r1, c1] = rc(m.to), d = r1 - v.y, dur = 150 * Math.sqrt(Math.max(0.3, d)) + 90; v.land = 0; tween(v, c1, r1, dur, 'fall'); mx = Math.max(mx, dur); }
        for (const s of st.spawns) { const [r1, c1] = rc(s.to), v = makeView(s, s.to, s.fromRow), d = r1 - s.fromRow, dur = 150 * Math.sqrt(d) + 90; tween(v, c1, r1, dur, 'fall'); mx = Math.max(mx, dur); }
        cur.dur = mx + 20;
      } else if (st.type === 'shuffle') {
        for (const m of st.moves) { const v = views.get(m.id); if (!v) continue; const [r1, c1] = rc(m.to); tween(v, c1, r1, 760, 'shuffle'); }
        if (st.recolor) after(380, () => { for (const p of st.recolor) { const v = views.get(p.id); if (v) { v.color = p.color; v.kind = p.kind; v.up = p.up || 0; } } });
        cur.dur = 800; sfx('shuffle'); praiseText('Перемешиваем!', 'info', W0 / 2, BY + BS / 2);
      } else if (st.type === 'deliver') {
        for (const { i, id } of st.items) {
          const [r, c] = rc(i), cx = cellX(c), cy = cellY(r);
          views.delete(id); disp.relics++; disp.score += CFG.points.relic;
          popup(cx, cy - CS * .3, CFG.points.relic);
          fxList.push(ringFx(cx, cy, '#ffd877', vis, 620, CS * 1.7));
          sparks(cx, cy, 7, 34, 260, .9, 20);
          flyToGoal(i, 'relics');
        }
        flash(.08); sfx('relic'); cur.dur = 460;
        live.textContent = 'Фонарь спущен.';
      } else if (st.type === 'gloom') {
        const v = views.get(st.id), o = cellObs[st.to];
        if (v) { v.die = vis; v.toward = st.to; }
        Object.assign(o, { stone: 1, gloom: 1, born: vis, from: st.from });
        sfx('gloom'); cur.dur = 440;
      } else if (st.type === 'strike') {
        const [r, c] = rc(st.i), cx = cellX(c), cy = cellY(r), t0 = vis, dur = reduce() ? 60 : 240;
        fxList.push({ end: t0 + dur + 140, layer: 2, draw(now) {
          const p = clamp((now - t0) / dur, 0, 1), S = CS * 2.1;
          x.save(); x.translate(cx + CS * .62, cy + CS * .5); x.rotate(.5 - 1.5 * p * p); x.globalAlpha = clamp((t0 + dur + 140 - now) / 140, 0, 1);
          x.drawImage(sprites.hammer, -S * .74, -S * .74, S, S); x.restore();
        } });
        after(dur, () => { shake(4, 180); sparks(cx, cy, 6, 18, 240, .5, 16); sfx('strike'); });
        cur.dur = dur;
      } else if (st.type === 'wait') cur.dur = st.dur;
      else if (st.type === 'call') { cur.dur = 0; st.fn(); }
    }
    function updatePlayer() {
      for (let guard = 0; guard < 50; guard++) {
        if (!cur) { if (!queue.length) return; beginStep(queue.shift()); }
        const el = vis - cur.t0;
        if (cur.st.type === 'wave') { const evs = cur.st.events; while (cur.ev < evs.length && evs[cur.ev].t <= el) handleEvent(evs[cur.ev++], cur.st); }
        if (el >= cur.dur) {
          if (cur.st.type === 'wave') { const evs = cur.st.events; while (cur.ev < evs.length) handleEvent(evs[cur.ev++], cur.st); }
          cur = null;
          if (!queue.length) { reconcile(); return; }
          continue;
        }
        return;
      }
    }
    function handleEvent(e, st) {
      switch (e.type) {
        case 'match': {
          if (st.index === 0) sfx('match', e.size, 0);
          if (e.special) after(T.create, () => sfx(e.size >= 5 ? 'prism' : 'create'));
          if (e.upgrade) { const [ur, uc] = rc(e.at); after(T.create, () => { praiseText('Супер-бонус!', 'info', cellX(uc), Math.max(BY + 24, cellY(ur) - CS * 0.8)); sfx('mega'); }); }
          break;
        }
        case 'destroy': {
          const v = views.get(e.id);
          if (e.color >= 0) { disp.collected[e.color]++; flyToGoal(e.i, 'collect', e.color); }
          if (!v) break;
          v.die = vis; v.toward = e.toward;
          if (e.kind === 'p' || e.kind === 'm') { views.delete(e.id); break; } // их показывает эффект взлёта / лучей
          if (e.toward < 0) sfx('shatter');
          break;
        }
        case 'obs': {
          const o = cellObs[e.i], [r, c] = rc(e.i), cx = cellX(c), cy = cellY(r);
          o[e.what] = e.left; o.shake = vis;
          if (e.what === 'gloom') { o.stone = 0; flyToGoal(e.i, 'gloom'); sfx('dispel'); sparks(cx, cy, 4, 26, 190, .7, 20); for (let q = 0; q < 8 * qf() + 3; q++) { const a = Math.random() * 6.28; emit(3, cx, cy, Math.cos(a) * 60, Math.sin(a) * 60 - 20, rnd(.5, .9), rnd(12, 20), 9, -40); } }
          if (e.what === 'ice') { for (let q = 0; q < 9 * qf() + 3; q++) { const a = Math.random() * 6.28, sp = rnd(60, 200); emit(0, cx + rnd(-15, 15), cy + rnd(-15, 15), Math.cos(a) * sp, Math.sin(a) * sp - 40, rnd(0.4, 0.7), rnd(3, 6), 8, 500); } sfx('ice'); }
          if (e.what === 'lock') { for (let q = 0; q < 8 * qf() + 3; q++) { const a = Math.random() * 6.28, sp = rnd(60, 180); emit(0, cx, cy, Math.cos(a) * sp, Math.sin(a) * sp - 60, rnd(0.4, 0.7), rnd(3, 5), 10, 600); } sparks(cx, cy, 7, 8, 140); sfx('lock'); }
          if (e.what === 'stone') { for (let q = 0; q < 10 * qf() + 3; q++) { const a = Math.random() * 6.28, sp = rnd(50, 180); emit(0, cx, cy, Math.cos(a) * sp, Math.sin(a) * sp - 50, rnd(0.5, 0.8), rnd(4, 8), 9, 600); emit(3, cx, cy, Math.cos(a) * 40, Math.sin(a) * 40, 0.8, 14, 9, -10); } shake(2, 120); sfx('stone'); }
          break;
        }
        case 'create': {
          const v = makeView(e.piece, e.i);
          v.born = vis; v.flash = vis;
          const mega = v.kind === 'm';
          corona(e.i, mega ? -1 : v.color, mega ? 2.2 : 1, mega ? 840 : 490);
          const [r, c] = rc(e.i); sparks(cellX(c), cellY(r), e.piece.color >= 0 ? e.piece.color : 6, 18, 180, 0.6, 18);
          fxList.push(ringFx(cellX(c), cellY(r), e.piece.color >= 0 ? colorOf(e.piece.color) : '#ffffff', vis, 420, CS * 0.9));
          break;
        }
        case 'transform': {
          const v = views.get(e.id);
          if (v) { v.kind = e.kind; v.up = e.up || 0; v.flash = vis; }
          const [r, c] = rc(e.i); sparks(cellX(c), cellY(r), 6, 8, 120);
          if (e.tick) { disp.moves = Math.max(0, disp.moves - 1); sfx('tick', cur ? cur.ev : 0); }
          break;
        }
        case 'tick': disp.moves = Math.max(0, disp.moves - e.n); break;
        case 'salute':
          trackSalute(e.ordinal, e.total);
          corona(e.i, e.color, 1.08, 410);
          break;
        case 'rocket': fxRocket(e.i, e.h, e.v, e.color < 0 ? 3 : e.color, e.diag); break;
        case 'bomb': fxBomb(e.i, e.rad, e.color < 0 ? 3 : e.color); break;
        case 'propUp': fxPropUp(e.i, e.color); break;
        case 'propFly': fxPropFly(e.from, e.to, e.dur, e.carry, e.color); break;
        case 'beam':
          corona(e.i, e.echo ? e.color : -1, e.echo ? 3.2 : 1.7, 620);
          fxBeam(e.i, e.targets, e.color, e.transform);
          break;
        case 'megamega': fxMegaMega(e.i); break;
        case 'combo': {
          const big = ['mm', 'mb', 'mr', 'mp', 'bb'].includes(e.key);
          if (e.key !== 'mn') { dim(e.i, big ? 1100 : 700, big ? 0.6 : 0.45); sfx('combo'); }
          if (big && e.key !== 'mm') slowmo(380);
          const [r, c] = rc(e.i); sparks(cellX(c), cellY(r), 6, 26, 240, 0.7, 24);
          fxList.push(ringFx(cellX(c), cellY(r), '#ffffff', vis, 500, CS * 1.6));
          break;
        }
        case 'score': {
          disp.score += e.pts;
          const px = BX + (e.c + 0.5) * CS, py = BY + (e.r + 0.5) * CS;
          popup(px, py, e.pts);
          break;
        }
      }
    }
    // Нужный кристалл долетает до своей цели на панели. Не больше шести сразу.
    let flights = 0;
    function flyToGoal(i, type, color = '') {
      if (reduce() || flights >= 6 || screen !== 'game') return;
      const chip = hud.goals.querySelector(`[data-g="${type}${color}"]:not(.done) img`);
      if (!chip) return;
      const a = cv.getBoundingClientRect(), b = chip.getBoundingClientRect(), w = win.getBoundingClientRect(), [r, c] = rc(i);
      const x0 = a.left - w.left + cellX(c) * u, y0 = a.top - w.top + cellY(r) * u;
      const x1 = b.left - w.left + b.width / 2, y1 = b.top - w.top + b.height / 2;
      const img = document.createElement('img');
      img.className = 'fly'; img.src = chip.src; img.alt = '';
      win.appendChild(img); flights++;
      const at = (px0, py0, s) => `translate(${px0}px, ${py0}px) translate(-50%, -50%) scale(${s})`;
      const move = img.animate([{ transform: at(x0, y0, 1), opacity: .95 }, { transform: at(x0 + (x1 - x0) * .35, y0 + (y1 - y0) * .35 - 34 * u, 1.05), opacity: 1, offset: .4 }, { transform: at(x1, y1, .6), opacity: .9 }],
        { duration: 560 / Math.max(1, testSpeed), easing: 'cubic-bezier(.45,.05,.6,1)' });
      const done = () => { img.remove(); flights--; };
      move.onfinish = () => { done(); hud.goals.querySelector(`[data-g="${type}${color}"]`)?.animate([{ transform: 'scale(1)' }, { transform: 'scale(1.14)' }, { transform: 'scale(1)' }], 200); };
      move.oncancel = done;
    }
    function ringFx(cx, cy, col, t0, dur, R) {
      return { end: t0 + dur, layer: 1, draw(now) {
        const p = clamp((now - t0) / dur, 0, 1);
        x.globalCompositeOperation = 'lighter'; x.globalAlpha = 1 - p; x.strokeStyle = col; x.lineWidth = 6 * (1 - p) + 1;
        x.beginPath(); x.arc(cx, cy, Math.max(1, easeOut(p) * R), 0, 6.28); x.stroke();
        x.globalAlpha = 1; x.globalCompositeOperation = 'source-over';
      } };
    }

    // ----- Кадр -----
    let hover = -1, sel = -1, cursor = 24, kbMode = false, hint = null, lastInput = 0, boardAlpha = 0;
    let menuMix = 1; // 1 — фон меню, 0 — фон игры
    let screen = 'start';
    const heroSeed = Math.random() * 6;

    function drawHero(now) {
      const cx = W0 / 2, cy = 106, S = 70, th = now * .00038 + heroSeed, tilt = .42;
      const p = { light: '#dcfff1', base: '#5ca6bf', dark: '#242851' };
      const n = 8, step = Math.PI * 2 / n, V = [];
      for (let q = 0; q < n; q++) V.push([Math.cos((q + 0.5) * step) * 0.52, -0.46, Math.sin((q + 0.5) * step) * 0.52]);
      for (let q = 0; q < n; q++) V.push([Math.cos(q * step), -0.08, Math.sin(q * step)]);
      V.push([0, 1.08, 0]);
      const P = V.map(([vx, vy, vz]) => {
        const x1 = vx * Math.cos(th) - vz * Math.sin(th), z1 = vx * Math.sin(th) + vz * Math.cos(th);
        const y2 = vy * Math.cos(tilt) - z1 * Math.sin(tilt), z2 = vy * Math.sin(tilt) + z1 * Math.cos(tilt);
        return [x1, y2, z2];
      });
      const F = [[...Array(n).keys()]];
      for (let q = 0; q < n; q++) { const t1 = q, t2 = (q + 1) % n, g1 = n + q, g2 = n + (q + 1) % n; F.push([g1, g2, t1]); F.push([t1, g2, t2]); F.push([g1, 2 * n, g2]); }
      const Lt = [-0.35, -0.65, -0.68], ll = Math.hypot(...Lt), L = Lt.map((a) => a / ll);
      const faces = F.map((f) => {
        const pts = f.map((q) => P[q]), z = pts.reduce((a, q) => a + q[2], 0) / pts.length;
        const a = pts[0], b = pts[1], c = pts[2], u1 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], u2 = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
        let nrm = [u1[1] * u2[2] - u1[2] * u2[1], u1[2] * u2[0] - u1[0] * u2[2], u1[0] * u2[1] - u1[1] * u2[0]];
        const cen = [pts.reduce((s, q) => s + q[0], 0) / pts.length, pts.reduce((s, q) => s + q[1], 0) / pts.length - 0.2, pts.reduce((s, q) => s + q[2], 0) / pts.length];
        if (nrm[0] * cen[0] + nrm[1] * cen[1] + nrm[2] * cen[2] < 0) nrm = nrm.map((v) => -v);
        const nl = Math.hypot(...nrm) || 1;
        return { pts, z, lam: (nrm[0] * L[0] + nrm[1] * L[1] + nrm[2] * L[2]) / nl, front: nrm[2] < 0 };
      }).sort((a, b) => b.z - a.z);
      const A = x.globalAlpha;
      x.save();
      x.globalCompositeOperation = 'lighter';
      const gs = S * 3.5; x.globalAlpha = A * .31; x.drawImage(sprites.glow[5], cx - gs / 2, cy - gs / 2 + 8, gs, gs);
      x.globalAlpha = A; x.globalCompositeOperation = 'source-over';
      for (const f of faces) {
        const t = clamp((f.lam + 1) / 2, 0, 1);
        x.beginPath(); f.pts.forEach(([a, b], q) => (q ? x.lineTo(cx + a * S, cy + b * S) : x.moveTo(cx + a * S, cy + b * S))); x.closePath();
        x.globalAlpha = A * (f.front ? 0.96 : 0.75);
        x.fillStyle = t > 0.93 ? mix(p.light, '#ffffff', (t - 0.93) / 0.07) : t > 0.5 ? mix(p.base, p.light, (t - 0.5) / 0.43) : mix(p.dark, p.base, t / 0.5);
        x.fill(); x.strokeStyle = 'rgba(223,255,251,.44)'; x.lineWidth = .85; x.stroke();
      }
      x.globalAlpha = A;
      const sp = (now * 0.0011) % 1;
      if (sp < 0.2) { const v = P[n + Math.floor(now / 1000) % n]; if (v[2] < 0) star4(x, cx + v[0] * S, cy + v[1] * S, 16, Math.sin(sp / 0.2 * Math.PI)); }
      star4(x, cx - S * 0.25, cy - S * 0.38, 10, 0.5 + 0.5 * Math.sin(now * 0.003));
      x.restore();
      if (!reduce() && Math.random() < .045 * qf()) { const a = Math.random() * 6.28; emit(1, cx + Math.cos(a) * S * .9, cy + Math.sin(a) * S * .6, Math.cos(a) * 30, Math.sin(a) * 30 - 10, .75, rnd(4, 7), 6, 0); }
    }

    function draw(now, dt) {
      x.setTransform(k, 0, 0, k, 0, 0);
      const target = screen === 'game' ? 0 : 1;
      menuMix = reduce() ? target : menuMix + (target - menuMix) * Math.min(1, dt * 6);
      const own = sprites.bgGame; // плавающее окно рисует фон само, во весь экран фон лежит под холстом
      x.globalAlpha = 1;
      if (own) x.drawImage(own, 0, 0, W0, H0); else x.clearRect(0, 0, W0, H0);
      if (own && menuMix > 0.01) { x.globalAlpha = menuMix; x.drawImage(sprites.bgMenu, 0, 0, W0, H0); x.globalAlpha = 1; }
      if (menuMix > 0.05) {
        x.save(); x.globalAlpha = menuMix;
        x.translate(W0 / 2 * (1 - menuK), menuY); x.scale(menuK, menuK);
        if (screen === 'start' || (screen === 'game' && own)) drawHero(reduce() ? 0 : now);
        if (screen === 'win' && !reduce()) drawRays();
        x.restore();
      }
      if (g && screen === 'game') {
        boardAlpha = reduce() ? 1 : boardAlpha + (1 - boardAlpha) * Math.min(1, dt * 8);
        drawBoard(now, dt);
      } else boardAlpha = 0;
      x.globalAlpha = 1;
      drawParts();
      for (let q = popups.length - 1; q >= 0; q--) {
        const p = popups[q], e = (now - p.t0) / 950;
        if (e >= 1) { popups.splice(q, 1); continue; }
        if (screen !== 'game') continue;
        const y = p.y - easeOut(e) * 26, a = e < 0.7 ? 1 : 1 - (e - 0.7) / 0.3, s = e < 0.12 ? 0.6 + e / 0.12 * 0.4 : 1;
        x.globalAlpha = a; x.font = `900 ${p.size * s}px ${FF}`; x.textAlign = 'center'; x.textBaseline = 'middle'; x.lineJoin = 'round';
        const text = '+' + fmt(p.pts); x.lineWidth = 4.5; x.strokeStyle = '#2a0b5c'; x.strokeText(text, p.x, y); x.fillStyle = p.size > 18 ? '#ffe066' : '#ffffff'; x.fillText(text, p.x, y);
      }
      x.globalAlpha = 1;
      if (flashA > 0.01 && (own || screen === 'game')) { x.fillStyle = `rgba(255,250,235,${flashA})`; if (own) x.fillRect(0, 0, W0, H0); else x.fill(board().frame); }
    }
    let winStart = 0;
    function drawRays() {
      const cx = W0 / 2, cy = 70;
      x.save(); x.translate(cx, cy); x.globalCompositeOperation = 'lighter';
      const glow = x.createLinearGradient(0, 0, 0, -250);
      glow.addColorStop(0, 'rgba(255,210,130,.17)'); glow.addColorStop(1, 'rgba(255,210,130,0)');
      x.fillStyle = glow;
      for (let q = 0; q < 12; q++) { x.rotate(Math.PI / 6); x.beginPath(); x.moveTo(0, 0); x.lineTo(-24, -250); x.lineTo(24, -250); x.closePath(); x.fill(); }
      x.restore();
      // Две дуги по краям, вне текста и кнопок. Кристаллы вращаются в полёте.
      const elapsed = (vis - winStart) / 1000;
      if (elapsed > 3.2) return;
      x.save();
      for (let j = 0; j < 12 + 24 * qf(); j++) {
        const t = elapsed - 0.18 - (j % 9) * 0.106;
        if (t <= 0 || t >= 2.05) continue;
        const phase = j * 2.4, side = j % 2 ? 1 : -1;
        const dx = 52 + Math.min(t, 1) * (120 + 32 * Math.sin(phase));
        const y = 81 - (167 + 72 * Math.cos(phase)) * t + 294 * t * t;
        const size = 14 + (j % 5) * 3;
        x.save();
        x.translate(W0 / 2 + side * dx, y);
        x.globalAlpha *= Math.min(t * 6, 0.84, (2.05 - t) * 1.8);
        x.rotate(phase + side * 4 * t);
        x.scale(0.35 + 0.65 * Math.abs(Math.cos(t * 6 + phase)), 1);
        x.drawImage(sprites.gem[j % 6], -size/2, -size/2, size, size);
        x.restore();
      }
      x.restore();
    }
    function drawBoard(now, dt) {
      x.save();
      x.globalAlpha = boardAlpha;
      if (now < shakeUntil) { const a = shakeAmp * (shakeUntil - now) / shakeDur; x.translate(rnd(-a, a), rnd(-a, a)); } else shakeAmp = 0;
      x.drawImage(sprites.panel, 0, BY - PANEL, W0, BS + PANEL * 2);
      // Лёд под кристаллами
      for (let i = 0; i < NN * NN; i++) {
        const o = cellObs[i];
        if (!o || !o.ice) continue;
        const [r, c] = rc(i); x.drawImage(sprites.ice[o.ice], BX + c * CS, BY + r * CS, CS, CS);
      }
      // Подсказка, наведение, выбор
      const cellRect = (i, fill, stroke, lw = 2) => { const [r, c] = rc(i); rr(x, BX + c * CS + 2, BY + r * CS + 2, CS - 4, CS - 4, 10); if (fill) { x.fillStyle = fill; x.fill(); } if (stroke) { x.strokeStyle = stroke; x.lineWidth = lw; x.stroke(); } };
      if (hover >= 0 && !kbMode && hover !== sel && screen === 'game') cellRect(hover, 'rgba(255,255,255,.07)');
      if (sel >= 0) cellRect(sel, 'rgba(255,230,140,.16)');
      // Кристаллы (обрезка по полю: новые падают из-за верхнего края)
      // Дорогая обрезка по силуэту нужна только тем, кто выпадает из-за края или из выреза.
      let selView = null;
      for (const [id, v] of views) {
        viewPos(v, now);
        const outside = v.tw && (holeAt(Math.floor(v.y), Math.round(v.x)) || holeAt(Math.ceil(v.y), Math.round(v.x)));
        if (outside) { x.save(); x.clip(board().clip); drawPiece(v, cellX(v.x), cellY(v.y), 1, now); x.restore(); continue; }
        let cx = cellX(v.x), cy = cellY(v.y), sc = 1;
        if (v.die) {
          const p = (now - v.die) / 230;
          if (p >= 1 || (v.toward < 0 && p >= 0.42 && !v.shards)) {
            if (!v.shards && v.toward < 0) { v.shards = true; shatter(cx, cy, v.color >= 0 ? v.color : 6, v.kind === 'n' ? 1 : 1.6); }
            if (p >= 1 || v.toward < 0) { views.delete(id); continue; }
          }
          if (v.toward >= 0) { const [tr, tc] = rc(v.toward), e = easeInOut(clamp(p, 0, 1)); cx += (cellX(tc) - cx) * e; cy += (cellY(tr) - cy) * e; sc = 1 - 0.35 * e; x.globalAlpha = boardAlpha * (1 - e * 0.6); }
          else sc = 1 + 0.18 * (p / 0.42);
          drawPiece(v, cx, cy, sc, now);
          x.globalCompositeOperation = 'lighter'; x.globalAlpha = boardAlpha * Math.min(1, p * 2.5) * 0.8; const gs = CS * 1.3 * sc; x.drawImage(sprites.glow[v.color >= 0 ? v.color : 6], cx - gs / 2, cy - gs / 2, gs, gs);
          x.globalCompositeOperation = 'source-over'; x.globalAlpha = boardAlpha;
          continue;
        }
        if (v.born && now - v.born < 320) { const p = (now - v.born) / 320; sc = p < 0.6 ? 0.3 + p / 0.6 * 0.95 : 1.25 - (p - 0.6) / 0.4 * 0.25; }
        if (v.land && now - v.land < 160) { const p = (now - v.land) / 160; sc *= 1 - Math.sin(p * Math.PI) * 0.06; }
        if (hint && !reduce() && !v.tw && (rc(hint[0])[0] === v.y && rc(hint[0])[1] === v.x || rc(hint[1])[0] === v.y && rc(hint[1])[1] === v.x)) {
          const other = rc(hint[0])[0] === v.y && rc(hint[0])[1] === v.x ? hint[1] : hint[0], [or, oc] = rc(other), w = Math.sin(now * 0.012) * 0.07;
          cx += (oc - v.x) * CS * w; cy += (or - v.y) * CS * w;
        }
        const o = cellObs[Math.round(v.y) * NN + Math.round(v.x)];
        if (o && o.shake && now - o.shake < 260 && o.lock) cx += Math.sin((now - o.shake) * 0.09) * 3;
        const isSel = sel >= 0 && !v.tw && rc(sel)[0] === v.y && rc(sel)[1] === v.x;
        if (isSel) { selView = [v, cx, cy]; continue; }
        drawPiece(v, cx, cy, sc, now);
        if (v.flash && now - v.flash < 260) { x.globalCompositeOperation = 'lighter'; x.globalAlpha = boardAlpha * (1 - (now - v.flash) / 260); const gs = CS * 1.4; x.drawImage(sprites.glow[6], cx - gs / 2, cy - gs / 2, gs, gs); x.globalCompositeOperation = 'source-over'; x.globalAlpha = boardAlpha; }
        if (hover >= 0 && !kbMode && rc(hover)[0] === v.y && rc(hover)[1] === v.x && screen === 'game' && !busy()) { x.globalCompositeOperation = 'lighter'; x.globalAlpha = boardAlpha * 0.16; drawPiece(v, cx, cy, sc, now); x.globalCompositeOperation = 'source-over'; x.globalAlpha = boardAlpha; }
      }
      if (selView) { // выбранный кристалл приподнят, ярче и с контуром
        const [v, cx, cy] = selView, lift = 3 + Math.sin(now * 0.008) * 1.2;
        x.globalAlpha = boardAlpha * 0.35; x.fillStyle = '#000'; x.beginPath(); x.ellipse(cx, cy + CS * 0.36, CS * 0.3, CS * 0.08, 0, 0, 6.28); x.fill(); x.globalAlpha = boardAlpha;
        drawPiece(v, cx, cy - lift, 1.1, now);
        x.globalCompositeOperation = 'lighter'; x.globalAlpha = boardAlpha * 0.28; drawPiece(v, cx, cy - lift, 1.1, now); x.globalCompositeOperation = 'source-over'; x.globalAlpha = boardAlpha;
      }
      if (sel >= 0) { x.save(); x.shadowColor = '#ffe27a'; x.shadowBlur = 10; cellRect(sel, null, `rgba(255,236,160,${0.75 + 0.25 * Math.sin(now * 0.008)})`, 2.4); x.restore(); }
      if (aim && screen === 'game') { // прицел молотка
        const t = kbMode ? cursor : hover;
        x.fillStyle = `rgba(150,215,255,${.1 + .05 * Math.sin(now * .006)})`; x.fill(board().clip);
        if (t >= 0) cellRect(t, 'rgba(255,255,255,.2)', '#fff3c4', 3);
      }
      if (kbMode && screen === 'game') cellRect(cursor, null, `rgba(120,240,255,${0.7 + 0.3 * Math.sin(now * 0.01)})`, 2.6);
      // Цепи и камни поверх
      for (let i = 0; i < NN * NN; i++) {
        const o = cellObs[i]; if (!o) continue;
        const [r, c] = rc(i), sx = o.shake && now - o.shake < 220 ? Math.sin((now - o.shake) * 0.12) * 2.5 : 0;
        if (o.lock) x.drawImage(sprites.lock, BX + c * CS + sx, BY + r * CS, CS, CS);
        if (o.gloom) drawGloom(i, o, now);
        else if (o.stone) x.drawImage(sprites.stone[o.stone], BX + c * CS + sx, BY + r * CS, CS, CS);
      }
      if (hint) drawAdvice(now);
      // Затемнение вокруг главного бонуса
      if (dimA > 0.01) {
        const [r, c] = rc(Math.max(0, dimCell)), cx = cellX(c), cy = cellY(r);
        const gr = x.createRadialGradient(cx, cy, CS * 0.6, cx, cy, CS * 3.2);
        gr.addColorStop(0, 'rgba(5,0,20,0)'); gr.addColorStop(1, `rgba(5,0,20,${dimA})`);
        x.fillStyle = gr; x.fill(board().frame);
      }
      for (let q = fxList.length - 1; q >= 0; q--) { const f = fxList[q]; if (now > f.end) { fxList.splice(q, 1); continue; } }
      for (const layer of [1, 2]) for (const f of fxList) if (f.layer === layer) f.draw(now, dt);
      x.restore();
    }

    // ----- Цикл -----
    let lastHud = '';
    function frame(ts) {
      raf = 0;
      if (destroyed) return;
      frames++;
      // При 10–20 кадрах/с финал идёт в реальном времени. Даже после заминки
      // шаг короче интервала между запусками, так что виден каждый бонус.
      const rawDt = lastFrame ? clamp(ts - lastFrame, 0, 110) : 16.7;
      lastFrame = ts;
      if (Math.abs(Math.min(3, window.devicePixelRatio || 1) - dpr) > 0.01) resizeCanvas();
      if (spritesDirty && !dragGrip) buildSprites();
      if (!sprites) buildSprites();
      timeScale = performance.now() < slowUntil ? 0.4 : 1;
      const dt = rawDt * timeScale * testSpeed;
      vis += dt;
      for (let q = timers.length - 1; q >= 0; q--) if (timers[q].at <= vis) { const t = timers[q]; timers.splice(q, 1); t.fn(); }
      if (g) updatePlayer();
      updateParts(dt / 1000);
      flashA *= Math.pow(0.0025, rawDt / 1000 * 2.4);
      if (vis > dimUntil) dimA *= Math.pow(0.02, rawDt / 1000 * 3);
      pollPad(ts);
      updateHint();
      draw(vis, dt / 1000);
      updateHud(rawDt);
      helpTick(vis); shopTick(vis);
      // Автоснижение плотности эффектов при долгих кадрах
      frameAvg += (rawDt - frameAvg) * 0.05;
      if (frameAvg > 40 || (frameAvg > 26 && ['high', 'mid'].includes(settings.quality))) {
        if (++slowFrames > (frameAvg > 40 ? 16 : 120)) {
          slowFrames = 0;
          if (autoDrop < 2) autoDrop++; else if (!lean && isFull()) { lean = true; resizeCanvas(); }
        }
      } else slowFrames = 0;
      if (inst && inst.onFrame) inst.onFrame();
      schedule();
    }
    // Окно вне фокуса и без указателя не рисуется, пока на нём нечему доанимироваться: игра не отнимает процессор у встречи и других разделов.
    let hot = true;
    const settling = () => busy() || parts.length > 0 || fxList.length > 0 || timers.length > 0 || popups.length > 0 || vis < shakeUntil || flashA > 0.01;
    const calcHot = () => (win.matches(':focus-within') && document.hasFocus()) || win.matches(':hover');
    function updateHot() { hot = calcHot(); if (hot) wake(); }
    function schedule() { if (!raf && !destroyed && !minimized && !document.hidden && (hot || settling())) raf = requestAnimationFrame(frame); }
    function wake() { lastFrame = 0; schedule(); }
    on(document, 'visibilitychange', () => { syncAudio(); if (!document.hidden) wake(); });
    for (const ev of ['focusin', 'focusout', 'pointerenter', 'pointerleave']) on(win, ev, updateHot);
    on(window, 'blur', updateHot); on(window, 'focus', updateHot);
    // Клавиши внутри окна игры не доходят до горячих клавиш приложения (Esc диалогов, «нажми и говори» и т. п.)
    for (const ev of ['keydown', 'keyup', 'keypress']) on(host, ev, (e) => { if (e.key !== 'Tab') e.stopPropagation(); });
    on(window, 'pagehide', () => audio?.enable(false));
    on(window, 'pageshow', syncAudio);
    for (const event of ['pointerdown', 'keydown', 'touchend']) on(window, event, () => audio?.resume(), {capture:true, passive:true});

    // ----- HUD -----
    const hud = { lv: $('.lv'), sc: $('.sc'), mv: $('.mv'), moves: $('.moves'), prog: $('.prog'), bar: $('.prog > i'), ps: $$('.prog .ps'), goals: $('.goals') };
    function goalList() {
      if (!g) return [];
      const left = (pred) => cellObs.reduce((n, o) => n + (o && pred(o) ? 1 : 0), 0);
      return ENG.goalState(g).map((G) => {
        let l = G.left;
        if (G.type === 'score') l = Math.max(0, G.target - disp.score);
        if (G.type === 'collect') l = Math.max(0, G.target - disp.collected[G.color]);
        if (G.type === 'ice') l = left((o) => o.ice > 0);
        if (G.type === 'locks') l = left((o) => o.lock > 0);
        if (G.type === 'stones') l = left((o) => o.stone > 0 && !o.gloom);
        if (G.type === 'gloom') l = left((o) => o.gloom > 0);
        if (G.type === 'relics') l = Math.max(0, G.target - disp.relics);
        return { ...G, left: l };
      });
    }
    const GOALS = { ice: 'Лёд', locks: 'Цепи', stones: 'Камни', gloom: 'Морок', relics: 'Фонари' };
    const GEMS = ['Рубины', 'Сапфиры', 'Изумруды', 'Янтарь', 'Аметисты', 'Аквамарины'];
    function goalIcon(G) {
      const I = getIcons();
      return G.type === 'collect' ? I.gem[G.color] : G.type === 'score' ? I.score : I[{ ice: 'ice', locks: 'lock', stones: 'stone', gloom: 'gloom', relics: 'relic' }[G.type]];
    }
    function goalChip(G) {
      const src = goalIcon(G);
      const label = G.left === 0 ? '✓' : G.type === 'score' ? fmt(G.target) : String(G.left);
      const alt = G.type === 'score' ? 'Очки' : G.type === 'collect' ? 'Кристаллы: ' + PAL[G.color].name : GOALS[G.type];
      return `<span class="goal${G.left === 0 ? ' done' : ''}" data-g="${G.type}${G.color ?? ''}"><img src="${src}" alt="${alt}${G.left === 0 ? '. Цель выполнена' : ''}"><em aria-hidden="true">${G.type === 'collect' ? GEMS[G.color] : G.type === 'score' ? 'Очки' : GOALS[G.type]}</em><b${G.left === 0 ? ' aria-hidden="true"' : ''}>${label}</b></span>`;
    }
    const brief = $('.brief.pop'), question = $('.game [data-go="help"]');
    const tasks = { score: 'Набери очки', ice: 'Расколи лёд', stones: 'Разбей камни', locks: 'Сними цепи', gloom: 'Рассей Морок', relics: 'Спусти фонари' };
    function renderTasks(el, goals) {
      el.innerHTML = `<strong>Задание · ${levelName()}</strong>` + goals.map(G => {
        const name = G.type === 'collect' ? GEMS[G.color] : tasks[G.type];
        const value = G.left ? (G.type === 'gloom' ? 'осталось ' + G.left : fmt(G.target - G.left) + ' / ' + fmt(G.target)) : '✓ ' + fmt(G.target);
        return `<div class="objective"><img src="${goalIcon(G)}" alt=""><span>${name}</span><b>${value}</b></div>`;
      }).join('');
    }
    function openBrief() {
      if (screen !== 'game' || !g) return;
      renderTasks(brief, goalList());
      brief.hidden = false;
    }
    function closeBrief() { brief.hidden = true; }
    on(question, 'pointerenter', e => { if (e.pointerType === 'mouse') openBrief(); });
    on(question, 'pointerleave', e => { if (e.relatedTarget !== brief && !brief.contains(e.relatedTarget)) closeBrief(); });
    on(brief, 'pointerleave', e => { if (e.relatedTarget !== question && !question.contains(e.relatedTarget)) closeBrief(); });
    on(question, 'focus', () => { if (question.matches(':focus-visible')) openBrief(); });
    on(question, 'blur', closeBrief);
    function updateHud(rawDt) {
      if (screen === 'help' && backTo === 'game' && g && busy()) updateHelpTasks();
      if (!g || screen !== 'game') return;
      if (shownScore < disp.score) shownScore = Math.min(disp.score, shownScore + Math.max(10, (disp.score - shownScore) * Math.min(1, rawDt / 90)));
      else shownScore = disp.score;
      const st = g.level.stars, goals = goalList(), mv = disp.moves;
      const key = [run.level, Math.round(shownScore), mv, goals.map((q) => q.left).join(',')].join('|');
      if (key === lastHud) return;
      lastHud = key;
      hud.lv.textContent = run.daily ? '★' : run.level;
      hud.sc.textContent = fmt(shownScore);
      hud.mv.textContent = mv;
      hud.moves.classList.toggle('low', mv <= 5 && mv > 0);
      hud.bar.style.width = Math.min(100, shownScore / st[2] * 100) + '%';
      hud.prog.setAttribute('aria-valuemax', st[2]);
      hud.prog.setAttribute('aria-valuenow', Math.min(st[2], disp.score));
      hud.ps.forEach((el, q) => { el.style.left = st[q] / st[2] * 100 + '%'; el.classList.toggle('on', shownScore >= st[q]); });
      // Текущий счёт меняется каждый кадр анимации, а иконки целей — только при сборе.
      const signature = goals.map(q => [q.type, q.color, q.target, q.left].join('/')).join('|');
      if (hud.goals.dataset.state !== signature) {
        hud.goals.dataset.state = signature;
        hud.goals.innerHTML = goals.map(goalChip).join('');
        if (!brief.hidden) renderTasks(brief, goals);
      }
    }

    // ----- Поздравления -----
    const PHR = {
      1: ['Отлично!', 'Молодец!', 'Супер!'],
      2: ['Красавчик!', 'Великолепно!', 'Превосходно!', 'Блестяще!'],
      3: ['Невероятно!', 'Вот это ход!', 'Потрясающе!', 'Шикарно!', 'Мастер кристаллов!'],
    };
    let lastPhrase = '';
    function praiseText(text, cls, px, py) {
      const el = document.createElement('div');
      el.className = 'praise ' + cls; el.textContent = text;
      if (cls !== 'info') for (const old of fxLayer.querySelectorAll('.praise:not(.info)')) old.remove(); // одна фраза за раз
      fxLayer.appendChild(el);
      const half = el.offsetWidth / u / 2 + 10; // фраза целиком внутри окна
      el.style.left = (clamp(px, half, W0 - half) * u) + 'px'; el.style.top = (py * u) + 'px';
      on(el, 'animationend', () => el.remove());
    }
    function praise(sum, cells) {
      const strong = sum.combos.some((c) => c[0] === 'm' || c === 'bb' || c === 'rb');
      let tier = 0;
      if (sum.waves >= 5 || sum.destroyed >= 30 || sum.combos.includes('mm') || (strong && sum.destroyed >= 20)) tier = 3;
      else if (sum.upgrades || sum.created.includes('b') || sum.created.includes('m') || sum.combos.length || sum.waves >= 3 || sum.destroyed >= 16) tier = 2;
      else if (sum.created.length || sum.waves >= 2) tier = 1;
      else if (Math.random() < 0.06) tier = 1; // за простые три — редко
      if (!tier) return;
      const list = PHR[tier].filter((p) => p !== lastPhrase);
      const text = sum.combos.includes('mm') ? 'Сверхновая!' :
        sum.combos.includes('mn') ? 'Двойная волна!' :
        sum.created.includes('m') ? 'Мегакристалл!' :
        sum.waves >= 3 ? `Каскад ×${sum.waves}` : list[Math.floor(Math.random() * list.length)];
      lastPhrase = text;
      // Рядом с комбинацией, но в пределах поля и не по центру поверх всего
      let px = W0 / 2, py = BY + BS * 0.42;
      if (cells && cells.length) { const [r, c] = rc(cells[0]); px = clamp(cellX(c), 130, W0 - 130); py = clamp(cellY(r) - CS * 0.9, BY + 40, BY + BS - 50); }
      praiseText(text, 't' + tier, px, py);
      sfx('praise', tier);
      if (tier === 3) { sparks(px, py, 7, 40, 260, 0.9, 22); sparks(px, py, 4, 20, 200, 0.8, 18); flash(0.18); }
      live.textContent = text;
    }

    // ----- Сюжет: восемь маяков Хрустальной долины -----
    const CHAPTERS = ['Маяк Рассвета', 'Ледяной маяк', 'Маяк в цепях', 'Каменный маяк', 'Маяк Морока', 'Затонувшая башня', 'Сады Морока', 'Сердце горы'];
    const ABOUT = ['Первый свет и первые бонусы', 'Лёд под кристаллами', 'Цепи и камни', 'Глубокий лёд и преграды', 'Всё сразу и ещё сложнее',
      'Спусти фонари к нижнему краю', 'Морок растёт, пока его не трогают', 'Поля с вырезами и последний маяк'];
    const STORY = [
      'Морок погасил восемь маяков Хрустальной долины. Хранительница Искра просит собрать свет кристаллов.',
      'По стеклу маяка побежали первые огоньки. Ещё немного света!',
      'Из темноты выглядывают рубины — Искре нужно именно их тепло.',
      'Последний рывок — и маяк Рассвета вспыхнет над долиной.',
      'Морок сковал второй маяк льдом. Растопи его светом кристаллов.',
      'Под ледяной коркой спят кристаллы. Разбуди их!',
      'Здесь лёд толще: Морок старался. Бей дважды.',
      'Цепи Морока держат последние кристаллы ледяного маяка.',
      'Третий маяк обмотан цепями и завален камнями.',
      'Искра нашла старую кладовую: лёд и фиолетовые аметисты.',
      'Цепи на льду — хитрая ловушка. Попробуй собрать супер-ракету.',
      'Камни сложены ромбом — это печать Морока. Сломай её.',
      'Четвёртый маяк сложен из живого камня. Ему нужны три цвета света.',
      'Глубокий лёд у подножия каменного маяка.',
      'Маяк просыпается — дай ему как можно больше света!',
      'Цепи и камни переплелись. Пропеллеры найдут, где тоньше.',
      'Логово Морока: ледяная рамка и цепи вокруг пятого маяка.',
      'Морок слабеет! Держи свет и не давай льду вернуться.',
      'Последние камни-стражи. За ними — сердце маяка.',
      'Морок цепляется за последний камень. Зажги его маяк — и он отступит к воде.',
      'Башня ушла под воду, но её фонари ещё горят. Спусти их к лестнице.',
      'Узкая шахта: фонарям нужен прямой путь вниз.',
      'Нижний этаж вмёрз в лёд. Фонари согреют его.',
      'Своды обвалились. Разбери завал и выпусти последний свет.',
      'Сюда Морок уносил погасшие огни. Он растёт, пока на него не смотришь.',
      'Морок залёг по углам и ждёт. Не давай ему сойтись.',
      'Живая изгородь из теней встала на пути фонарей.',
      'Сердце сада под льдом. Там Морок и родился.',
      'Гора раскололась надвое. Держи оба склона в поле зрения.',
      'Уступы не дают фонарям упасть. Веди их в обход.',
      'Каменные стражи и тени охраняют кузницу света.',
      'Последний маяк долины. Собери всё, чему научился.',
    ];
    const LAST = ENG.LEVELS.length;
    const chapterOf = (n) => (n <= LAST ? Math.floor((n - 1) / 4) : -1);
    const storyOf = (n) => (n <= LAST ? STORY[n - 1] : `Бесконечные пещеры, зал ${n - LAST}. Морок прячется всё глубже.`);
    const beaconsLit = () => Math.min(CHAPTERS.length, Math.floor((P.top - 1) / 4));
    const levelName = () => run.daily ? 'Испытание дня' : 'Уровень ' + run.level;
    const SHOP = [
      { k: 'r', name: 'Ракета', text: 'Чистит строку или столбец' },
      { k: 'p', name: 'Пропеллер', text: 'Сам летит к самой нужной цели' },
      { k: 'b', name: 'Бомба', text: 'Взрыв 5×5' },
      { k: 'm', name: 'Мегакристалл', text: 'Убирает два цвета' },
      { k: 'moves', name: '+5 ходов', text: 'Больше времени на цель' },
      { k: 'hammer', name: 'Молоток', text: 'Разбивает клетку без хода' },
    ];

    // ----- Игровой процесс -----
    let run = null, introCardTimer = null, pendingResult = null, aim = false;
    const card = $('.card');
    function records() {
      const saved = store.get('records', []);
      return Array.isArray(saved) ? saved.filter((r) => r && Number.isFinite(r.s) && r.s > 0 && Number.isInteger(r.l) && r.l > 0 && Number.isFinite(r.d) && Math.abs(r.d) <= 8.64e15) : [];
    }
    // ----- Путь: открытые уровни, звёзды, осколки и покупки хранятся между визитами -----
    const whole = (v, lo, hi, d) => Number.isInteger(v) && v >= lo && v <= hi ? v : d;
    function loadProgress() {
      const raw = store.get('progress.v1', null), p = raw && typeof raw === 'object' ? raw : {}, lv = {}, boost = {};
      for (const [n, v] of Object.entries(p.lv && typeof p.lv === 'object' ? p.lv : {}))
        if (whole(+n, 1, 9999, 0) && Array.isArray(v) && whole(v[0], 1, 3, 0) && Number.isFinite(v[1]) && v[1] >= 0) lv[+n] = [v[0], Math.round(v[1])];
      for (const it of SHOP) boost[it.k] = whole(p.boost?.[it.k], 0, CFG.shop.max, 0);
      // До появления карты путь начинали заново. Открываем столько уровней, сколько игрок уже проходил.
      const known = raw ? 1 : Math.min(LAST, records().reduce((m, x) => Math.max(m, x.l), 1));
      const d = p.daily && typeof p.daily === 'object' ? p.daily : {};
      return { top: Math.max(whole(p.top, 1, 9999, known), ...Object.keys(lv).map((n) => +n + 1)), coins: whole(p.coins, 0, 1e6, 0), hammer: whole(p.hammer, 0, 9, 2), boost, lv,
        daily: { day: whole(d.day, 0, 99999999, 0), best: whole(d.best, 0, 1e9, 0), stars: whole(d.stars, 0, 3, 0), streak: whole(d.streak, 0, 9999, 0) } };
    }
    const P = loadProgress();
    const saveProgress = () => store.set('progress.v1', P);
    const dayOf = (shift = 0) => { const d = new Date(); d.setDate(d.getDate() - shift); return d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate(); };
    const streak = () => P.daily.day >= dayOf(1) ? P.daily.streak : 0;
    const starSum = () => Object.values(P.lv).reduce((n, v) => n + v[0], 0);
    // Общий счёт — сумма лучших результатов уровней. Текущая партия засчитывается, если она лучше прежней.
    function total() {
      const now = run && !run.daily ? run.level : 0;
      let sum = 0;
      for (const [n, v] of Object.entries(P.lv)) if (+n !== now) sum += v[1];
      return now ? sum + Math.max(P.lv[now]?.[1] || 0, g ? g.score : 0) : sum;
    }
    function updateBest() { const t = total(); if (t > bestNow()) store.set('best', t); }
    function endRun() {
      if (!run) return;
      const t = total(), { name, daily } = run;
      updateBest();
      if (t > 0 && !daily) { // у каждого имени одна строка пути, старые партии остаются в таблице
        const recs = records().filter((x) => !(x.c && x.name === name));
        recs.push({ name, s: t, l: Math.max(run.level, P.top), d: Date.now(), c: 1 });
        recs.sort((a, b) => b.s - a.s); store.set('records', recs.slice(0, 5));
      }
      run = null;
    }
    function newRun(level, daily = 0) { run = { name: '', level, daily, seed: 0, coins: P.coins, boost: daily ? {} : P.boost, cart: {}, earned: 0 }; }
    function startRun(n = P.top) { newRun(n); newLevel(n); }
    function startDaily() { newRun(0, dayOf()); run.seed = run.daily; beginLevel(); }
    // Победа записывается сразу, до салюта: закрытая вкладка её не отнимет.
    function bankWin() {
      const stars = ENG.starsFor(g);
      let coins = CFG.shop.coins(stars, g.score);
      if (run.daily) {
        const d = P.daily, again = d.day === run.daily;
        run.first = !again; run.record = !again || g.score > d.best;
        if (again) coins = 0; else { d.streak = streak() + 1; coins += Math.min(50, d.streak * 5); }
        Object.assign(d, { day: run.daily, best: again ? Math.max(d.best, g.score) : g.score, stars: again ? Math.max(d.stars, stars) : stars });
      } else {
        const old = P.lv[run.level];
        if (old) coins = Math.ceil(coins / 3); // повтор ради звёзд тоже окупается, но не заменяет путь
        run.record = !!old && g.score > old[1];
        P.lv[run.level] = [Math.max(stars, old?.[0] || 0), Math.max(g.score, old?.[1] || 0)];
        P.top = Math.max(P.top, run.level + 1);
        P.boost = {};
      }
      run.stars = stars; run.earned = coins; run.coins += coins;
      P.coins = run.coins; saveProgress();
    }
    function newLevel(n) { run.level = n; run.seed = (Math.random() * 2147483647) | 0; beginLevel(); }
    const curtain = $('.curtain');
    let finalPoints = 0;
    function trackSalute(current, total) {
      curtain.hidden = false;
      curtain.parentNode.classList.add('finishing');
      curtain.querySelector('span').textContent = `Финал · ${current} / ${total}`;
      curtain.style.setProperty('--progress', (current / total * 100) + '%');
    }
    function beginLevel() {
      finalPoints = 0;
      curtain.hidden = true;
      curtain.parentNode.classList.remove('finishing');
      g = ENG.createGame(run.level, run.seed, run.boost, run.daily ? ENG.dailyLevel(run.daily) : undefined); // повтор уровня — с теми же купленными бонусами
      run.rescued = false; aim = false;
      const ch = chapterOf(run.level);
      theme = run.daily || ch < 0 ? THEMES.length - 1 : ch;
      win.style.setProperty('--hue', THEMES[theme][3] + 'deg');
      $('.lore').classList.toggle('lit', run.daily > 0 || P.top > (ch + 1) * 4);
      $('.lore b').textContent = run.daily ? 'Испытание дня' : CHAPTERS[ch] || 'Бесконечные пещеры';
      $('.lore span').textContent = run.daily ? 'Одно поле на всех' : ch < 0 ? `Зал ${run.level - LAST}` : P.top > (ch + 1) * 4 ? 'Маяк горит' : `До маяка: ${(ch + 1) * 4 + 1 - Math.max(P.top, ch * 4 + 1)} ${plural((ch + 1) * 4 + 1 - Math.max(P.top, ch * 4 + 1), 'уровень', 'уровня', 'уровней')}`;
      cursor = [24, 23, 17, 31].find((i) => !g.cells[i].hole) ?? 24;
      queue.length = 0; cur = null; fxList.length = 0; popups.length = 0; sel = -1; interact(); hover = -1;
      pendingResult = null;
      const introDur = syncFromEngine(true);
      shownScore = 0; lastHud = '';
      show('game');
      enqueue({ type: 'wait', dur: reduce() ? 200 : introDur });
      showCard();
      lastInput = vis;
    }
    function showCard() {
      const L = g.level;
      const goals = ENG.goalState(g);
      const desc = goals.map((G) => G.type === 'score' ? `набери ${fmt(G.target)} очков` : G.type === 'collect' ? `собери ${G.target} ${PAL[G.color].name}` : ({ ice: 'разбей весь лёд', locks: 'сними все цепи', stones: 'разбей все камни', gloom: 'рассей Морок', relics: `спусти ${G.target} ${plural(G.target, 'фонарь', 'фонаря', 'фонарей')} к нижнему краю` })[G.type]).join(', ');
      const ch = chapterOf(run.level), bought = Object.values(run.boost || {}).reduce((a, b) => a + b, 0);
      card.innerHTML = `<div class="chap">${run.daily ? new Date().toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' }) : ch >= 0 ? `Глава ${ch + 1} · ${CHAPTERS[ch]}` : 'Бесконечные пещеры'}</div><h2>${levelName()}</h2><p class="story">${run.daily ? 'Одно поле на всех, без покупок и молотка. Лучший счёт хранится до полуночи.' : storyOf(run.level)}</p><div class="cg">${goals.map(goalChip).join('')}</div><p class="ct">${desc[0].toUpperCase() + desc.slice(1)} за ${g.moves} ${plural(g.moves, 'ход', 'хода', 'ходов')}.${L.tip ? '<br>' + L.tip : ''}${bought ? '<br>Твои покупки уже на поле!' : ''}</p><button type="button" class="cgo">К полю</button>`;
      card.inert = false;
      card.classList.remove('off');
      introCardTimer = vis + 5200;
      live.textContent = `${levelName()}. ${desc}.`;
    }
    function hideCard() {
      if (introCardTimer === null) return;
      if (screen === 'game' && card.contains(shadow.activeElement)) focusScreen();
      card.inert = true;
      card.classList.add('off');
      introCardTimer = null;
    }
    const plural = (n, a, b, c) => { const m = n % 100, l = n % 10; return m >= 11 && m <= 14 ? c : l === 1 ? a : l >= 2 && l <= 4 ? b : c; };
    on(card, 'click', hideCard);

    function attempt(a, b) {
      if (screen !== 'game' || busy() || !g || g.won || g.lost) return;
      interact(); sel = -1;
      const res = ENG.trySwap(g, a, b);
      if (!res.valid) {
        if (res.bounce) enqueue({ type: 'swap', a, b, ida: res.ida, idb: res.idb, bounce: true });
        else if (res.blocked) { for (const i of [a, b]) if (cellObs[i] && cellObs[i].lock) cellObs[i].shake = vis; sfx('bad'); }
        if (kbMode) live.textContent = res.bounce ? 'Совпадений нет. Ход сохранён.' : 'Эти клетки нельзя поменять местами.';
        return;
      }
      disp.moves = g.moves;
      playSteps(res, b);
    }
    // Молоток бьёт одну клетку и не тратит ход.
    function toggleAim() {
      if (screen !== 'game' || !g || g.won || g.lost || run.daily) return;
      if (!aim && !P.hammer) { live.textContent = 'Молотков нет. Они продаются в лавке после уровня.'; praiseText('Молотки есть в лавке', 'info', W0 / 2, BY + BS / 2); sfx('bad'); return; }
      hideCard(); interact(); sel = -1; aim = !aim; sfx('click'); syncTools();
      if (aim) live.textContent = 'Выбери клетку для удара. Escape — отменить.';
      cv.focus({ preventScroll: true });
    }
    function useHammer(i) {
      if (busy()) return;
      aim = false; syncTools();
      const res = i >= 0 ? ENG.strike(g, i) : { valid: false };
      if (!res.valid) { sfx('bad'); return; }
      P.hammer--; saveProgress(); syncTools(); interact();
      playSteps(res, i);
    }
    function syncTools() {
      const b = $('.hammer');
      b.querySelector('img').src = getIcons().hammer;
      b.classList.toggle('aim', aim); b.classList.toggle('none', !P.hammer);
      b.hidden = !!run?.daily;
      b.setAttribute('aria-pressed', String(aim)); b.querySelector('i').textContent = P.hammer;
      b.setAttribute('aria-label', `Молоток, осталось ${P.hammer}`);
      cv.classList.toggle('aim', aim);
    }
    on($('.hammer'), 'click', toggleAim);
    function playSteps(res, b) {
      // Поздравление — в момент главного события: сразу после комбинации бонусов или на третьей волне каскада
      const sum = res.summary, early = sum.combos.length || sum.created.includes('b') || sum.created.includes('m');
      const at = early ? 0 : Math.min(2, sum.waves - 1);
      const steps = res.steps.slice();
      let wi = -1, pos = steps.length;
      for (let q = 0; q < steps.length; q++) if (steps[q].type === 'wave' && ++wi === at) { pos = q + 1; break; }
      const w0 = steps.find((st) => st.type === 'wave'), m0 = w0 && w0.events.find((e) => e.type === 'match');
      const cells = m0 ? m0.cells : [b];
      steps.splice(pos, 0, { type: 'call', fn: () => praise(sum, cells) });
      enqueue(...steps, { type: 'call', fn: () => afterMove() });
    }
    function afterMove() {
      reconcile();
      updateBest();
      if (kbMode && screen === 'game') live.textContent = `Очки ${fmt(g.score)}. Осталось ходов ${g.moves}.`;
      if (g.won) {
        const f = ENG.finale(g);
        bankWin();
        finalPoints = f.bonus;
        if (f.rolls) trackSalute(0, f.rolls);
        enqueue(...f.steps, { type: 'wait', dur: reduce() ? 120 : 380 });
        enqueue({ type: 'call', fn: () => { reconcile(); updateBest(); showWin(); } });
      } else if (g.lost) enqueue({ type: 'wait', dur: 500 }, { type: 'call', fn: showLose });
    }
    const WIN_PHR = {
      1: ['Уровень позади — вперёд!', 'Получилось! Дальше будет интереснее', 'Есть! Попробуй собрать больше звёзд'],
      2: ['Отличная игра!', 'Здорово получилось!', 'Ещё немного — и три звезды!'],
      3: ['Ты настоящий мастер кристалликов!', 'Безупречно! Три звезды!', 'Великолепная игра!'],
    };
    function showWin() {
      if (isPanel(screen)) { pendingResult = showWin; return; }
      const stars = run.stars;
      $('.victory .ribbon').textContent = run.daily ? 'Испытание пройдено' : 'Уровень пройден';
      $('.next span').textContent = run.daily ? 'В меню' : 'В лавку';
      $('.ws').textContent = fmt(g.score);
      $('.wtot').textContent = [finalPoints && `Финал +${fmt(finalPoints)}`,
        run.record && 'Новый рекорд!', run.daily ? `Лучший за день ${fmt(P.daily.best)}` : run.level > 1 && `Весь путь ${fmt(total())}`].filter(Boolean).join('  ·  ');
      const ph = WIN_PHR[stars];
      const lit = !run.daily && run.level <= LAST && run.level % 4 === 0;
      $('.phrase').textContent = run.daily ? (P.daily.streak > 1 ? `Дней подряд: ${P.daily.streak}. Завтра будет новое поле.` : 'Завтра будет новое поле. Возвращайся за серией!') : lit ? `${CHAPTERS[chapterOf(run.level)]} зажжён! Свет возвращается в долину.` : ph[Math.floor(Math.random() * ph.length)];
      $('.wcoins').innerHTML = !run.earned ? '' : `<img src="${getIcons().gem[4]}" alt=""> +${run.earned} ${plural(run.earned, 'осколок', 'осколка', 'осколков')}`;
      const big = $$('.stars .big');
      big.forEach((el) => { el.classList.remove('in', 'got'); el.style.opacity = '0'; });
      winStart = vis;
      show('win');
      sfx('win');
      const pos = [[145, 90], [220, 79], [295, 90]].map(([a, b]) => [W0 / 2 + (a - W0 / 2) * menuK, menuY + b * menuK]);
      const reveal = (el, q) => {
        el.style.opacity = ''; el.classList.toggle('got', q < stars); el.classList.add('in');
        if (q < stars && !reduce()) { const [sx, sy] = pos[q]; sparks(sx, sy, 7, 34, 240, 0.9, 20); sfx('star', q); }
      };
      big.forEach((el, q) => {
        if (reduce()) reveal(el, q);
        else after(260 + q * 210, () => { if (screen === 'win') reveal(el, q); });
      });
      live.textContent = `Уровень пройден! Звёзд: ${stars}. Очки: ${fmt(g.score)}.`;
    }
    function showLose() {
      if (isPanel(screen)) { pendingResult = showLose; return; }
      $('.ls').textContent = fmt(g.score);
      const left = ENG.goalState(g).filter((G) => G.left > 0);
      $('.left').innerHTML = left.length ? '<span class="left-label">Осталось</span>' + left.map((G) => goalChip({ ...G, target: G.left })).join('') : '';
      $('.lp').textContent = left.length && left.every((G) => G.left <= Math.max(2, G.target * 0.15)) ? 'Совсем чуть-чуть не хватило!' : 'Попробуй ещё раз: бонусы помогут';
      const price = CFG.shop.rescue, offer = !run.daily && !run.rescued;
      $('.rescue').hidden = !offer;
      $('.rescue').setAttribute('aria-disabled', String(run.coins < price));
      $('.rescue').classList.toggle('poor', run.coins < price);
      $('.rescue').innerHTML = `Ещё 5 ходов <img src="${getIcons().gem[4]}" alt="за осколки"> ${price}`;
      $('.lcoins').textContent = offer ? `У тебя ${run.coins} ${plural(run.coins, 'осколок', 'осколка', 'осколков')}` : '';
      show('lose'); sfx('lose');
      live.textContent = `Ходы закончились. Очки: ${fmt(g.score)}.`;
    }

    // ----- Экраны -----
    const screens = { start: $('.start'), game: $('.game'), win: $('.victory'), lose: $('.lose'), shop: $('.shop'), map: $('.map'), help: $('.help'), settings: $('.settings'), records: $('.records') };
    const isPanel = (name) => name === 'help' || name === 'settings' || name === 'records' || name === 'map';
    const primary = { start: '.play', win: '.next', lose: '.again', shop: '.go', map: '.node.now', help: '.help .back', settings: '.settings .back', records: '.records .back' };
    let backTo = 'start', backFocus = null;
    function focusScreen(name = screen, target = null) {
      if (minimized) return;
      const focus = target && target.isConnected && !target.closest('[inert]') ? target : name === 'game' ? cv : $(primary[name]);
      focus?.focus({ preventScroll: true });
    }
    function show(name, focusTarget = null) {
      if (isPanel(name) && !isPanel(screen)) {
        backTo = screen;
        backFocus = focusTarget || shadow.activeElement;
        focusTarget = null;
      }
      closeBrief();
      screen = name;
      const inside = name === 'game' || (isPanel(name) && backTo === 'game');
      if (inside !== playing) { playing = inside; win.classList.toggle('playing', playing); if (isFull()) applyGeometry(wantU, wx, wy); }
      if (name === 'game') syncTools(); else if (aim) aim = false;
      for (const [n, el] of Object.entries(screens)) {
        el.classList.toggle('off', n !== name);
        el.inert = n !== name;
      }
      cv.inert = name !== 'game';
      if (name !== 'game') { hideCard(); drag = null; sel = -1; interact(); fxLayer.replaceChildren(); }
      if (name === 'start') syncStart();
      if (name === 'map') buildMap();
      if (name === 'shop') syncShop();
      if (name === 'help') { buildHelp(); updateHelpTasks(); }
      if (name === 'settings') syncSettings();
      if (name === 'records') buildRecords();
      focusScreen(name, focusTarget);
    }
    function returnFromPanel() {
      const result = pendingResult;
      pendingResult = null;
      show(backTo === 'game' && !g ? 'start' : backTo, result ? null : backFocus);
      backFocus = null;
      if (result) result();
    }
    function syncStart() {
      const today = P.daily.day === dayOf(), fresh = P.top === 1 && !P.lv[1];
      $('.bestv').textContent = fmt(bestNow());
      $('.beststars').textContent = starSum() ? `★ ${starSum()}` : '';
      $('.play span').textContent = fresh ? 'Играть' : P.top > LAST ? `Пещеры · зал ${P.top - LAST}` : `Продолжить · уровень ${P.top}`;
      $('.dayb small').textContent = today ? `Лучший счёт ${fmt(P.daily.best)}` : streak() ? `Дней подряд: ${streak()}` : 'Новое каждый день';
      $('.dayb').classList.toggle('done', today);
      $('.mapb small').textContent = `${beaconsLit()} из ${CHAPTERS.length} ${plural(CHAPTERS.length, 'маяка', 'маяков', 'маяков')}`;
    }
    // Карта: глава — маяк и четыре уровня со звёздами. Пройденное можно переиграть.
    function buildMap() {
      const node = (n) => {
        const got = P.lv[n]?.[0] || 0, open = n <= P.top, now = n === P.top, label = n > LAST ? n - LAST : n;
        return `<button class="node${now ? ' now' : ''}${got ? ' done' : ''}" type="button" data-n="${n}"${open ? '' : ' disabled'} aria-label="${n > LAST ? 'Зал' : 'Уровень'} ${label}${open ? got ? `, звёзд ${got} из 3` : ', открыт' : ', закрыт'}">${open ? `<b>${label}</b>` : ICON.lock}<span aria-hidden="true">${[1, 2, 3].map((q) => `<i${q <= got ? ' class="on"' : ''}></i>`).join('')}</span></button>`;
      };
      const part = (q, name, text, nodes, lit) => `<section class="chapter${lit ? ' lit' : ''}" data-h="${THEMES[q][3]}"><i class="tower" aria-hidden="true"></i><div><h3>${name}</h3><p>${text}</p><div class="nodes">${nodes.map(node).join('')}</div></div></section>`;
      const deep = P.top > LAST ? Array.from({ length: Math.min(8, P.top - LAST) }, (_, q) => P.top - q).reverse() : [];
      $('.map .total').textContent = `★ ${starSum()} из ${LAST * 3}`;
      $('.map .scroll').innerHTML = CHAPTERS.map((name, q) => part(q, name, ABOUT[q], [1, 2, 3, 4].map((v) => q * 4 + v), P.top > q * 4 + 4)).join('') +
        (deep.length ? part(8, 'Бесконечные пещеры', 'Залы без конца, каждый со своим полем', deep, true) : '');
      for (const el of $$('.chapter')) el.style.setProperty('--h', el.dataset.h + 'deg');
      for (const b of $$('.node:not([disabled])')) on(b, 'click', () => { sfx('click'); startRun(+b.dataset.n); });
      $('.node.now')?.closest('.chapter').scrollIntoView({ block: 'center' });
    }
    on($('.play'), 'click', () => { sfx('click'); startRun(); });
    on($('.dayb'), 'click', () => { sfx('click'); startDaily(); });
    on($('.next'), 'click', () => { sfx('click'); if (run.daily) { goHome(); return; } g = null; run.cart = {}; show('shop'); });
    on($('.go'), 'click', () => { sfx('click'); P.boost = run.boost = run.cart; run.cart = {}; saveProgress(); newLevel(run.level + 1); });
    on($('.rescue'), 'click', () => {
      if (run.coins < CFG.shop.rescue || run.rescued) return;
      P.coins = run.coins -= CFG.shop.rescue; run.rescued = true; saveProgress();
      g.lost = false; g.moves += CFG.shop.extraMoves; disp.moves = g.moves;
      show('game'); sfx('create'); praiseText('+5 ходов', 'info', W0 / 2, BY + BS / 2); interact();
    });
    for (const el of $$('.item')) on(el, 'click', () => buy(el.dataset.k));
    // Молотки копятся в запасе, остальное уходит на следующий уровень.
    const owned = (kk) => kk === 'hammer' ? P.hammer : run.cart[kk] || 0;
    const limit = (kk) => kk === 'hammer' ? 9 : ENG.CONFIG.shop.max;
    function buy(kk) {
      const price = ENG.CONFIG.shop.prices[kk], have = owned(kk);
      if (run.coins < price || have >= limit(kk)) return;
      run.coins -= price; P.coins = run.coins;
      if (kk === 'hammer') P.hammer++; else { run.cart[kk] = have + 1; P.boost = { ...run.cart }; }
      saveProgress(); sfx('create'); syncShop();
      const [ix, iy] = shopPos(kk); sparks(ix, iy, 7, 18, 160, 0.6, 16);
    }
    const el$ = (kk) => $(`.item[data-k="${kk}"]`);
    function shopPos(kk) { const el = el$(kk), r0 = el.getBoundingClientRect(), rb = cv.getBoundingClientRect(); return [(r0.left - rb.left + r0.width / 2) / u, (r0.top - rb.top + 28 * u) / u]; }
    function syncShop() {
      if (!run) return;
      $('.cv').textContent = run.coins;
      for (const im of $$('img.coin')) im.src = getIcons().gem[4];
      const lit = beaconsLit();
      $('.beacons').innerHTML = run.level <= LAST ? CHAPTERS.map((n, q) => `<i class="${q < lit ? 'lit' : ''}" title="${n}"></i>`).join('') + `<span>${lit === CHAPTERS.length ? 'Все маяки горят!' : `Маяков зажжено: ${lit} из ${CHAPTERS.length}`}</span>` : `<span>Бесконечные пещеры, зал ${run.level - LAST}</span>`;
      for (const it of SHOP) {
        const el = el$(it.k), have = owned(it.k), price = ENG.CONFIG.shop.prices[it.k];
        const reason = have >= limit(it.k) ? 'Лимит покупок' : run.coins < price ? 'Не хватает осколков' : '';
        el.querySelector('.cnt').textContent = have ? '×' + have : '';
        el.querySelector('span').textContent = reason || it.text;
        el.classList.toggle('poor', !!reason);
        el.setAttribute('aria-disabled', String(!!reason));
        el.setAttribute('aria-label', `${it.name}. ${it.text}. Цена ${price}. ${it.k === 'hammer' ? 'В запасе' : 'Куплено'} ${have}.${reason ? ' ' + reason + '.' : ''}`);
      }
    }
    function goHome() { endRun(); g = null; show('start'); }
    on($('.again'), 'click', () => { sfx('click'); beginLevel(); });
    for (const el of $$('[data-act="retry"]')) on(el, 'click', () => { sfx('click'); beginLevel(); });
    for (const el of $$('[data-act="home"]')) on(el, 'click', () => { sfx('click'); goHome(); });
    for (const el of $$('[data-go]')) on(el, 'click', () => { sfx('click'); show(el.dataset.go, el); });
    for (const el of $$('.back')) on(el, 'click', () => { sfx('click'); returnFromPanel(); });

    function syncSettings() {
      $$('.seg.q button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.q === settings.quality)));
      $('.sw.rm').setAttribute('aria-checked', String(settings.reduce));
      $('.sw.ah').setAttribute('aria-checked', String(settings.autoHint));
      $('.vm').value = Math.round(settings.music * 100); $('.vmo').textContent = Math.round(settings.music * 100) + '%';
      $('.vs').value = Math.round(settings.sfx * 100); $('.vso').textContent = Math.round(settings.sfx * 100) + '%';
      win.classList.toggle('reduce', settings.reduce);
    }
    for (const b of $$('.seg.q button')) on(b, 'click', () => { settings.quality = b.dataset.q; autoDrop = 0; saveSettings(); syncSettings(); resizeCanvas(); sfx('click'); });
    on($('.sw.rm'), 'click', () => { settings.reduce = !settings.reduce; saveSettings(); syncSettings(); sfx('click'); });
    on($('.sw.ah'), 'click', () => { settings.autoHint = !settings.autoHint; saveSettings(); syncSettings(); sfx('click'); });
    for (const [sel, key] of [['.vm', 'music'], ['.vs', 'sfx']]) on($(sel), 'input', (e) => {
      settings[key] = +e.target.value / 100; saveSettings(); syncSettings();
      audio?.volumes();
    });
    on($('.vs'), 'change', () => sfx('match', 3, 1));
    syncSettings();

    function buildRecords() {
      const recs = records();
      $('.empty').hidden = recs.length > 0;
      $('.recs').hidden = recs.length === 0;
      $('.recs').innerHTML = recs.map((r) => `<li><span class="rs">${fmt(r.s)}</span><span class="rl">уровень ${r.l}<br>${new Date(r.d).toLocaleDateString('ru-RU')}</span></li>`).join('');
      $$('.recs .rs').forEach((el, i) => {
        if (typeof recs[i].name !== 'string' || !recs[i].name) return;          // имени здесь не спрашивают: данные приложения игре не передаются
        const who = document.createElement('small');
        who.textContent = recs[i].name.slice(0, 18);
        el.prepend(who);
      });
    }

    // ----- Справка с живыми иллюстрациями -----
    let helpCanv = [];
    function updateHelpTasks() {
      const block = $('.help .brief');
      block.hidden = backTo !== 'game' || !g;
      if (block.hidden) return;
      const goals = goalList();
      const key = run.level + '/' + run.daily + '/' + goals.map(a => a.left).join('/');
      if (block.dataset.key === key) return;
      block.dataset.key = key;
      renderTasks(block, goals);
    }
    function buildHelp() {
      const sc = $('.help .scroll');
      if (sc.dataset.built) { sc.scrollTop = 0; return; }
      const row = (id, title, text) => `<div class="hrow"><canvas data-h="${id}" aria-hidden="true"></canvas><div><b>${title}</b><span>${text}</span></div></div>`;
      sc.innerHTML = `
        <div class="brief sec" hidden></div>
        <div class="sec"><h3>Правила</h3>
          <p>Меняй местами два соседних кристалла по горизонтали или вертикали. Три и больше одинаковых в линию или квадратом 2×2 исчезают, сверху падают новые.</p>
          <p>Успешная перестановка тратит один ход. Выполни цель уровня, пока есть ходы.</p>
          <p>Лампочка, клавиша H или Y на геймпаде покажут полезный обмен и его результат. Подсказка бесплатна. Двигай первый камень по стрелке.</p>
          <p>Стрелки или WASD — движение, Enter или пробел — выбор. На Xbox используй стик или крестовину, A для выбора, B для отмены, X для справки и Menu для настроек.</p>
          ${row('m3', 'Три в ряд', 'Обычная комбинация: 100 очков за кристалл.')}
        </div>
        <div class="sec"><h3>Особые кристаллы</h3>
          ${row('rocket', '4 в линию — ракета', 'Очищает всю строку или весь столбец — в ту же сторону, в какую лежала четвёрка.')}
          ${row('prop', 'Квадрат 2×2 — пропеллер', 'Сбивает соседей крестом, взлетает и бьёт самую полезную цель: лёд, цепь, камень или нужный цвет.')}
          ${row('bomb', '5 буквой Т или Г — бомба', 'Взрывает квадрат 5×5 вокруг себя.')}
          ${row('mega', '5 в линию — мегакристалл', 'Сдвинь на обычный кристалл. Первая волна уберёт его цвет, вторая — самый частый из оставшихся.')}
          <p>Две тройки за один обмен дают две ракеты. Добавь к квадрату пятый кристалл, чтобы получить суперпропеллер. Крест из пяти кристаллов или буква Т либо Г из шести и более дают супербомбу.</p>
          <p>Бонус срабатывает, если сдвинуть его на соседнюю клетку, собрать в комбинацию или задеть другим бонусом — тогда начинается цепная реакция.</p>
        </div>
        <div class="sec"><h3>Комбинации бонусов</h3>
          <p>Поменяй местами два бонуса — они сработают вместе.</p>
          ${row('rr', 'Ракета + ракета', '«Звезда»: строка, столбец и обе диагонали.')}
          ${row('rb', 'Ракета + бомба', 'Три строки и три столбца.')}
          ${row('bb', 'Бомба + бомба', 'Огромный взрыв 7×7.')}
          ${row('pp', 'Пропеллер + пропеллер', 'Три пропеллера летят к трём целям.')}
          ${row('pr', 'Пропеллер + ракета', 'Пропеллер уносит ракету к цели и запускает её там.')}
          ${row('pb', 'Пропеллер + бомба', 'Пропеллер доставляет бомбу к цели.')}
          ${row('mr', 'Мегакристалл + ракета', 'Все кристаллы цвета ракеты становятся ракетами и стреляют.')}
          ${row('mb', 'Мегакристалл + бомба', 'Все кристаллы цвета бомбы становятся бомбами.')}
          ${row('mp', 'Мегакристалл + пропеллер', 'Целая эскадрилья пропеллеров.')}
          ${row('mm', 'Два мегакристалла', 'Очищают всё поле.')}
        </div>
        <div class="sec"><h3>Превращение — супер-бонусы</h3>
          <p>Собери новый бонус так, чтобы в фигуру попал уже стоящий бонус того же вида: старый не взорвётся, а вольётся в новый. Получится супер-бонус с золотым сиянием.</p>
          ${row('up', 'Супер-ракета', 'Ракета внутри новой четвёрки. Чистит три линии сразу.')}
          ${row('upb', 'Супер-бомба', 'Бомба внутри новой фигуры Т или Г. Взрыв 7×7.')}
          <p>Супер-пропеллер на месте цели взрывает квадрат 3×3. В сочетаниях каждый супер-бонус добавляет мощи: шире линии, больше взрыв, больше пропеллеров.</p>
        </div>
        <div class="sec"><h3>Лавка и маяки</h3>
          <p>За каждый пройденный уровень дают осколки, и чем больше звёзд и очков, тем их больше. После уровня открывается лавка: ракета, пропеллер, бомба, мегакристалл или +5 ходов. Купленное появится на поле следующего уровня в случайных клетках.</p>
          ${row('hammer', 'Молоток', 'Один удар по любой клетке, ход не тратится. Кнопка на поле, клавиша E или RB на геймпаде.')}
          <p>Каждые четыре уровня зажигают один из восьми маяков Хрустальной долины. Путь, звёзды, осколки и покупки сохраняются в браузере. На карте можно вернуться к любому пройденному уровню.</p>
          <p>Испытание дня одинаково для всех: одно поле и один набор кристаллов до полуночи.</p>
        </div>
        <div class="sec"><h3>Препятствия</h3>
          ${row('ice', 'Лёд', 'Лежит под кристаллом. Трескается, когда кристалл над ним исчезает. Двойной лёд — в два удара.')}
          ${row('lock', 'Цепь', 'Кристалл в цепи нельзя двигать. Собери его в комбинацию или задень бонусом — цепь спадёт.')}
          ${row('relic', 'Фонарь', 'Не собирается и не бьётся. Убирай кристаллы под ним, пока он не дойдёт до золотой стрелки внизу. Его можно двигать в сторону, если обмен даёт комбинацию.')}
          ${row('gloom', 'Морок', 'Рассеивается от соседней комбинации или бонуса. Если за ход не задеть ни одного клочка, вырастет ещё один.')}
          ${row('stone', 'Камень', 'Занимает клетку. Разбивается соседней комбинацией или бонусом. Крепкий — в два удара.')}
        </div>
        <div class="sec"><h3>Очки и звёзды</h3>
          <p>100 очков за кристалл, больше — за лёд, цепи, камни и создание бонусов. Каждая следующая волна каскада дороже: ×1,5, ×2, ×2,5… При победе оставшиеся ходы дают ракеты и очки. Все бонусы на поле срабатывают по очереди, даже если ты выиграл последним ходом.</p>
          <p>Звёзды даются за очки уровня: первая — за выполненную цель.</p>
        </div>
        <div class="sec"><h3>Управление</h3>
          <div class="keys">
            <kbd>Мышь, палец</kbd><span>перетащи кристалл на соседнюю клетку или нажми на два соседних по очереди</span>
            <kbd>Стрелки</kbd><span>выбор клетки; со взятым кристаллом — ход в эту сторону</span>
            <kbd>Enter, пробел</kbd><span>взять или поставить кристалл</span>
            <kbd>Esc</kbd><span>отменить выбор, назад</span>
            <kbd>Геймпад</kbd><span>крестовина и стик — выбор, A — взять или подтвердить, B — отменить. В лавке Start — к следующему уровню</span>
            <kbd>Alt + M</kbd><span>открыть игру</span>
          </div>
        </div>
        <p class="author">Автор: Calleograph</p>`;
      sc.dataset.built = '1';
      helpCanv = [...sc.querySelectorAll('canvas[data-h]')].map((c) => ({ c, id: c.dataset.h, w: 0 }));
    }
    function shopTick(now) {
      if (screen !== 'shop') return;
      for (const c of $$('.items canvas')) {
        const pw = Math.round(54 * k);
        if (c.width !== pw) { c.width = pw; c.height = pw; }
        const hx = c.getContext('2d'); hx.setTransform(k, 0, 0, k, 0, 0); hx.clearRect(0, 0, 54, 54);
        drawHelp(hx, c.dataset.h, now);
      }
    }
    function helpTick(now) {
      if (screen !== 'help' || !helpCanv.length) return;
      const sc = $('.help .scroll'), top = sc.scrollTop, hgt = sc.clientHeight;
      for (const h of helpCanv) {
        const pw = Math.round(136 * k), ph = Math.round(56 * k);
        if (h.c.width !== pw) { h.c.width = pw; h.c.height = ph; }
        const y = h.c.offsetTop - sc.offsetTop;
        if (y + h.c.offsetHeight < top - 20 || y > top + hgt + 20) continue; // рисуем только видимые
        const hx = h.c.getContext('2d'); hx.setTransform(k, 0, 0, k, 0, 0); hx.clearRect(0, 0, 136, 56);
        drawHelp(hx, h.id, now);
      }
    }
    function drawHelp(hx, id, now) {
      const prev = x; x = hx; // те же функции отрисовки, другой холст
      const gem = (c, px, py, s = 0.42) => { const S = CS * SPR * s; x.drawImage(sprites.gem[c], px - S / 2, py - S / 2, S, S); };
      const piece = (kind, c, px, py, s = 0.62) => drawPiece({ kind, color: c, ph: 0.3 }, px, py, s, now);
      const arrow = (px) => { x.fillStyle = '#ffd84a'; x.beginPath(); x.moveTo(px, 22); x.lineTo(px + 10, 28); x.lineTo(px, 34); x.closePath(); x.fill(); };
      const plus = (px) => { x.fillStyle = '#ffd84a'; x.fillRect(px - 5, 26.5, 10, 3); x.fillRect(px - 1.5, 23, 3, 10); };
      const mini = (pred, px = 92) => { // мини-поле 5×5 с подсветкой зоны поражения
        const s = 8.4, pulse = 0.55 + 0.45 * Math.sin(now * 0.006);
        for (let r = 0; r < 5; r++) for (let c = 0; c < 5; c++) {
          const hit = pred(r, c);
          x.fillStyle = hit ? `rgba(255,214,90,${0.35 + 0.55 * pulse})` : 'rgba(140,120,230,.25)';
          x.fillRect(px + c * (s + 1), 5 + r * (s + 1), s, s);
        }
      };
      const loop = (now % 2400) / 2400;
      switch (id) {
        case 'm3': { const g0 = loop < 0.5; for (let q = 0; q < 3; q++) gem(0, 24 + q * 26, 28, g0 ? 0.42 : 0.42 * Math.max(0, 1 - (loop - 0.5) * 4)); gem(1, 102, 28); gem(3, 124, 28, 0.3); break; }
        case 'rocket': for (let q = 0; q < 4; q++) gem(1, 12 + q * 18, 28, 0.32); arrow(82); piece('rh', 1, 114, 28, 0.62); break;
        case 'prop': for (let q = 0; q < 4; q++) gem(3, 18 + (q % 2) * 20, 18 + Math.floor(q / 2) * 20, 0.3); arrow(66); piece('p', 3, 104, 28, 0.6); break;
        case 'bomb': for (let q = 0; q < 3; q++) gem(4, 10 + q * 17, 12, 0.27); gem(4, 27, 29, 0.27); gem(4, 27, 46, 0.27); arrow(64); piece('b', 4, 104, 29, 0.6); break;
        case 'mega': for (let q = 0; q < 5; q++) gem(0, 8 + q * 14, 28, 0.25); arrow(78); drawMega(112, 28, 15, now); break;
        case 'rr': piece('rh', 0, 16, 28, 0.42); plus(38); piece('rv', 2, 58, 28, 0.42); mini((r, c) => r === 2 || c === 2 || r === c || r + c === 4); break;
        case 'rb': piece('rh', 0, 16, 28, 0.42); plus(38); piece('b', 4, 58, 28, 0.42); mini((r, c) => Math.abs(r - 2) <= 1 || Math.abs(c - 2) <= 1); break;
        case 'bb': piece('b', 1, 16, 28, 0.42); plus(38); piece('b', 4, 58, 28, 0.42); mini(() => true); break;
        case 'pp': piece('p', 3, 16, 28, 0.42); plus(38); piece('p', 5, 58, 28, 0.42); mini((r, c) => (r === 2 && Math.abs(c - 2) <= 1) || (c === 2 && Math.abs(r - 2) <= 1) || (r === 0 && c === 4) || (r === 4 && c === 0) || (r === 0 && c === 0)); break;
        case 'pr': piece('p', 3, 16, 28, 0.42); plus(38); piece('rh', 0, 58, 28, 0.42); mini((r, c) => r === 0); break;
        case 'pb': piece('p', 3, 16, 28, 0.42); plus(38); piece('b', 4, 58, 28, 0.42); mini((r, c) => r <= 2 && c >= 2); break;
        case 'mr': drawMega(16, 28, 11, now); plus(38); piece('rh', 0, 58, 28, 0.42); arrow(78); piece('rh', 0, 104, 18, 0.34); piece('rv', 0, 124, 38, 0.34); piece('rh', 0, 104, 42, 0.3); break;
        case 'mb': drawMega(16, 28, 11, now); plus(38); piece('b', 4, 58, 28, 0.42); arrow(78); piece('b', 4, 102, 20, 0.34); piece('b', 4, 124, 36, 0.34); break;
        case 'mp': drawMega(16, 28, 11, now); plus(38); piece('p', 2, 58, 28, 0.42); arrow(78); piece('p', 2, 100, 16, 0.3); piece('p', 2, 122, 26, 0.3); piece('p', 2, 104, 42, 0.3); break;
        case 'mm': drawMega(16, 28, 11, now); plus(38); drawMega(58, 28, 11, now + 500); mini(() => true); break;
        case 'ice': x.drawImage(sprites.ice[2], 10, 6, 44, 44); gem(5, 32, 28, 0.36); x.drawImage(sprites.ice[1], 76, 6, 44, 44); gem(2, 98, 28, 0.36); break;
        case 'lock': gem(4, 40, 28, 0.38); x.drawImage(sprites.lock, 18, 6, 44, 44); arrow(76); gem(4, 110, 28, 0.38); break;
        case 'stone': x.drawImage(sprites.stone[2], 14, 6, 44, 44); arrow(68); x.drawImage(sprites.stone[1], 88, 6, 44, 44); break;
        case 'relic': piece('o', -1, 40, 28, 0.66); arrow(72); x.fillStyle = '#ffd877'; x.beginPath(); x.moveTo(96, 22); x.lineTo(124, 22); x.lineTo(110, 38); x.closePath(); x.fill(); break;
        case 'gloom': x.drawImage(sprites.gloom, 8, -4, 64, 64); arrow(74); x.save(); x.globalAlpha = loop; x.drawImage(sprites.gloom, 84, 4, 48, 48); x.restore(); break;
        case 'hammer': x.drawImage(sprites.hammer, 6, -4, 64, 64); arrow(74); x.save(); x.globalAlpha = 1 - loop; x.drawImage(sprites.stone[1], 90, 6, 40, 40); x.restore(); break;
        case 'ihammer': x.drawImage(sprites.hammer, -4, -4, 62, 62); break;
        case 'ir': piece('rh', 1, 27, 27, 0.78); break;
        case 'ip': piece('p', 3, 27, 27, 0.74); break;
        case 'ib': piece('b', 4, 27, 29, 0.74); break;
        case 'im': drawMega(27, 27, 19, now); break;
        case 'imoves': gem(5, 27, 27, 0.66); x.font = `900 20px ${FF}`; x.textAlign = 'center'; x.textBaseline = 'middle'; x.lineWidth = 4; x.strokeStyle = '#2a0b5c'; x.strokeText('+5', 27, 29); x.fillStyle = '#fff'; x.fillText('+5', 27, 29); break;
        case 'up': piece('rh', 0, 16, 28, 0.42); plus(36); gem(0, 52, 28, 0.3); gem(0, 64, 28, 0.3); gem(0, 76, 28, 0.3); arrow(88); drawPiece({ kind: 'rh', color: 0, ph: 0.3, up: 1 }, 118, 28, 0.5, now); break;
        case 'upb': piece('b', 4, 16, 28, 0.42); plus(36); gem(4, 52, 22, 0.26); gem(4, 64, 22, 0.26); gem(4, 64, 34, 0.26); arrow(88); drawPiece({ kind: 'b', color: 4, ph: 0.3, up: 1 }, 118, 28, 0.5, now); break;
      }
      x = prev;
    }

    // ----- Ввод: мышь, касание, клавиатура, геймпад -----
    const toCell = (e) => {
      const r = cv.getBoundingClientRect(), lx = (e.clientX - r.left) / u, ly = (e.clientY - r.top) / u;
      const c = Math.floor((lx - BX) / CS), rr0 = Math.floor((ly - BY) / CS);
      return c >= 0 && c < NN && rr0 >= 0 && rr0 < NN ? rr0 * NN + c : -1;
    };
    let drag = null;
    let search = null, explain = false, tip = '';
    function interact() { lastInput = vis; hint = null; search = null; explain = false; tip = ''; }
    function clickCell(i) {
      if (i < 0 || !g || busy() || g.won || g.lost) return;
      if (sel < 0) { if (g.cells[i].piece) { sel = i; sfx('select'); } return; }
      if (sel === i) { sel = -1; return; }
      if (ENG.adjacent(NN, sel, i)) { attempt(sel, i); return; }
      sel = g.cells[i].piece ? i : -1;
      if (sel >= 0) sfx('select');
    }
    on(cv, 'pointerdown', (e) => {
      if (screen !== 'game' || e.button !== 0 || drag) return;
      cv.focus({ preventScroll: true });
      interact(); kbMode = false;
      if (introCardTimer !== null) { hideCard(); return; }
      if (busy() || !g || g.won || g.lost) return;
      const i = toCell(e);
      if (aim) { e.preventDefault(); useHammer(i); return; }
      if (i < 0) { sel = -1; return; }
      drag = { id: e.pointerId, i, x0: e.clientX, y0: e.clientY, done: false };
      cursor = i;
      capture(cv, e);
      e.preventDefault();
    });
    function swipe(e) {
      if (!drag || e.pointerId !== drag.id || drag.done) return;
      const dx = (e.clientX - drag.x0) / u, dy = (e.clientY - drag.y0) / u;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < CS * 0.32) return;
      drag.done = true;
      const [r, c] = rc(drag.i);
      const tr = Math.abs(dx) > Math.abs(dy) ? r : r + Math.sign(dy), tc = Math.abs(dx) > Math.abs(dy) ? c + Math.sign(dx) : c;
      if (tr >= 0 && tr < NN && tc >= 0 && tc < NN) attempt(drag.i, tr * NN + tc);
    }
    on(cv, 'pointermove', (e) => {
      if (screen !== 'game') return;
      hover = e.pointerType === 'mouse' ? toCell(e) : -1;
      swipe(e);
    });
    const up = (e) => {
      if (!drag || e.pointerId !== drag.id) return;
      if (e.type === 'pointerup') {
        swipe(e);
        if (!drag.done) clickCell(drag.i);
      }
      drag = null;
    };
    on(cv, 'pointerup', up); on(cv, 'pointercancel', up); on(cv, 'lostpointercapture', up);
    on(cv, 'pointerleave', () => { hover = -1; });

    const colors = ['Красный', 'Синий', 'Зелёный', 'Золотой', 'Фиолетовый', 'Голубой'];
    const kinds = { n: 'кристалл', rh: 'горизонтальная ракета', rv: 'вертикальная ракета', p: 'пропеллер', b: 'бомба', m: 'мегакристалл', o: 'фонарь' };
    function announceCell() {
      if (!g) return;
      const [r, c] = rc(cursor), { piece, lock, ice, stone, gloom, hole } = g.cells[cursor];
      const item = piece ? [colors[piece.color], kinds[piece.kind], piece.up && 'усиление', lock && 'цепь', ice && 'лёд', sel === cursor && 'выбран'].filter(Boolean).join(', ')
        : gloom ? 'Морок' : stone ? 'Камень' : hole ? 'Вырез' : 'Пусто';
      live.textContent = `Строка ${r + 1}, столбец ${c + 1}. ${item}.`;
    }
    cv.tabIndex = 0;
    cv.setAttribute('role', 'application');
    cv.setAttribute('aria-label', 'Поле 7 на 7. Стрелки или WASD — выбор клетки, Enter или пробел — взять кристалл, H — подсказка, E — молоток, Escape — отменить выбор.');
    on(cv, 'focus', () => { if (cv.matches(':focus-visible')) { kbMode = true; announceCell(); } });
    on(cv, 'blur', () => { kbMode = false; });

    function moveCursor(dr, dc) {
      if (busy() || !g || g.won || g.lost) return;
      const [r, c] = rc(sel >= 0 ? sel : cursor);
      let nr = clamp(r + dr, 0, NN - 1), nc = clamp(c + dc, 0, NN - 1);
      // Вырезы курсор перешагивает, с взятым кристаллом — нет: обмен только с соседом.
      while (sel < 0 && holeAt(nr, nc)) { nr += dr; nc += dc; if (nr < 0 || nc < 0 || nr >= NN || nc >= NN) return; }
      if (sel >= 0) {
        if (nr === r && nc === c) return;
        const from = sel;
        cursor = nr * NN + nc;
        attempt(from, cursor);
        return;
      }
      cursor = nr * NN + nc;
      announceCell();
    }
    function confirmKey() {
      if (introCardTimer !== null) { hideCard(); return; }
      if (aim) { useHammer(cursor); return; }
      clickCell(cursor);
      if (!busy()) announceCell();
    }
    function back() {
      if (aim) toggleAim();
      else if (screen === 'game' && sel >= 0) { sel = -1; announceCell(); }
      else if (screen === 'game' && introCardTimer !== null) hideCard();
      else if (isPanel(screen)) returnFromPanel();
      else toggleMin();
    }
    on(win, 'keydown', (e) => {
      if (minimized || e.ctrlKey || e.altKey || e.metaKey) return; // горячие клавиши приложения не трогаем
      if (screen !== 'game' && screen !== 'help' && menuKeys[e.code] &&
          !(e.target.matches('input[type="range"]') && (e.code === 'ArrowLeft' || e.code === 'ArrowRight'))) {
        stepFocus(screens[screen], e.target, menuKeys[e.code] * (screen === 'map' && /Up|Down/.test(e.code) ? 4 : 1), $(primary[screen]));
        e.preventDefault(); e.stopPropagation(); return;
      }
      if (screen === 'game' && e.code === 'KeyE') {
        if (!e.repeat) { kbMode = true; toggleAim(); }
        e.preventDefault(); e.stopPropagation(); return;
      }
      if (screen === 'game' && e.code === 'KeyH') {
        if (!e.repeat) requestAdvice();
        e.preventDefault(); e.stopPropagation(); return;
      }
      if (e.key === 'Escape') {
        if (!brief.hidden) closeBrief();
        else if (!e.repeat) back();
        e.preventDefault(); e.stopPropagation(); return;
      }
      if (screen !== 'game' || e.target !== cv) return;
      const dirs = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1],
        KeyW: [-1, 0], KeyS: [1, 0], KeyA: [0, -1], KeyD: [0, 1] };
      const dir = dirs[e.code] || dirs[e.key];
      if (dir) { interact(); hideCard(); kbMode = true; moveCursor(...dir); }
      else if (e.key === 'Enter' || e.key === ' ') { if (!e.repeat) { interact(); kbMode = true; confirmKey(); } }
      else return;
      e.preventDefault(); e.stopPropagation();
    });


    function pollPad(ts) {
      const fired = readPad(ts);
      if (!fired) return;
      interact();
      if (screen === 'game') {
        kbMode = true;
        if (fired.start || fired.x) { show(fired.start ? 'settings' : 'help', cv); return; }
        cv.focus({ preventScroll: true });
        if (fired.y) requestAdvice();
        else if (fired.rb) toggleAim();
        else if (fired.b && aim) toggleAim();
        else if (fired.b) { sel = -1; hideCard(); announceCell(); }
        else if (fired.a) confirmKey();
        else { hideCard(); moveCursor(fired.dy, fired.dx); }
        return;
      }
      if ((fired.b || fired.start) && isPanel(screen)) { returnFromPanel(); return; }
      if (screen === 'help' && fired.dy) {
        $('.help .scroll').scrollBy(0, fired.dy * 100 * u);
        return;
      }
      const focus = shadow.activeElement;
      if (fired.start) $(primary[screen]).click();
      else if (fired.a) (screens[screen].contains(focus) ? focus : $(primary[screen])).click();
      else if (fired.dx && focus?.matches('input[type="range"]')) {
        focus.stepUp(fired.dx);
        focus.dispatchEvent(new Event('input'));
        focus.dispatchEvent(new Event('change'));
      } else stepFocus(screens[screen], focus, fired.dx || fired.dy * (screen === 'map' ? 4 : 1), $(primary[screen]));
    }

    function drawAdvice(now) {
      const [r, c] = rc(hint[0]), [r2, c2] = rc(hint[1]);
      const cx = cellX((c + c2) / 2), cy = cellY((r + r2) / 2);
      x.save();
      const ax = BX + c * CS, ay = BY + r * CS;
      const w = (c2 - c + 1) * CS, h = (r2 - r + 1) * CS;
      if (explain) {
        x.fillStyle = 'rgba(5,12,26,.42)';
        rr(x, ax, ay, w, h, 11); x.rect(BX, BY, BS, BS); x.fill('evenodd');
      }
      x.lineWidth = 3.5; x.strokeStyle = '#ffdb88';
      rr(x, ax + 1.5, ay + 1.5, w - 3, h - 3, 10); x.stroke();
      x.save();
      x.translate(cx, cy); if (r2 > r) x.rotate(Math.PI / 2);
      const shift = reduce() ? 0 : 1.9 * Math.sin(now * .009);
      x.beginPath(); x.arc(0, 0, 15, 0, Math.PI * 2); x.fillStyle = '#ffdb88'; x.fill();
      x.translate(shift, 0); x.strokeStyle = '#152137'; x.lineCap = 'round'; x.lineJoin = 'round';
      x.beginPath(); x.moveTo(-8, 0); x.lineTo(8, 0); x.moveTo(2, -6); x.lineTo(8, 0); x.lineTo(2, 6); x.stroke();
      x.restore();
      if (explain) {
        x.font = 'bold 21px ' + FF; x.textAlign = 'center'; x.textBaseline = 'middle';
        const width = Math.min(BS - 8, x.measureText(tip).width + 36);
        const tx = clamp(cx, BX + width / 2 + 4, BX + BS - width / 2 - 4);
        const ty = r < 3 ? ay + h + 30 : ay - 30;
        x.fillStyle = '#ffdf9a'; rr(x, tx - width / 2, ty - 21, width, 42, 12); x.fill();
        x.fillStyle = '#122039'; x.fillText(tip, tx, ty + 1, width - 18);
      }
      x.restore();
    }

    function requestAdvice() {
      if (screen !== 'game' || !g || g.won || g.lost || drag) return;
      hideCard(); interact(); sel = -1; explain = true;
      cv.focus({ preventScroll: true });
    }
    on($('.advice'), 'click', requestAdvice);

    function updateHint() {
      if (introCardTimer !== null && vis > introCardTimer && !card.contains(shadow.activeElement)) hideCard();
      if (screen !== 'game' || !g || busy() || g.won || g.lost || hint || sel >= 0 || drag || introCardTimer !== null) return;
      if (!explain && (!settings.autoHint || vis - lastInput < 9000)) return;
      if (!search) search = ENG.advice(g);
      const deadline = performance.now() + 3;
      let step;
      do { step = search.next(); } while (!step.done && performance.now() < deadline);
      if (!step.done) return;
      const choice = step.value;
      search = null;
      if (!choice) { interact(); return; }
      hint = choice.move;
      if (!explain) return;
      const { focus, points, bonus, waves } = choice;
      const bonusName = { rh: 'Ракета', rv: 'Ракета', b: 'Бомба', m: 'Мегакристалл', p: 'Пропеллер' };
      if (choice.won) tip = 'Ход до победы';
      else if (focus?.type === 'collect') tip = ['Красные', 'Синие', 'Зелёные', 'Золотые', 'Фиолетовые', 'Голубые'][focus.color] + ' +' + focus.gain;
      else if (focus && focus.type !== 'score') tip = GOALS[focus.type] + ' −' + focus.gain;
      else if (choice.lower > 0) tip = 'Фонарь ниже на ' + Math.ceil(choice.lower);
      else if (choice.cracks) tip = 'Трещины ×' + choice.cracks;
      else tip = (bonusName[bonus] || (waves > 1 ? 'Каскад ×' + waves : 'Очки')) + '  +' + fmt(points);
      cursor = hint[0];
      const [r, c] = rc(cursor);
      live.textContent = `Строка ${r + 1}, столбец ${c + 1}. Сдвинь ${hint[1] === cursor + 1 ? 'вправо' : 'вниз'}. ${tip}.`;
      sfx('hint');
    }

    // ----- Закрытие: всё останавливается и освобождается -----
    function destroy() {
      if (destroyed) return;
      const restoreFocus = document.activeElement === host && opener?.isConnected;
      destroyed = true;
      endRun();
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      ac.abort();
      if (audio) audio.close();
      audio = null;
      freeSprites();
      cv.width = 0; cv.height = 0;
      views.clear(); parts.length = 0; pool.length = 0; fxList.length = 0; queue.length = 0; timers.length = 0;
      host.remove();
      if (inst === api) inst = null;
      if (restoreFocus) opener.focus({ preventScroll: true });
    }
    function front() {
      if (minimized) toggleMin();
      const focus = shadow.activeElement;
      if (document.body.lastElementChild !== host) document.body.appendChild(host); // поверх других плавающих окон
      applyGeometry(wantU, wx, wy); // вернуть окно в видимую область, если окно браузера менялось
      focusScreen(screen, focus);
      wake();
    }

    const api = {
      destroy, front, host,
      refreshArt() { spritesDirty = true; wake(); },
      get screen() { return screen; }, get game() { return g; }, get busy() { return busy(); }, get run() { return run; },
      get geometry() { return { x: wx, y: wy, u, minimized, by: BY, full: isFull() }; }, get progress() { return P; }, startDaily, toggleAim, useHammer,
      get hint() { return hint; },
      startRun, attempt, show, toggleMin, settings, $, reconcile: () => { reconcile(); lastHud = ''; },
      // Для тестов: совпадает ли картинка с движком (каждой фигуре — свой вид на своей клетке)
      viewsMatch() {
        const bad = [];
        g.cells.forEach((c, i) => {
          if (!c.piece) return;
          const v = views.get(c.piece.id), [r, cc] = rc(i);
          if (!v || v.die || v.kind !== c.piece.kind || v.color !== c.piece.color || (v.up || 0) !== (c.piece.up || 0) || Math.abs(v.x - cc) > 0.01 || Math.abs(v.y - r) > 0.01) bad.push(i);
          if (cellObs[i].ice !== c.ice || cellObs[i].lock !== c.lock || cellObs[i].stone !== c.stone || cellObs[i].gloom !== c.gloom) bad.push('obs' + i);
        });
        const live = [...views.values()].filter((v) => !v.die).length, pieces = g.cells.filter((c) => c.piece).length;
        if (live !== pieces) bad.push('count ' + live + '/' + pieces);
        if (disp.score !== g.score || disp.moves !== g.moves) bad.push('hud ' + disp.score + '/' + g.score + ' ' + disp.moves + '/' + g.moves);
        return bad;
      },
      skip(ms) { vis += ms; }, // для тестов: перемотка и стоп-кадр визуального времени
      speed(f) { testSpeed = f; },
      level(n) { if (run) newLevel(n); else startRun(n); },
      onFrame: null,
    };
    buildSprites();
    show('start');
    syncAudio();
    wake();
    return api;
  }

  function open() { if (inst) { inst.front(); return inst; } inst = createInstance(); return inst; }
  function close() { if (inst) inst.destroy(); }
  function poly(g, pts, R) { g.beginPath(); pts.forEach(([px, py], i) => (i ? g.lineTo(px * R, py * R) : g.moveTo(px * R, py * R))); g.closePath(); }
  function shade(p, s) { const t = (clamp(s, -1, 1) + 1) / 2; return t < 0.5 ? mix(p.dark, p.base, t * 2) : mix(p.base, p.light, (t - 0.5) * 2); }
  function star4(g, cx, cy, r, a) {
    g.save(); g.translate(cx, cy); g.globalAlpha *= a; g.fillStyle = '#fff'; g.beginPath();
    for (let q = 0; q < 8; q++) { const rr = q % 2 ? r * 0.18 : r, an = q * Math.PI / 4; g.lineTo(Math.cos(an) * rr, Math.sin(an) * rr); }
    g.closePath(); g.fill(); g.restore();
  }
  // Огранка в два яруса (павильон → корона → площадка), преломление внутри площадки,
  // рефлекс снизу справа, блики на гранях, обращённых к свету, и светящееся ядро.
  function paintCut(g, shape, R) {
    g.drawImage(cuts, shape * 192, 0, 192, 192, -R, -R, R * 2, R * 2);
  }
  function drawGem(g, shape, p, R) {
    if (cuts.naturalWidth && shape >= 0 && shape < 6) {
      g.save(); g.shadowColor = p.glow; g.shadowBlur = R * .4;
      paintCut(g, shape, R); g.restore();
      return;
    }
    const pts = SHAPES[shape], n = pts.length, tk = TABLE_K[shape], mk2 = (tk + 1) / 2;
    const tab = pts.map(([px, py]) => [px * tk, py * tk - 0.05]);
    const mid = pts.map(([px, py]) => [px * mk2, py * mk2 - 0.025]);
    const L = [-0.55, -0.83];
    const lit = (a, b) => { const M = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], l = Math.hypot(M[0], M[1]) || 1; return (M[0] / l) * L[0] + (M[1] / l) * L[1]; };
    const tri = (a, b, c, col) => { g.beginPath(); g.moveTo(a[0] * R, a[1] * R); g.lineTo(b[0] * R, b[1] * R); g.lineTo(c[0] * R, c[1] * R); g.closePath(); g.fillStyle = col; g.strokeStyle = col; g.lineWidth = 0.7; g.fill(); g.stroke(); };
    // силуэт и цветное свечение
    g.save(); g.shadowColor = p.glow; g.shadowBlur = R * 0.55; poly(g, pts, R); g.fillStyle = p.dark; g.fill(); g.restore();
    for (let i = 0; i < n; i++) {
      const j = (i + 1) % n, P = pts[i], P2 = pts[j], M1 = mid[i], M2 = mid[j], Q = tab[i], Q2 = tab[j];
      const s = lit(P, P2), E = [(P[0] + P2[0]) / 2, (P[1] + P2[1]) / 2], EM = [(M1[0] + M2[0]) / 2, (M1[1] + M2[1]) / 2];
      // нижний ярус — темнее, с рефлексом на теневой стороне
      const refl = s < -0.35 ? 0.22 : 0;
      tri(P, E, M1, shade(p, s * 0.9 - 0.15 + refl)); tri(E, P2, M2, shade(p, s * 0.9 - 0.32 + refl)); tri(M1, E, M2, shade(p, s * 0.7 - 0.05 + refl));
      // верхний ярус — ярче, «звёздные» грани
      tri(M1, EM, Q, shade(p, s + 0.28)); tri(EM, M2, Q2, shade(p, s + 0.02)); tri(Q, EM, Q2, shade(p, s * 0.5 + 0.2));
      if (s > 0.55) { g.globalAlpha = (s - 0.55) * 1.4; tri(M1, EM, Q, '#ffffff'); g.globalAlpha = 1; } // блик на гранях к свету
    }
    // площадка: свет из глубины и преломлённая «звезда» павильона
    const gr = g.createRadialGradient(-R * 0.12, -R * 0.2, R * 0.05, 0, 0, R * tk * 1.1);
    gr.addColorStop(0, p.light); gr.addColorStop(0.55, p.base); gr.addColorStop(1, mix(p.base, p.dark, 0.3));
    poly(g, tab, R); g.fillStyle = gr; g.fill();
    g.save(); poly(g, tab, R); g.clip();
    const cx0 = 0.04, cy0 = 0.06;
    for (let i = 0; i < n; i++) {
      const A = tab[i], B = tab[(i + 1) % n];
      g.beginPath(); g.moveTo(cx0 * R, cy0 * R); g.lineTo(A[0] * R, A[1] * R); g.lineTo(B[0] * R, B[1] * R); g.closePath();
      g.fillStyle = i % 2 ? `rgba(255,255,255,${0.1 + 0.08 * Math.max(0, -lit(A, B))})` : 'rgba(0,0,30,.14)'; g.fill();
    }
    const core = g.createRadialGradient(cx0 * R, cy0 * R, 0, cx0 * R, cy0 * R, R * tk * 0.7);
    core.addColorStop(0, 'rgba(255,255,255,.45)'); core.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = core; g.fillRect(-R, -R, 2 * R, 2 * R);
    g.restore();
    poly(g, tab, R); g.strokeStyle = 'rgba(255,255,255,.45)'; g.lineWidth = R * 0.028; g.stroke();
    poly(g, mid, R); g.strokeStyle = 'rgba(255,255,255,.12)'; g.lineWidth = R * 0.018; g.stroke();
    // контур: тёмный край и тонкая светлая кромка сверху
    poly(g, pts, R); g.strokeStyle = p.dark; g.lineWidth = R * 0.07; g.lineJoin = 'round'; g.stroke();
    g.save(); poly(g, pts, R); g.clip();
    g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = R * 0.05; g.translate(R * 0.02, R * 0.03); poly(g, pts, R); g.stroke();
    g.restore();
    g.save(); poly(g, pts, R); g.clip();
    const hg = g.createRadialGradient(-R * 0.38, -R * 0.52, 0, -R * 0.38, -R * 0.52, R * 0.5);
    hg.addColorStop(0, 'rgba(255,255,255,.7)'); hg.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = hg; g.fillRect(-R, -R, R * 2, R * 2);
    const rg = g.createRadialGradient(R * 0.45, R * 0.55, 0, R * 0.45, R * 0.55, R * 0.55); // тёплый рефлекс снизу
    rg.addColorStop(0, 'rgba(255,255,255,.18)'); rg.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = rg; g.fillRect(-R, -R, R * 2, R * 2);
    g.restore();
    star4(g, -R * 0.32, -R * 0.44, R * 0.28, 0.95);
    star4(g, R * 0.28, R * 0.18, R * 0.12, 0.55);
  }

  cuts.onload = () => inst?.refreshArt();
  marble.onload = () => inst?.refreshArt();
  bonusAtlas.onload = story.onload = () => inst?.refreshArt();
  bonusAtlas.src = bonusUrl; story.src = storyUrl; cuts.src = cutsUrl; marble.src = marbleUrl;
  const bestNow = () => { const best = store.get('best', 0); return Number.isFinite(best) && best > 0 ? best : 0; };
  return { open, close, test: { engine: ENG, open, close, get inst() { return inst; }, get frames() { return frames; } } };
})();

// Сочетание клавиш ловит src/crystalsHotkey.ts (код игры подгружается при первом нажатии); здесь — только вход и выход.
export const open = game.open;
export const close = game.close;
export const test = game.test;
