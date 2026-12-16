// Управление показываемым экраном другим участником встречи. Страница организации передаёт запрос (имя просящего) — человек отвечает в окне
// оболочки справа внизу (в показ экрана окно не попадает и фокус не забирает: случайный Enter не разрешит). После «Разрешить» события от страницы
// вводит помощник без собственных двоичных модулей — в Windows SendInput через PowerShell, в Linux (сеанс X11) XTest через python3 — только на
// показываемом экране и только пока: идёт показ всего экрана, страница не перезагружалась, человек не забрал управление (индикатор, Alt+Shift+K, кнопка на странице).
// В сеансе Wayland ввод от имени другой программы система не пропускает — управление там недоступно (кнопки у просящих нет).
import { BrowserWindow, globalShortcut, screen, shell, systemPreferences, type WebContents } from "electron";
import { spawn, type ChildProcess } from "node:child_process";
import { Held, RateLimit, helperLines, parseRcEvent, type InputOs } from "../common/remoteInput";
import { helperCommand, inputOs } from "./inputHelper";
import type { Ctx } from "./ctx";
import type { Org } from "./orgs";
import { shellPrefs, themeBg } from "./window";

export type RcAnswer = "granted" | "denied" | "busy" | "unavailable" | "timeout";
export const RC_HOTKEY = "Alt+Shift+K";
const ASK_MS = 60_000;
const TITLE = "Peregovorka — запрос управления";

/** Пишет строки команд помощнику ввода; в проверках (--e2e) — в журнал. */
export interface InputSink { write(lines: string[]): void; close(): void }

function helperSink(ctx: Ctx, os: InputOs, failed: () => void): InputSink {
  const { exe, args } = helperCommand(os);
  const p: ChildProcess = spawn(exe, args, { windowsHide: true, stdio: ["pipe", "ignore", "pipe"] });
  let err = "";
  let closing = false;
  p.stderr?.on("data", (d: Buffer) => { err = (err + d.toString()).slice(-400); });
  p.on("error", (e) => { ctx.log.error("rc.helper_failed", { error: String(e).slice(0, 200) }); failed(); });
  p.on("exit", (code) => { if (!closing) { ctx.log.error("rc.helper_exit", { code, error: err.replace(/\s+/g, " ").slice(0, 300) }); failed(); } });
  p.stdin?.on("error", () => undefined);
  return {
    write: (lines) => { if (lines.length && p.stdin?.writable) p.stdin.write(lines.join("\n") + "\n"); },
    close: () => { closing = true; p.stdin?.end(); setTimeout(() => { if (p.exitCode === null) p.kill(); }, 2000); },
  };
}

type Session = { org: Org; wc: WebContents; name: string; display: Electron.Display };

export class RemoteControl {
  win: BrowserWindow | null = null;
  private asking: (Session & { resolve: (a: RcAnswer) => void; timer: NodeJS.Timeout; until: number }) | null = null;
  active: (Session & { os: InputOs; sink: InputSink; held: Held; rate: RateLimit }) | null = null;

  constructor(private ctx: Ctx, private sharedDisplay: (org: Org) => Electron.Display | null, private changed: () => void) {}

  // проверки (--e2e) пишут команды в журнал в виде Windows, чтобы ожидания не зависели от системы; с --e2e-real-input — настоящий помощник этой системы
  private os(): InputOs | null { return this.ctx.flags.e2e && !this.ctx.flags.e2eRealInput ? "win" : inputOs(process.platform, process.env); }

  /** Можно ли сейчас управлять показом этой страницы: система поддерживает ввод и показывают весь экран (не окно). */
  can(org: Org): boolean {
    const why = !this.os() ? "system" : !this.sharedDisplay(org) ? "not_screen" : null;     // not_screen: показано окно (подробности — share.screen)
    if (why) this.ctx.log.info("rc.cannot", { org: org.rec.id, why });
    return !why;
  }

  ask(org: Org, wc: WebContents, name: string): Promise<RcAnswer> {
    if (!this.os() || !org.pages.get(wc.id)?.sharing) return Promise.resolve("unavailable");
    const display = this.sharedDisplay(org);
    if (!display) return Promise.resolve("unavailable");                 // показывают окно, а не весь экран
    if (this.asking || this.active) return Promise.resolve("busy");
    const who = name.replace(/\s+/g, " ").trim().slice(0, 120) || "Участник встречи";
    return new Promise((resolve) => {
      this.asking = { org, wc, name: who, display, resolve, timer: setTimeout(() => this.answer("timeout"), ASK_MS), until: Date.now() + ASK_MS };
      this.ctx.log.info("rc.asked", { org: org.rec.id });
      this.showPrompt();
    });
  }

  data(): { name: string; organization: string; hotkey: string; leftMs: number } | null {
    return this.asking ? { name: this.asking.name, organization: this.asking.org.rec.name, hotkey: RC_HOTKEY, leftMs: this.asking.until - Date.now() } : null;
  }

  /** Ответ человека в окне запроса. */
  choose(allow: unknown): void { if (typeof allow === "boolean") this.answer(allow ? "granted" : "denied"); }

