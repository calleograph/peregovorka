// Мост для страницы сервера организации (недоверенное содержимое). Главный процесс проверяет отправителя и каждое поле.
import { contextBridge, ipcRenderer } from "electron";

const version = (process.argv.find((a) => a.startsWith("--pg-desktop-version=")) || "").split("=")[1] || "";
type Cmd = { type: string; route?: string; callId?: string };
let handler: ((c: Cmd) => void) | null = null;
ipcRenderer.on("desktop:command", (_e, c: Cmd) => {
  if (handler && c && typeof c.type === "string") handler({
    type: c.type, route: typeof c.route === "string" ? c.route : undefined,
    callId: typeof c.callId === "string" ? c.callId : undefined,
  });
});

contextBridge.exposeInMainWorld("peregovorkaDesktop", Object.freeze({
  api: 1,
  version,
  platform: process.platform,
  notify(n: { tag: string; title: string; body?: string; route?: string; kind?: string }): void {
    ipcRenderer.send("org:notify", { tag: String(n?.tag ?? ""), title: String(n?.title ?? ""), body: String(n?.body ?? ""), route: n?.route, kind: String(n?.kind ?? "info") });
  },
  presentCall(c: { id: string; caller: string; room: string; expiresAt: number }): void {
    ipcRenderer.send("org:call-present", { id: c?.id, caller: c?.caller, room: c?.room, expiresAt: c?.expiresAt });
  },
  dismissCall(id: string): void { ipcRenderer.send("org:call-dismiss", id); },
  setState(s: { unread?: number; inCall?: boolean; sharing?: boolean; mic?: boolean; theme?: string; ws?: string }): void {
    ipcRenderer.send("org:state", { unread: s?.unread, inCall: s?.inCall, sharing: s?.sharing, mic: s?.mic, theme: s?.theme, ws: s?.ws });
  },
  /** Выбор устройств и обработка звука, заданные в настройках приложения (по названию устройства). Страница применяет их как значения по умолчанию; null — нет данных. */
  media: Object.freeze({ get(): Promise<unknown> { return ipcRenderer.invoke("org:media:get"); } }),
  /** Открыть системные настройки звука Windows: mic-classic (окно «Звук», вкладка «Запись»), sound, privacy-mic. Другие значения отклоняются. */
  openSoundSettings(kind: string): Promise<unknown> { return ipcRenderer.invoke("org:sound:open", { kind: String(kind ?? "") }); },
  /** Управление показываемым экраном другим участником: ask — спросить человека (ответ: granted | denied | busy | unavailable | timeout), can — можно ли,
   *  input — событие мыши или клавиатуры (принимается, только пока разрешено этой странице), stop — отменить запрос или забрать управление. */
  remoteControl: Object.freeze({
    ask(name: string): Promise<unknown> { return ipcRenderer.invoke("org:rc:ask", { name: String(name ?? "").slice(0, 160) }); },
    input(e: unknown): void {
      const m = e && typeof e === "object" ? (e as Record<string, unknown>) : {};
      ipcRenderer.send("org:rc:input", { t: m.t, x: m.x, y: m.y, b: m.b, d: m.d, dx: m.dx, dy: m.dy, c: m.c, s: typeof m.s === "string" ? m.s.slice(0, 200) : undefined });
    },
    /** Можно ли управлять показом этой страницы (система поддерживает ввод, показывают весь экран): true | false. */
    can(): Promise<unknown> { return ipcRenderer.invoke("org:rc:can"); },
    stop(): void { ipcRenderer.send("org:rc:stop"); },
  }),
  onCommand(cb: (c: Cmd) => void): void {
    handler = typeof cb === "function" ? cb : null;
    ipcRenderer.send("org:ready");
  },
}));
