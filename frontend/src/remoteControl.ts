// Управление чужим экраном (как «удалённое управление» в видеоконференциях): участник просит управление показом экрана, показывающий в приложении
// Peregovorka (Windows, Linux, Android) подтверждает его в уведомлении сбоку, после чего мышь и клавиатура просящего вводятся на показываемом экране.
// Кнопка «Запросить управление» появляется, только если показывающий ответил на проверку «cap?» согласием: показ из браузера и показ окна — без кнопки.
// Сообщения идут адресно по каналу данных LiveKit (тема RC_TOPIC, только получателю): отправителя подставляет сервер звонков, подделать его нельзя.
// Страница показывающего — только посредник: разрешение даёт человек в окне приложения, вводит нажатия главный процесс приложения и только для
// того, кому разрешено. В браузере показывающего управление недоступно — просящий сразу получает ответ «недоступно».
import { RoomEvent, type Participant, type Room } from "livekit-client";
import { desktop, onDesktopCommand } from "./desktop";

export const RC_TOPIC = "pg-rc";
/** Сколько просящий ждёт ответа (уведомление у показывающего закрывается само через 60 с). */
export const ASK_WAIT_MS = 75_000;
export const REPROBE_MS = [2_000, 5_000, 12_000];

export type RcInput =
  | { t: "m"; x: number; y: number }                                   // указатель в долях кадра (0…1)
  | { t: "b"; b: 0 | 1 | 2; d: boolean; x: number; y: number }          // кнопка: 0 левая, 1 средняя, 2 правая; d — нажата
  | { t: "w"; dx: number; dy: number }                                 // колесо в единицах Windows (120 — один щелчок; dy > 0 — от себя)
  | { t: "k"; c: string; d: boolean }                                  // клавиша по KeyboardEvent.code
  | { t: "t"; s: string };                                             // готовый текст (экранная клавиатура телефона): вводится как есть, без учёта раскладки
export type RcWhy = "denied" | "busy" | "unsupported" | "timeout";
export type RcMsg = { t: "req" } | { t: "cancel" } | { t: "stop" } | { t: "cap?" } | { t: "cap"; ok: boolean } | { t: "ans"; ok: boolean; why?: RcWhy } | RcInput;

const unit = (v: unknown) => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1;
const WHY: RcWhy[] = ["denied", "busy", "unsupported", "timeout"];
/** Текст для ввода: до 200 знаков, без управляющих символов (Enter и Backspace идут клавишами). */
export const TEXT = /^[^\u0000-\u001f\u007f]{1,200}$/u;

/** Разбор входящего сообщения: всё, что не по протоколу, отбрасывается. */
export function parseRc(raw: Uint8Array): RcMsg | null {
  if (raw.byteLength > 512) return null;
  let m: Record<string, unknown>;
  try { m = JSON.parse(new TextDecoder().decode(raw)); } catch { return null; }
  if (!m || typeof m !== "object") return null;
  switch (m.t) {
    case "req": case "cancel": case "stop": case "cap?": return { t: m.t };
    case "cap": return typeof m.ok === "boolean" ? { t: "cap", ok: m.ok } : null;
    case "t": return typeof m.s === "string" && TEXT.test(m.s) ? { t: "t", s: m.s } : null;
    case "ans": return typeof m.ok === "boolean" ? { t: "ans", ok: m.ok, why: WHY.includes(m.why as RcWhy) ? (m.why as RcWhy) : undefined } : null;
    case "m": return unit(m.x) && unit(m.y) ? { t: "m", x: m.x as number, y: m.y as number } : null;
    case "b": return (m.b === 0 || m.b === 1 || m.b === 2) && typeof m.d === "boolean" && unit(m.x) && unit(m.y) ? { t: "b", b: m.b, d: m.d, x: m.x as number, y: m.y as number } : null;
    case "w": return Number.isInteger(m.dx) && Number.isInteger(m.dy) && Math.abs(m.dx as number) <= 2400 && Math.abs(m.dy as number) <= 2400 ? { t: "w", dx: m.dx as number, dy: m.dy as number } : null;
    case "k": return typeof m.c === "string" && /^[A-Za-z0-9]{1,24}$/.test(m.c) && typeof m.d === "boolean" ? { t: "k", c: m.c, d: m.d } : null;
    default: return null;
  }
}
export const encodeRc = (m: RcMsg) => new TextEncoder().encode(JSON.stringify(m));

