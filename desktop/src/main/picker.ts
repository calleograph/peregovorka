// Показ экрана: страница вызывает getDisplayMedia → окно выбора (экраны и окна с миниатюрами, звук компьютера) в доверенной оболочке. Без выбора — отказ.
// Индикатор: пока идёт показ экрана или встреча при свёрнутом окне — маленькое окно поверх всех «Идёт показ экрана · Остановить» (в захват не попадает).
import { BrowserWindow, desktopCapturer, dialog, screen, type DisplayMediaRequestHandlerHandlerRequest, type Streams, shell, systemPreferences } from "electron";
import { waylandSession } from "../common/linux";
import { matchDisplay, type ShownScreen } from "../common/remoteInput";
import type { Ctx } from "./ctx";
import type { Org } from "./orgs";
import { shellPrefs, themeBg } from "./window";

/** Названия экранов от Chromium — по-английски («Entire screen», «Screen 1»): показываем свои. */
function screenName(i: number, all: Electron.DesktopCapturerSource[]): string {
  const screens = all.filter((s) => s.id.startsWith("screen:"));
  return screens.length === 1 ? "Весь экран" : `Экран ${screens.indexOf(all[i]) + 1}`;
}

type Pending = { org: Org; req: DisplayMediaRequestHandlerHandlerRequest; cb: (s: Streams | null) => void; sources: Electron.DesktopCapturerSource[] };

export class ScreenPicker {
  win: BrowserWindow | null = null;
  private pending: Pending | null = null;
  /** Какой экран организация показывает сейчас целиком; показ окна — записи нет (управлять окном нельзя: координаты не сопоставить). */
  private screens = new Map<string, ShownScreen>();
  constructor(private ctx: Ctx, private parent: () => BrowserWindow) {}

  /** macOS без разрешения «Запись экрана»: один запрос захвата добавляет приложение в список системы и показывает её запрос; затем — что включить.
   *  Разрешение macOS применяет только после перезапуска приложения. */
  private async askScreenAccess(): Promise<void> {
    await desktopCapturer.getSources({ types: ["screen"], thumbnailSize: { width: 1, height: 1 } }).catch(() => []);
    this.ctx.log.warn("share.screen_access", { status: systemPreferences.getMediaAccessStatus("screen") });
    const r = await dialog.showMessageBox(this.parent(), { type: "warning", title: "Peregovorka", message: "Нужно разрешение на запись экрана",
      detail: "Откройте «Системные настройки → Конфиденциальность и безопасность → Запись экрана и системного звука», включите Peregovorka и перезапустите приложение. Встреча продолжается.",
      buttons: ["Открыть настройки", "Закрыть"], defaultId: 0, cancelId: 1 }).catch(() => ({ response: 1 }));
    const u = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture";         // фиксированный адрес системных настроек
    if (r.response === 0) void shell.openExternal(u);
  }

  async open(org: Org, req: DisplayMediaRequestHandlerHandlerRequest, cb: (s: Streams | null) => void): Promise<void> {
    if (this.pending) { cb(null); return; }                       // один выбор за раз
    if (process.platform === "darwin" && systemPreferences.getMediaAccessStatus("screen") !== "granted") { await this.askScreenAccess(); cb(null); return; }
    let sources: Electron.DesktopCapturerSource[];
    try {
      sources = await desktopCapturer.getSources({ types: ["screen", "window"], thumbnailSize: { width: 320, height: 180 }, fetchWindowIcons: true });
    } catch (e) {
      this.ctx.log.error("share.sources_failed", { error: String(e).slice(0, 160), portal: waylandSession(process.env, process.platform) });
      cb(null);
      // Wayland: экран отдаёт только системный портал. Отказ человека в окне портала — не ошибка (пустой список), а сбой портала объясняем:
      // иначе показ просто «не начинается» без причины (найдено испытанием в sway без портала с захватом)
      if (waylandSession(process.env, process.platform)) {
        const w = this.parent();
        void dialog.showMessageBox(w, { type: "warning", title: "Peregovorka", message: "Показ экрана недоступен",
          detail: "Системный портал показа экрана (xdg-desktop-portal) не смог начать захват. Проверьте, что установлены xdg-desktop-portal и портал вашего рабочего стола " +
            "(xdg-desktop-portal-gnome, -kde или -wlr) и запущен PipeWire. Встреча продолжается." }).catch(() => undefined);
      }
      return;
    }
    sources = sources.filter((s) => !/^Peregovorka — (индикатор|входящий вызов)/.test(s.name));
    // Wayland: экран или окно человек уже выбрал в системном окне (XDG Desktop Portal, захват через PipeWire) — getSources вернул только выбранное.
    // Второе окно выбора не показываем; пусто — отказался в системном окне.
    if (waylandSession(process.env, process.platform) && sources.length <= 1) {
      const src = sources[0];
      cb(src ? { video: src } : null);
      this.ctx.log.info(src ? "share.started" : "share.cancelled", { org: org.rec.id, kind: src ? src.id.split(":")[0] : null, portal: true });
      return;
    }
    this.pending = { org, req, cb, sources };
    const w = new BrowserWindow({ parent: this.parent(), modal: true, width: 820, height: 600, minWidth: 640, minHeight: 460, show: false, title: "Показ экрана",
      backgroundColor: themeBg(), autoHideMenuBar: true, minimizable: false, maximizable: false, webPreferences: shellPrefs(this.ctx.flags.devTools) });
    w.setMenu(null);
    this.win = w;
    w.on("closed", () => { this.win = null; this.finish(null, false); });
    w.once("ready-to-show", () => w.show());
    await w.loadURL("app://shell/picker.html");
  }

