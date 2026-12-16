import { describe, expect, it, vi } from "vitest";
import { RoomEvent, type Room } from "livekit-client";
import { RC_IDLE, RC_TOPIC, REPROBE_MS, RemoteControl, encodeRc, parseRc, videoPoint, wheelUnits, type RcMsg, type RcState } from "./remoteControl";

const enc = (v: unknown) => new TextEncoder().encode(JSON.stringify(v));

describe("протокол управления экраном", () => {
  it("принимает только сообщения по протоколу", () => {
    expect(parseRc(enc({ t: "m", x: 0.5, y: 1 }))).toEqual({ t: "m", x: 0.5, y: 1 });
    expect(parseRc(enc({ t: "k", c: "KeyA", d: true, extra: 1 }))).toEqual({ t: "k", c: "KeyA", d: true });
    expect(parseRc(enc({ t: "ans", ok: false, why: "hack" }))).toEqual({ t: "ans", ok: false, why: undefined });
    expect(parseRc(enc({ t: "cap", ok: true }))).toEqual({ t: "cap", ok: true });
    expect(parseRc(enc({ t: "t", s: "Привет, мир" }))).toEqual({ t: "t", s: "Привет, мир" });
    for (const bad of [{ t: "m", x: 1.5, y: 0 }, { t: "b", b: 3, d: true, x: 0, y: 0 }, { t: "k", c: "Key A", d: true }, { t: "w", dx: 0.5, dy: 0 }, { t: "w", dx: 0, dy: 99999 }, { t: "eval" }, { t: "cap", ok: 1 }, { t: "t", s: "" }, { t: "t", s: "a\nb" }, { t: "t", s: "x".repeat(201) }, null])
      expect(parseRc(enc(bad))).toBeNull();
    expect(parseRc(new TextEncoder().encode("{"))).toBeNull();
    expect(parseRc(new Uint8Array(600))).toBeNull();
  });
  it("точка на кадре с полями (object-fit: contain)", () => {
    const r = { left: 0, top: 0, width: 200, height: 100 };          // кадр 100×100 вписан по центру: поля по 50 px слева и справа
    expect(videoPoint(100, 50, r, 100, 100)).toEqual({ x: 0.5, y: 0.5 });
    expect(videoPoint(50, 0, r, 100, 100)).toEqual({ x: 0, y: 0 });
    expect(videoPoint(20, 50, r, 100, 100)).toBeNull();
    expect(videoPoint(10, 10, r, 0, 0)).toBeNull();
  });
  it("колесо: вниз — минус в единицах Windows, щелчок ≈ 120", () => {
    expect(wheelUnits(100, 0)).toBe(-120);
    expect(wheelUnits(-3, 1)).toBe(144);
    expect(wheelUnits(1e6, 0)).toBe(-2400);
  });
});

function fakeRoom(sharing = true) {
  const h = new Map<string, (...a: unknown[]) => void>();
  const sent: { to: string; m: RcMsg }[] = [];
  const room = {
    on(ev: string, fn: (...a: unknown[]) => void) { h.set(ev, fn); return room; },
    localParticipant: {
      isScreenShareEnabled: sharing,
      publishData: async (data: Uint8Array, o: { destinationIdentities: string[]; topic: string }) => { expect(o.topic).toBe(RC_TOPIC); sent.push({ to: o.destinationIdentities[0], m: parseRc(data)! }); },
    },
  };
  const from = (identity: string, m: RcMsg, topic = RC_TOPIC) => h.get(RoomEvent.DataReceived)?.(encodeRc(m), { identity, name: `Имя ${identity}` }, 0, topic);
  const leave = (identity: string) => h.get(RoomEvent.ParticipantDisconnected)?.({ identity });
  return { room: room as unknown as Room, sent, from, leave };
}
const tick = () => new Promise((r) => setTimeout(r, 0));

