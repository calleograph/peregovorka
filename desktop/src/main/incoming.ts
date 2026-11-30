import { BrowserWindow, screen, shell } from "electron";
import { Dedupe } from "../common/dedupe";
import { waylandSession } from "../common/linux";
import type { Ctx } from "./ctx";
import type { Org } from "./orgs";
import { shellPrefs, themeBg } from "./window";

type Call = { id: string; caller: string; room: string; expiresAt: number };
const TITLE = "Peregovorka — входящий вызов";
const VALID_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export class IncomingCalls {
  win: BrowserWindow | null = null;
  private pending = new Map<string, { org: Org; call: Call }>();
  private current: { key: string; org: Org; call: Call; timer: NodeJS.Timeout } | null = null;
  private seen = new Dedupe();

  constructor(private ctx: Ctx, private action: (org: Org, id: string, accept: boolean) => void) {}

  present(org: Org, value: unknown): void {
    if (!value || typeof value !== "object") return;
    const { id, caller, room, expiresAt } = value as Partial<Call>;
    const now = Date.now();
    if (typeof id !== "string" || !VALID_ID.test(id) || typeof caller !== "string" || typeof room !== "string" ||
        typeof expiresAt !== "number" || !Number.isFinite(expiresAt) || expiresAt <= now || expiresAt > now + 120_000) return;
    const key = `${org.rec.id}:${id}`;
    if (this.pending.size >= 5 || !this.seen.fresh(key, now)) return;
    this.pending.set(key, { org, call: { id, caller: caller.slice(0, 160), room: room.slice(0, 160), expiresAt } });
    this.next();
  }

  dismiss(org: Org, id: unknown): void {
    if (typeof id !== "string" || !VALID_ID.test(id)) return;
    const key = `${org.rec.id}:${id}`;
    this.pending.delete(key);
    if (this.current?.key === key) this.win?.destroy();
  }

  data(): { id: string; caller: string; room: string; organization: string } | null {
    if (!this.current) return null;
    const { org, call } = this.current;
    if (this.ctx.eff().notifications.hideContent) return { id: call.id, caller: "", room: "", organization: "" };
    return { id: call.id, caller: call.caller, room: call.room, organization: org.rec.name };
  }

  choose(id: unknown, accept: unknown): void {
    const current = this.current;
    if (!current || id !== current.call.id || typeof accept !== "boolean") return;
    const { org, call } = current;
    this.win?.destroy();
    if (call.expiresAt > Date.now()) this.action(org, call.id, accept);
  }

  private next(): void {
    if (this.current || this.ctx.quitting) return;
    const now = Date.now();
    const prefs = this.ctx.eff().notifications;
    for (const [key, { org, call }] of this.pending) {
      this.pending.delete(key);
      if (call.expiresAt <= now || org.status !== "online" || !prefs.enabled || prefs.dndUntil === -1 || prefs.dndUntil > now) continue;
      const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
      const width = 360, height = 180;
      const win = new BrowserWindow({
        width, height, x: area.x + area.width - width - 16, y: area.y + 16, frame: false, resizable: false,
        maximizable: false, minimizable: false, alwaysOnTop: true, skipTaskbar: true, show: false,
        title: TITLE, backgroundColor: themeBg(), webPreferences: shellPrefs(this.ctx.flags.devTools),
      });
      this.win = win;
      this.current = { key, org, call, timer: setTimeout(() => win.destroy(), call.expiresAt - now) };
      win.setContentProtection(true);
      win.on("closed", () => {
        if (this.current) clearTimeout(this.current.timer);
        this.current = null;
        this.win = null;
        this.next();
      });
      win.once("ready-to-show", () => {
        if (waylandSession(process.env, process.platform)) win.show();
        else win.showInactive();
        if (prefs.sound) shell.beep();
      });
      void win.loadURL("app://shell/incoming.html").catch(() => { if (!win.isDestroyed()) win.destroy(); });
      return;
    }
  }
}