/** Точка на кадре (доли 0…1) под указателем для видео с object-fit: contain; вне картинки (на чёрных полях) — null. */
export function videoPoint(cx: number, cy: number, r: { left: number; top: number; width: number; height: number }, vw: number, vh: number): { x: number; y: number } | null {
  if (!vw || !vh || !r.width || !r.height) return null;
  const s = Math.min(r.width / vw, r.height / vh);
  const w = vw * s, h = vh * s;
  const x = (cx - r.left - (r.width - w) / 2) / w, y = (cy - r.top - (r.height - h) / 2) / h;
  if (x < 0 || y < 0 || x > 1 || y > 1) return null;
  return { x: Math.round(x * 10000) / 10000, y: Math.round(y * 10000) / 10000 };
}

/** Колесо браузера → единицы Windows: строка ≈ 40 px, щелчок колеса ≈ 100 px = 120 единиц; знак — как в Windows (от себя — плюс). */
export function wheelUnits(delta: number, mode: number): number {
  const px = delta * (mode === 1 ? 40 : mode === 2 ? 800 : 1);
  return Math.max(-2400, Math.min(2400, -Math.round(px * 1.2)));
}

/** Состояние для интерфейса: управляю ли я чужим экраном (`target`), управляет ли кто-то моим (`host`), чьими показами можно управлять (`caps`). */
export type RcState = { target: string | null; phase: "asking" | "active" | null; host: { identity: string; name: string } | null; caps: Record<string, boolean> };
export const RC_IDLE: RcState = { target: null, phase: null, host: null, caps: {} };

type DesktopRc = { ask(name: string): Promise<unknown>; input(e: RcInput): void; stop(): void; can?(): Promise<unknown> };
const bridge = (): DesktopRc | null => desktop?.remoteControl ?? null;

export class RemoteControl {
  state: RcState = RC_IDLE;
  private probed = new Set<string>();             // у кого из показывающих уже спросили «можно ли управлять»
  private reprobes: ReturnType<typeof setTimeout>[] = [];
  private room: Room | null = null;
  private asking: string | null = null;            // чей запрос сейчас ждёт ответа показывающего
  private waitTimer: ReturnType<typeof setTimeout> | null = null;
  private off: (() => void) | null = null;

  constructor(private onChange: (s: RcState) => void, private say: (text: string) => void, private sharing: () => boolean, private rc: () => DesktopRc | null = bridge) {}

  /** Новая комната (вход или переподключение): прежние разрешения не переносятся. */
  bind(room: Room): void {
    this.reset();
    this.room = room;
    room.on(RoomEvent.DataReceived, (payload, who, _kind, topic) => { if (topic === RC_TOPIC && who && this.room === room) this.receive(payload, who); })
      .on(RoomEvent.ParticipantDisconnected, (p) => { if (this.room === room) this.gone(p.identity); });
    this.off ??= onDesktopCommand("rc-stopped", () => this.hostEnded(true));
  }

  dispose(): void { this.reset(); this.off?.(); this.off = null; this.room = null; }

  // -------------------------------------------------------------------- просящий
  /** Кто сейчас показывает экран (кроме меня): новых спрашиваем, можно ли управлять их показом; закончивших забываем — новый показ спросим заново. */
  sharers(identities: string[]): void {
    const now = new Set(identities);
    let caps = this.state.caps, changed = false;
    for (const id of [...this.probed]) if (!now.has(id)) { this.probed.delete(id); if (id in caps) { caps = { ...caps }; delete caps[id]; changed = true; } }
    if (changed) this.set({ caps });
    for (const id of now) if (!this.probed.has(id)) {
      this.probed.add(id);
      this.send(id, { t: "cap?" });
      // первый вопрос может прийти раньше, чем показ у показывающего отмечен начатым (ответ «нет»), — переспрашиваем, пока не «да»
      for (const ms of REPROBE_MS) this.reprobes.push(setTimeout(() => { if (this.probed.has(id) && this.state.caps[id] !== true) this.send(id, { t: "cap?" }); }, ms));
    }
  }

  request(identity: string): void {
    if (this.state.target) return;
    this.set({ target: identity, phase: "asking" });
    this.send(identity, { t: "req" });
    this.waitTimer = setTimeout(() => { if (this.state.phase === "asking") { this.endTarget(); this.say("Нет ответа на запрос управления экраном."); } }, ASK_WAIT_MS);
  }
  /** Отменить запрос или прекратить управление. */
  release(): void {
    const t = this.state.target;
    if (!t) return;
    this.send(t, { t: this.state.phase === "asking" ? "cancel" : "stop" });
    this.endTarget();
  }
  input(e: RcInput): void { if (this.state.phase === "active" && this.state.target) this.send(this.state.target, e); }
  /** Показ экрана того, кем управляю, закончился. */
  screenGone(identity: string): void { if (this.state.target === identity) { this.endTarget(); this.say("Показ экрана закончился — управление завершено."); } }

