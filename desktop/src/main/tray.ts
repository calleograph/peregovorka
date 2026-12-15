// Значок в области уведомлений: левая кнопка — открыть окно, правая — меню (организации, чаты, предстоящие встречи, текущая встреча, настройки, обновления, выход).
// Есть непрочитанные — значок с отметкой и число во всплывающей подсказке.
import { app, Menu, nativeImage, Tray } from "electron";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { Autostart } from "../common/policy";
import { autostartEntry, launchAgentPlist } from "../common/linux";
import type { Org } from "./orgs";

export type TrayActions = {
  open(): void; chats(): void; upcoming(): void; call(org: Org): void; switchTo(org: Org): void; settings(page?: string): void; checkUpdates(): void; quit(): void;
};

export class AppTray {
  tray: Tray;
  private icons: { normal: Electron.NativeImage; unread: Electron.NativeImage };
  private last = "";
  constructor(private a: TrayActions) {
    // 16 px для 100 % масштаба и 32 px для 200 % (Windows сам выбирает по масштабу экрана)
    const img = (one: string | null, two: string) => {
      const big = nativeImage.createFromPath(join(__dirname, "assets", two));
      const out = nativeImage.createEmpty();
      out.addRepresentation({ scaleFactor: 1, buffer: (one ? nativeImage.createFromPath(join(__dirname, "assets", one)) : big.resize({ width: 16, height: 16, quality: "best" })).toPNG() });
      out.addRepresentation({ scaleFactor: 2, buffer: big.toPNG() });
      return out;
    };
    // Linux (StatusNotifierItem): оболочка берёт одну картинку и масштабирует сама — даём 32 px, чтобы значок не расплывался на экранах с масштабом
    const linux = (f: string) => nativeImage.createFromPath(join(__dirname, "assets", f));
    this.icons = process.platform === "linux" ? { normal: linux("tray-hi.png"), unread: linux("tray-unread-hi.png") } : { normal: img("tray.png", "tray-hi.png"), unread: img(null, "tray-unread-hi.png") };
    this.tray = new Tray(this.icons.normal);
    this.tray.setToolTip("Peregovorka");
    this.tray.on("click", () => a.open());
    this.tray.on("double-click", () => a.open());
  }

  update(orgs: Org[], activeId: string | null): void {
    const unread = orgs.reduce((n, o) => n + (o.state.unread || 0), 0);
    const call = orgs.find((o) => o.state.inCall);
    const key = JSON.stringify([unread, call?.rec.id, call?.state.sharing, activeId, orgs.map((o) => [o.rec.id, o.rec.name, o.status])]);
    if (key === this.last) return;
    this.last = key;
    this.tray.setImage(unread ? this.icons.unread : this.icons.normal);
    this.tray.setToolTip(["Peregovorka", unread ? `непрочитанных: ${unread}` : "", call ? (call.state.sharing ? "идёт показ экрана" : "идёт встреча") : ""].filter(Boolean).join(" — "));
    const t: Electron.MenuItemConstructorOptions[] = [
      { label: "Открыть Peregovorka", click: () => this.a.open() },
      { label: unread ? `Чаты (${unread})` : "Чаты", click: () => this.a.chats(), enabled: orgs.length > 0 },
      { label: "Предстоящие встречи", click: () => this.a.upcoming(), enabled: orgs.length > 0 },
    ];
    if (call) t.push({ label: `Текущая встреча — ${call.rec.name}`, click: () => this.a.call(call) });
    if (orgs.length > 1) {
      t.push({ type: "separator" }, { label: "Организации", submenu: orgs.map((o) => ({ label: `${o.rec.name}${o.state.unread ? ` (${o.state.unread})` : ""}${o.status === "offline" ? " — нет связи" : ""}`,
        type: "radio" as const, checked: o.rec.id === activeId, click: () => this.a.switchTo(o) })) });
    }
    t.push({ type: "separator" }, { label: "Настройки", click: () => this.a.settings() }, { label: "Проверить обновления", click: () => this.a.checkUpdates() },
      { type: "separator" }, { label: "Выйти из приложения", click: () => this.a.quit() });
    this.tray.setContextMenu(Menu.buildFromTemplate(t));
  }
}

/** Автозапуск средствами Windows (раздел реестра «Run» текущего пользователя, значение «Peregovorka»); «в трей» — с ключом --hidden. Удаление программы
 *  стирает запись. Корпоративная установка (MSI) с политикой автозапуска сама прописывает запуск для всех пользователей — тогда своя запись не нужна. */
export function applyAutostart(mode: Autostart, machineWide = false): void {
  if (!app.isPackaged) return;                         // запуск из исходников не прописывается в автозапуск
  // проверочный запуск с отдельным профилем (--user-data-dir) не трогает автозапуск настоящей установки на этом компьютере; проверка записи — с PEREGOVORKA_AUTOSTART_TEST=1
  if (process.argv.some((a) => a.startsWith("--user-data-dir=")) && !process.env.PEREGOVORKA_AUTOSTART_TEST) return;
  if (process.platform === "linux") { xdgAutostart(mode); return; }
  if (process.platform === "darwin") { launchAgent(machineWide ? "off" : mode); return; }
  app.setLoginItemSettings({ name: "Peregovorka", openAtLogin: mode !== "off" && !machineWide, path: process.execPath, args: mode === "tray" ? ["--hidden"] : [] });
}

function launchAgent(mode: Autostart): void {
  const label = "org.peregovorka.desktop";
  const file = join(homedir(), "Library", "LaunchAgents", `${label}.plist`);
  const body = launchAgentPlist(mode, process.execPath, label);
  try {
    if (!body) rmSync(file, { force: true });
    else { mkdirSync(join(file, ".."), { recursive: true }); writeFileSync(file, body, { mode: 0o644 }); }
  } catch { /* каталог недоступен на запись — автозапуск не настроится, приложение работает */ }
}

function xdgAutostart(mode: Autostart): void {
  const dir = join(process.env.XDG_CONFIG_HOME || join(homedir(), ".config"), "autostart");
  const file = join(dir, "peregovorka.desktop");
  const body = autostartEntry(mode);
  try {
    if (!body) rmSync(file, { force: true });
    else { mkdirSync(dir, { recursive: true }); writeFileSync(file, body, { mode: 0o644 }); }
  } catch { /* каталог недоступен на запись — автозапуск не настроится, приложение работает */ }
}