  input(wc: WebContents, raw: unknown): void {
    const a = this.active;
    if (!a || a.wc !== wc || !a.rate.ok(Date.now())) return;
    const e = parseRcEvent(raw);
    if (!e) return;
    a.held.track(e);
    const b = a.display.bounds, sf = a.display.scaleFactor || 1;
    const lines = helperLines(e, (x, y) => {
      const p = { x: b.x + Math.min(b.width - 1, x * b.width), y: b.y + Math.min(b.height - 1, y * b.height) };
      // помощник работает в физических пикселях: Windows переводит сам (разные масштабы мониторов), в X11 масштаб один на весь экран
      return process.platform === "win32" ? screen.dipToScreenPoint(p) : a.os === "x11" ? { x: p.x * sf, y: p.y * sf } : p;
    }, a.os);
    a.sink.write(lines);
  }

  /** Завершить ожидание ответа или управление. `wc` — только если инициатор та же страница. */
  stop(reason: string, wc?: WebContents): void {
    if (this.asking && (!wc || this.asking.wc === wc)) this.answer("denied");
    const a = this.active;
    if (!a || (wc && a.wc !== wc)) return;
    this.active = null;
    a.sink.write(a.held.release());
    a.sink.close();
    globalShortcut.unregister(RC_HOTKEY);
    this.ctx.log.info("rc.stopped", { org: a.org.rec.id, reason });
    if (reason !== "page" && !a.wc.isDestroyed()) a.wc.send("desktop:command", { type: "rc-stopped" });
    this.changed();
  }

  /** Показ закончился, страница перезагрузилась или закрылась. */
  check(): void {
    const a = this.active ?? this.asking;
    if (a && (a.wc.isDestroyed() || !a.org.pages.get(a.wc.id)?.sharing)) this.stop("share_ended");
  }

  private answer(r: RcAnswer): void {
    const q = this.asking;
    if (!q) return;
    this.asking = null;
    clearTimeout(q.timer);
    if (this.win && !this.win.isDestroyed()) this.win.destroy();
    if (r === "granted" && (q.wc.isDestroyed() || !q.org.pages.get(q.wc.id)?.sharing)) r = "timeout";
    this.ctx.log.info("rc.answer", { org: q.org.rec.id, answer: r });
    if (r === "granted") {
      // режим проверки (--e2e, только из исходников): команды не вводятся, а пишутся в журнал — проверка читает их оттуда
      const os = this.os() ?? "win";
      const sink: InputSink = this.ctx.flags.e2e && !this.ctx.flags.e2eRealInput
        ? { write: (l) => { if (l.length) this.ctx.log.info("rc.e2e_input", { lines: l.join("|") }); }, close: () => undefined }
        : helperSink(this.ctx, os, () => { if (this.active?.sink === sink) this.stop("helper_failed"); });
      const { org, wc, name, display } = q;
      this.active = { org, wc, name, display, os, sink, held: new Held(os), rate: new RateLimit(400) };
      globalShortcut.register(RC_HOTKEY, () => this.stop("hotkey"));
      this.changed();
    }
    q.resolve(r);
  }

  private showPrompt(): void {
    const area = screen.getPrimaryDisplay().workArea;
    const width = 380, height = 216;
    const x = area.x + area.width - width - 16, y = area.y + area.height - height - 16;
    const w = new BrowserWindow({ width, height, x, y, frame: false, resizable: false,
      maximizable: false, minimizable: false, alwaysOnTop: true, skipTaskbar: true, show: false, title: TITLE, backgroundColor: themeBg(),
      webPreferences: shellPrefs(this.ctx.flags.devTools) });
    w.setAlwaysOnTop(true, "screen-saver");
    w.setContentProtection(true);                   // просящий окно не видит и нажать «Разрешить» за показывающего не может
    this.win = w;
    w.on("closed", () => { if (this.win === w) { this.win = null; this.answer("denied"); } });
    w.once("ready-to-show", () => { slideIn(w, x, y, area.x + area.width); if (this.ctx.eff().notifications.sound) shell.beep(); });
    void w.loadURL("app://shell/remote.html").catch(() => { if (!w.isDestroyed()) w.destroy(); });
  }
}

/** Окно плавно выезжает из-за правого края рабочей области (≈ 220 мс); при «уменьшить анимацию» в Windows — сразу на месте. */
function slideIn(w: BrowserWindow, x: number, y: number, edge: number): void {
  const rich = process.platform !== "win32" || systemPreferences.getAnimationSettings().shouldRenderRichAnimation;
  if (!rich) { w.showInactive(); return; }
  const from = Math.max(x, edge - 24), t0 = Date.now(), ms = 220;
  w.setPosition(from, y);
  w.showInactive();
  const step = () => {
    if (w.isDestroyed()) return;
    const k = Math.min(1, (Date.now() - t0) / ms), e = 1 - (1 - k) ** 3;
    w.setPosition(Math.round(from + (x - from) * e), y);
    if (k < 1) setTimeout(step, 16);
  };
  step();
}
