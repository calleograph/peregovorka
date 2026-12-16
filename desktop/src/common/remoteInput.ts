// Управление показываемым экраном: проверка событий от страницы и перевод в команды помощника ввода (Windows — SendInput, Linux X11 — XTest).
// Страница — недоверенное содержимое, поэтому каждое поле проверяется здесь заново; клавиши — только из закрытого списка.

export type RcEvent =
  | { t: "m"; x: number; y: number }
  | { t: "b"; b: 0 | 1 | 2; d: boolean; x: number; y: number }
  | { t: "w"; dx: number; dy: number }
  | { t: "k"; c: string; d: boolean }
  | { t: "t"; s: string };

/** Помощник ввода: Windows (виртуальные клавиши) или X11 (коды клавиш X = evdev + 8). */
export type InputOs = "win" | "x11";

const TEXT = /^[^\u0000-\u001f\u007f]{1,200}$/u;
const unit = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1;
const wheel = (v: unknown): v is number => Number.isInteger(v) && Math.abs(v as number) <= 2400;

export function parseRcEvent(v: unknown): RcEvent | null {
  if (!v || typeof v !== "object") return null;
  const m = v as Record<string, unknown>;
  if (m.t === "m" && unit(m.x) && unit(m.y)) return { t: "m", x: m.x, y: m.y };
  if (m.t === "b" && (m.b === 0 || m.b === 1 || m.b === 2) && typeof m.d === "boolean" && unit(m.x) && unit(m.y)) return { t: "b", b: m.b, d: m.d, x: m.x, y: m.y };
  if (m.t === "w" && wheel(m.dx) && wheel(m.dy)) return { t: "w", dx: m.dx, dy: m.dy };
  if (m.t === "k" && typeof m.c === "string" && typeof m.d === "boolean" && vkOf(m.c)) return { t: "k", c: m.c, d: m.d };
  if (m.t === "t" && typeof m.s === "string" && TEXT.test(m.s)) return { t: "t", s: m.s };
  return null;
}

/** KeyboardEvent.code → [виртуальная клавиша Windows, расширенная]. Раскладку применяет компьютер показывающего. */
const NAMED: Record<string, [number, boolean?]> = {
  Backspace: [0x08], Tab: [0x09], Enter: [0x0d], ShiftLeft: [0xa0], ShiftRight: [0xa1], ControlLeft: [0xa2], ControlRight: [0xa3, true], AltLeft: [0xa4], AltRight: [0xa5, true],
  Pause: [0x13], CapsLock: [0x14], Escape: [0x1b], Space: [0x20], PageUp: [0x21, true], PageDown: [0x22, true], End: [0x23, true], Home: [0x24, true],
  ArrowLeft: [0x25, true], ArrowUp: [0x26, true], ArrowRight: [0x27, true], ArrowDown: [0x28, true], PrintScreen: [0x2c, true], Insert: [0x2d, true], Delete: [0x2e, true],
  MetaLeft: [0x5b, true], MetaRight: [0x5c, true], ContextMenu: [0x5d, true], NumpadMultiply: [0x6a], NumpadAdd: [0x6b], NumpadSubtract: [0x6d], NumpadDecimal: [0x6e],
  NumpadDivide: [0x6f, true], NumpadEnter: [0x0d, true], NumLock: [0x90, true], ScrollLock: [0x91], Semicolon: [0xba], Equal: [0xbb], Comma: [0xbc], Minus: [0xbd], Period: [0xbe],
  Slash: [0xbf], Backquote: [0xc0], BracketLeft: [0xdb], Backslash: [0xdc], BracketRight: [0xdd], Quote: [0xde], IntlBackslash: [0xe2],
};

export function vkOf(code: string): [number, boolean] | null {
  let m: RegExpMatchArray | null;
  if ((m = /^Key([A-Z])$/.exec(code))) return [m[1].charCodeAt(0), false];
  if ((m = /^Digit([0-9])$/.exec(code))) return [0x30 + Number(m[1]), false];
  if ((m = /^Numpad([0-9])$/.exec(code))) return [0x60 + Number(m[1]), false];
  if ((m = /^F([1-9]|1[0-9]|2[0-4])$/.exec(code))) return [0x6f + Number(m[1]), false];
  const n = Object.prototype.hasOwnProperty.call(NAMED, code) ? NAMED[code] : undefined;
  return n ? [n[0], !!n[1]] : null;
}