  // -------------------------------------------------------------------- показывающий
  /** Мой показ закончился или я сам забираю управление. */
  stopHost(): void { this.hostEnded(false); }

  private receive(payload: Uint8Array, who: Participant): void {
    const m = parseRc(payload);
    if (!m) return;
    const id = who.identity;
    if (id.startsWith("g-")) return;     // гость: только звонок, управление экраном ему не предлагается (сервер и так не даёт гостю канал данных)
    if (m.t === "ans" || (m.t === "stop" && this.state.target === id)) return this.fromHost(id, m);
    if (m.t === "cap") { if (this.probed.has(id)) this.set({ caps: { ...this.state.caps, [id]: m.ok } }); return; }
    if (m.t === "cap?") return void this.canHost().then((ok) => this.send(id, { t: "cap", ok }));
    if (m.t === "req") return void this.ask(id, who.name || id);
    if (m.t === "cancel" && this.asking === id) { this.asking = null; this.rc()?.stop(); return; }
    if (m.t === "stop" && this.state.host?.identity === id) { this.rc()?.stop(); this.set({ host: null }); return; }
    if (m.t !== "cancel" && m.t !== "stop" && this.state.host?.identity === id) this.rc()?.input(m);
  }

  /** Можно ли управлять моим показом: приложение (не браузер), показ всего экрана, система поддерживает ввод (в Linux — сеанс X11). */
  private async canHost(): Promise<boolean> {
    const rc = this.rc();
    if (!rc?.can || !this.sharing()) return false;
    try { return (await rc.can()) === true; } catch { return false; }
  }

  private async ask(id: string, name: string): Promise<void> {
    const rc = this.rc();
    if (!rc || !this.sharing()) return this.send(id, { t: "ans", ok: false, why: "unsupported" });
    if (this.asking || this.state.host) return this.send(id, { t: "ans", ok: false, why: "busy" });
    this.asking = id;
    let r: unknown;
    try { r = await rc.ask(name); } catch { r = "unavailable"; }
    if (this.asking !== id) { if (r === "granted") rc.stop(); return; }        // просящий отменил или комната сменилась
    this.asking = null;
    if (r === "granted") { this.set({ host: { identity: id, name } }); this.send(id, { t: "ans", ok: true }); return; }
    this.send(id, { t: "ans", ok: false, why: r === "denied" ? "denied" : r === "timeout" ? "timeout" : r === "busy" ? "busy" : "unsupported" });
  }

  private fromHost(id: string, m: RcMsg): void {
    if (this.state.target !== id) return;
    if (m.t === "stop") { this.endTarget(); this.say("Показывающий забрал управление экраном."); return; }
    if (m.t !== "ans" || this.state.phase !== "asking") return;
    if (m.ok) { this.clearWait(); this.set({ phase: "active" }); return; }
    this.endTarget();
    if (m.why === "unsupported") this.set({ caps: { ...this.state.caps, [id]: false } });
    this.say(m.why === "denied" ? "Показывающий не разрешил управление экраном."
      : m.why === "busy" ? "Экраном уже управляет другой участник или ждёт ответа."
      : m.why === "timeout" ? "Показывающий не ответил на запрос управления."
      : "Управление этим экраном недоступно: показывающему нужно приложение Peregovorka (Windows, Linux X11 или Android) и показ всего экрана, а не окна.");
  }

  private hostEnded(notifyFromApp: boolean): void {
    const h = this.state.host;
    if (this.asking && !notifyFromApp) { this.asking = null; this.rc()?.stop(); }
    if (!h) return;
    if (!notifyFromApp) this.rc()?.stop();
    this.send(h.identity, { t: "stop" });
    this.set({ host: null });
  }

  private gone(identity: string): void {
    if (this.state.target === identity) this.endTarget();
    if (this.asking === identity) { this.asking = null; this.rc()?.stop(); }
    if (this.state.host?.identity === identity) { this.rc()?.stop(); this.set({ host: null }); }
  }

  private reset(): void {
    this.clearWait();
    for (const t of this.reprobes) clearTimeout(t);
    this.reprobes = [];
    if (this.state.host || this.asking) this.rc()?.stop();
    this.asking = null;
    this.probed.clear();
    this.set(RC_IDLE);
  }
  private endTarget(): void { this.clearWait(); this.set({ target: null, phase: null }); }
  private clearWait(): void { if (this.waitTimer) clearTimeout(this.waitTimer); this.waitTimer = null; }
  private set(p: Partial<RcState>): void { this.state = { ...this.state, ...p }; this.onChange(this.state); }
  private send(to: string, m: RcMsg): void {
    void this.room?.localParticipant.publishData(encodeRc(m), { reliable: true, destinationIdentities: [to], topic: RC_TOPIC }).catch(() => undefined);
  }
}