describe("показывающий", () => {
  function host(answer: unknown, sharing = true) {
    const r = fakeRoom(sharing);
    const bridge = { ask: vi.fn(async () => answer), input: vi.fn(), stop: vi.fn(), can: vi.fn(async () => true) };
    let st: RcState = RC_IDLE;
    const rc = new RemoteControl((s) => { st = s; }, () => undefined, () => r.room.localParticipant.isScreenShareEnabled, () => bridge);
    rc.bind(r.room);
    return { ...r, bridge, rc, state: () => st };
  }

  it("разрешил — ввод только от того, кому разрешено; прекращение снимает разрешение", async () => {
    const t = host("granted");
    t.from("u-1", { t: "req" });
    await tick();
    expect(t.bridge.ask).toHaveBeenCalledWith("Имя u-1");
    expect(t.sent).toEqual([{ to: "u-1", m: { t: "ans", ok: true } }]);
    expect(t.state().host).toEqual({ identity: "u-1", name: "Имя u-1" });
    t.from("u-2", { t: "m", x: 0.1, y: 0.1 });
    t.from("u-1", { t: "m", x: 0.2, y: 0.3 });
    t.from("u-1", { t: "m", x: 0.2, y: 0.3 }, "other-topic");
    expect(t.bridge.input.mock.calls).toEqual([[{ t: "m", x: 0.2, y: 0.3 }]]);
    t.from("u-2", { t: "req" });
    await tick();
    expect(t.sent.at(-1)).toEqual({ to: "u-2", m: { t: "ans", ok: false, why: "busy" } });
    t.rc.stopHost();
    expect(t.bridge.stop).toHaveBeenCalled();
    expect(t.sent.at(-1)).toEqual({ to: "u-1", m: { t: "stop" } });
    t.from("u-1", { t: "m", x: 0.5, y: 0.5 });
    expect(t.bridge.input).toHaveBeenCalledTimes(1);
  });

  it("без приложения или без показа — сразу «недоступно»; отказ передаётся как есть", async () => {
    const t = host("denied", false);
    t.from("u-1", { t: "req" });
    await tick();
    expect(t.bridge.ask).not.toHaveBeenCalled();
    expect(t.sent.at(-1)?.m).toEqual({ t: "ans", ok: false, why: "unsupported" });
    (t.room.localParticipant as { isScreenShareEnabled: boolean }).isScreenShareEnabled = true;
    t.from("u-1", { t: "req" });
    await tick();
    expect(t.sent.at(-1)?.m).toEqual({ t: "ans", ok: false, why: "denied" });
    expect(t.state().host).toBeNull();
  });

  it("проверка «можно ли управлять»: да — только из приложения при показе всего экрана", async () => {
    const t = host("granted");
    t.from("u-1", { t: "cap?" });
    await tick();
    expect(t.sent.at(-1)).toEqual({ to: "u-1", m: { t: "cap", ok: true } });
    t.bridge.can.mockResolvedValueOnce(false);                       // показывают окно, а не экран, или Wayland
    t.from("u-1", { t: "cap?" });
    await tick();
    expect(t.sent.at(-1)?.m).toEqual({ t: "cap", ok: false });
    (t.room.localParticipant as { isScreenShareEnabled: boolean }).isScreenShareEnabled = false;
    t.from("u-1", { t: "cap?" });
    await tick();
    expect(t.sent.at(-1)?.m).toEqual({ t: "cap", ok: false });
  });

  it("браузер (нет приложения) отвечает «нельзя»", async () => {
    const r = fakeRoom(true);
    const rc = new RemoteControl(() => undefined, () => undefined, () => true, () => null);
    rc.bind(r.room);
    r.from("u-1", { t: "cap?" });
    await tick(); await tick();
    expect(r.sent).toEqual([{ to: "u-1", m: { t: "cap", ok: false } }]);
  });

  it("управляющий ушёл из встречи — управление снимается", async () => {
    const t = host("granted");
    t.from("u-1", { t: "req" });
    await tick();
    t.leave("u-1");
    expect(t.bridge.stop).toHaveBeenCalled();
    expect(t.state().host).toBeNull();
  });
});

describe("просящий", () => {
  it("запрос, согласие, ввод адресно, прекращение", async () => {
    const r = fakeRoom();
    const said: string[] = [];
    let st: RcState = RC_IDLE;
    const rc = new RemoteControl((s) => { st = s; }, (t) => said.push(t), () => false, () => null);
    rc.bind(r.room);
    rc.input({ t: "m", x: 0, y: 0 });                    // без разрешения ничего не уходит
    rc.request("u-host");
    expect(st).toMatchObject({ target: "u-host", phase: "asking" });
    r.from("u-other", { t: "ans", ok: true });           // чужой ответ не засчитывается
    expect(st.phase).toBe("asking");
    r.from("u-host", { t: "ans", ok: true });
    expect(st.phase).toBe("active");
    rc.input({ t: "k", c: "KeyA", d: true });
    rc.release();
    await tick();
    expect(r.sent).toEqual([{ to: "u-host", m: { t: "req" } }, { to: "u-host", m: { t: "k", c: "KeyA", d: true } }, { to: "u-host", m: { t: "stop" } }]);
    expect(st).toMatchObject({ target: null, phase: null });
    rc.request("u-host");
    r.from("u-host", { t: "ans", ok: false, why: "unsupported" });
    expect(said.at(-1)).toMatch(/приложение Peregovorka/);
    expect(st.caps["u-host"]).toBe(false);
  });

  it("кнопка — только для тех, кто ответил «можно»; новый показ проверяется заново", async () => {
    const r = fakeRoom();
    let st: RcState = RC_IDLE;
    const rc = new RemoteControl((s) => { st = s; }, () => undefined, () => false, () => null);
    rc.bind(r.room);
    rc.sharers(["a", "b"]);
    rc.sharers(["a", "b"]);                                // повторно не спрашиваем
    await tick();
    expect(r.sent.map((x) => [x.to, x.m.t])).toEqual([["a", "cap?"], ["b", "cap?"]]);
    r.from("a", { t: "cap", ok: true });
    r.from("b", { t: "cap", ok: false });
    r.from("c", { t: "cap", ok: true });                   // кого не спрашивали — не учитываем
    expect(st.caps).toEqual({ a: true, b: false });
    rc.sharers(["b"]);                                     // «a» закончил показ
    expect(st.caps).toEqual({ b: false });
    rc.sharers(["a", "b"]);                                // начал новый — спрашиваем снова
    await tick();
    expect(r.sent.at(-1)).toEqual({ to: "a", m: { t: "cap?" } });
  });

  it("первый ответ «нельзя» не окончательный: показывающего переспрашивают, пока не ответит «можно»", async () => {
    vi.useFakeTimers();
    try {
      const r = fakeRoom();
      let st: RcState = RC_IDLE;
      const rc = new RemoteControl((s) => { st = s; }, () => undefined, () => false, () => null);
      rc.bind(r.room);
      rc.sharers(["a"]);
      r.from("a", { t: "cap", ok: false });                // показ у него ещё не отмечен начатым
      await vi.advanceTimersByTimeAsync(REPROBE_MS[0]);
      expect(r.sent.filter((x) => x.m.t === "cap?").length).toBe(2);
      r.from("a", { t: "cap", ok: true });
      expect(st.caps).toEqual({ a: true });
      await vi.advanceTimersByTimeAsync(REPROBE_MS.at(-1)!);
      expect(r.sent.filter((x) => x.m.t === "cap?").length).toBe(2);   // ответил «можно» — больше не спрашиваем
    } finally { vi.useRealTimers(); }
  });
});