/** Коды evdev (linux/input-event-codes.h) по KeyboardEvent.code; в X11 код клавиши = evdev + 8. */
const EVDEV: Record<string, number> = {
  Escape: 1, Minus: 12, Equal: 13, Backspace: 14, Tab: 15, BracketLeft: 26, BracketRight: 27, Enter: 28, ControlLeft: 29, Semicolon: 39, Quote: 40, Backquote: 41,
  ShiftLeft: 42, Backslash: 43, Comma: 51, Period: 52, Slash: 53, ShiftRight: 54, NumpadMultiply: 55, AltLeft: 56, Space: 57, CapsLock: 58, NumLock: 69, ScrollLock: 70,
  Numpad7: 71, Numpad8: 72, Numpad9: 73, NumpadSubtract: 74, Numpad4: 75, Numpad5: 76, Numpad6: 77, NumpadAdd: 78, Numpad1: 79, Numpad2: 80, Numpad3: 81, Numpad0: 82,
  NumpadDecimal: 83, IntlBackslash: 86, F11: 87, F12: 88, NumpadEnter: 96, ControlRight: 97, NumpadDivide: 98, PrintScreen: 99, AltRight: 100, Home: 102, ArrowUp: 103,
  PageUp: 104, ArrowLeft: 105, ArrowRight: 106, End: 107, ArrowDown: 108, PageDown: 109, Insert: 110, Delete: 111, Pause: 119, MetaLeft: 125, MetaRight: 126, ContextMenu: 127,
};
const LETTERS = "QWERTYUIOP ASDFGHJKL ZXCVBNM";        // ряды клавиатуры: Q=16…P=25, A=30…L=38, Z=44…M=50
function evdevOf(code: string): number | null {
  let m: RegExpMatchArray | null;
  if ((m = /^Key([A-Z])$/.exec(code))) { const i = LETTERS.indexOf(m[1]); return i < 10 ? 16 + i : i < 20 ? 30 + i - 11 : 44 + i - 21; }
  if ((m = /^Digit([0-9])$/.exec(code))) return m[1] === "0" ? 11 : 1 + Number(m[1]);
  if ((m = /^F([1-9]|1[0-9]|2[0-4])$/.exec(code))) { const n = Number(m[1]); return n <= 10 ? 58 + n : n <= 12 ? 76 + n : 170 + n; }
  return Object.prototype.hasOwnProperty.call(EVDEV, code) ? EVDEV[code] : null;
}

/** Клавиша в команде помощника: `K код расширенная`. Для X11 расширенной не бывает. */
function keyPart(code: string, os: InputOs): string {
  if (os === "x11") return `K ${evdevOf(code)! + 8} 0`;
  const [vk, ext] = vkOf(code)!;
  return `K ${vk} ${ext ? 1 : 0}`;
}

/**
 * Команда помощнику ввода: `M x y` (курсор в пикселях экрана), `B кнопка 1|0`, `W dy dx`, `K код расширенная 1|0`, `T текст-в-base64`.
 * `toPx` переводит доли кадра показываемого экрана в пиксели рабочего стола.
 */
export function helperLines(e: RcEvent, toPx: (x: number, y: number) => { x: number; y: number }, os: InputOs = "win"): string[] {
  const at = (x: number, y: number) => { const p = toPx(x, y); return `M ${Math.round(p.x)} ${Math.round(p.y)}`; };
  switch (e.t) {
    case "m": return [at(e.x, e.y)];
    case "b": return [at(e.x, e.y), `B ${e.b} ${e.d ? 1 : 0}`];
    case "w": return [`W ${e.dy} ${e.dx}`];
    case "k": return [`${keyPart(e.c, os)} ${e.d ? 1 : 0}`];
    case "t": return [`T ${Buffer.from(e.s, "utf8").toString("base64")}`];
  }
}

/** Что отпустить при завершении: нажатые кнопки и клавиши (иначе у показывающего «залипнет» Ctrl или левая кнопка). */
export class Held {
  private set = new Set<string>();
  constructor(private os: InputOs = "win") {}
  track(e: RcEvent): void {
    if (e.t === "b") { if (e.d) this.set.add(`B ${e.b}`); else this.set.delete(`B ${e.b}`); }
    if (e.t === "k") { const k = keyPart(e.c, this.os); if (e.d) this.set.add(k); else this.set.delete(k); }
  }
  release(): string[] { const out = [...this.set].map((k) => `${k} 0`); this.set.clear(); return out; }
}

/** Ограничение частоты событий от страницы (окно 1 с). */
export class RateLimit {
  private start = 0;
  private n = 0;
  constructor(private max: number) {}
  ok(now: number): boolean {
    if (now - this.start >= 1000) { this.start = now; this.n = 0; }
    return ++this.n <= this.max;
  }
}

/** Выбранный для показа экран: идентификатор от Chromium, место среди экранов в списке выбора, соотношение сторон миниатюры. */
export type ShownScreen = { displayId: string; index: number; aspect: number | null };
type Disp = { id: number; size: { width: number; height: number } };

/** Какой монитор показывают. display_id в Windows бывает пустым или не совпадает с id Screen API (несколько мониторов, разные видеокарты),
 *  поэтому дальше — единственный монитор с теми же пропорциями, затем — место в списке: Chromium и Screen API перечисляют мониторы
 *  в одном системном порядке. Отказывать нельзя: человек показал один экран, им и должно быть можно управлять. */
export function matchDisplay<D extends Disp>(s: ShownScreen, all: D[]): { display: D; by: "single" | "id" | "aspect" | "order" } | null {
  if (all.length === 1) return { display: all[0], by: "single" };
  const byId = s.displayId ? all.find((d) => String(d.id) === s.displayId) : undefined;
  if (byId) return { display: byId, by: "id" };
  if (s.aspect) {
    const same = all.filter((d) => Math.abs(d.size.width / d.size.height - s.aspect!) < 0.03);
    if (same.length === 1) return { display: same[0], by: "aspect" };
  }
  // shortcut: одинаковые мониторы без совпадения id различаются только порядком; ошибётся — показывающий забирает управление (Alt+Shift+K)
  return all[s.index] ? { display: all[s.index], by: "order" } : null;
}