  screenOf(org: Org): ShownScreen | null { return this.screens.get(org.rec.id) ?? null; }

  /** Данные для окна выбора (только идентификатор, название, вид и миниатюры). */
  data() {
    const p = this.pending;
    if (!p) return null;
    return { org: p.org.rec.name, audio: p.req.audioRequested && process.platform === "win32",
      sources: p.sources.map((s, i, all) => ({ id: s.id, name: s.id.startsWith("screen:") ? screenName(i, all) : s.name, kind: s.id.startsWith("screen:") ? "screen" : "window", thumb: s.thumbnail.isEmpty() ? null : s.thumbnail.toDataURL(),
        icon: s.appIcon && !s.appIcon.isEmpty() ? s.appIcon.toDataURL() : null, display: s.display_id || null })) };
  }

  finish(id: string | null, audio: boolean): void {
    const p = this.pending;
    this.pending = null;
    if (!p) return;
    const src = id ? p.sources.find((s) => s.id === id) : undefined;
    if (!src) { p.cb(null); this.ctx.log.info("share.cancelled", { org: p.org.rec.id }); }
    else {
      const s: Streams = { video: src };
      if (audio && p.req.audioRequested && process.platform === "win32" && src.id.startsWith("screen:")) s.audio = "loopback";
      p.cb(s);
      if (src.id.startsWith("screen:")) {
        const t = src.thumbnail.getSize();
        const shown = { displayId: src.display_id, index: p.sources.filter((x) => x.id.startsWith("screen:")).indexOf(src), aspect: t.width && t.height ? t.width / t.height : null };
        this.screens.set(p.org.rec.id, shown);
        const all = screen.getAllDisplays(), m = matchDisplay(shown, all);
        this.ctx.log.info("share.screen", { by: m?.by ?? "none", screens: all.length, index: shown.index, id: shown.displayId.slice(0, 24), ids: all.map((d) => String(d.id).slice(0, 24)).join(",") });
      } else this.screens.delete(p.org.rec.id);
      this.ctx.log.info("share.started", { org: p.org.rec.id, kind: src.id.split(":")[0], audio: !!s.audio });
    }
    if (this.win && !this.win.isDestroyed()) this.win.close();
  }
}

/** Показываемый организацией экран целиком; null — показывают окно или экран не найден. */
export function sharedScreen(picker: ScreenPicker, org: Org): Electron.Display | null {
  const s = picker.screenOf(org);
  return s ? matchDisplay(s, screen.getAllDisplays())?.display ?? null : null;
}

/** rc — имя того, кто сейчас управляет показываемым экраном. */
export type IndicatorInfo = { org: string; sharing: boolean; inCall: boolean; mic: boolean; rc: string | null };

export class Indicator {
  win: BrowserWindow | null = null;
  info: IndicatorInfo | null = null;
  constructor(private ctx: Ctx) {}

  update(next: IndicatorInfo | null): void {
    this.info = next;
    if (!next) { if (this.win && !this.win.isDestroyed()) this.win.close(); this.win = null; return; }
    const wa = screen.getPrimaryDisplay().workArea;
    const width = next.rc ? 600 : 420, height = 52;              // «Управляет: имя · Забрать управление» не помещается в обычную ширину
    if (this.win && !this.win.isDestroyed()) {
      const b = this.win.getBounds();
      if (b.width !== width) this.win.setBounds({ x: Math.round(b.x + (b.width - width) / 2), y: b.y, width, height });
      this.win.webContents.send("shell:indicator", next);
      return;
    }
    const w = new BrowserWindow({ width, height, x: Math.round(wa.x + (wa.width - width) / 2), y: wa.y + 12, frame: false, resizable: false, movable: true, minimizable: false,
      maximizable: false, alwaysOnTop: true, skipTaskbar: true, focusable: true, show: false, title: "Peregovorka — индикатор", backgroundColor: themeBg(true),
      webPreferences: shellPrefs(this.ctx.flags.devTools) });
    w.setAlwaysOnTop(true, "screen-saver");
    w.setContentProtection(true);                 // индикатор не попадает в показ экрана
    this.win = w;
    w.on("closed", () => { if (this.win === w) this.win = null; });
    w.once("ready-to-show", () => w.showInactive());
    void w.loadURL("app://shell/indicator.html");
  }
}
