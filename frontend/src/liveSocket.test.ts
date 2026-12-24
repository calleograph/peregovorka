import { describe, expect, it } from "vitest";
import { backoffDelay } from "./liveSocket";

describe("пауза переподключения", () => {
  it("нарастает экспоненциально и ограничена 15 секундами", () => {
    const mid = () => 0.5; // без случайности: множитель ровно 1.0
    expect([0, 1, 2, 3, 4, 5, 6, 10].map((n) => backoffDelay(n, mid))).toEqual([500, 1000, 2000, 4000, 8000, 15000, 15000, 15000]);
  });

  it("случайность в пределах ±30 %", () => {
    expect(backoffDelay(3, () => 0)).toBe(2800);
    expect(backoffDelay(3, () => 1)).toBe(5200);
  });
});

describe("повтор при закрывающемся сокете", () => {
  it("в вкладке остаётся один сокет, и stop() закрывает его", async () => {
    const { vi } = await import("vitest");
    const listeners: Record<string, () => void> = {};
    const all: FakeWs[] = [];
    class FakeWs {
      static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
      readyState = 0;
      onopen: (() => void) | null = null;
      onmessage: ((m: { data: string }) => void) | null = null;
      onclose: ((e: { code: number }) => void) | null = null;
      constructor() { all.push(this); }
      send() { /* нет */ }
      close() { this.readyState = 2; }
    }
    vi.useFakeTimers();
    const t = globalThis as unknown as Record<string, (...a: unknown[]) => unknown>;     // таймеры берутся в момент вызова — уже поддельные
    vi.stubGlobal("window", { addEventListener: (k: string, f: () => void) => { listeners[k] = f; }, removeEventListener() {},
      setTimeout: (...a: unknown[]) => t.setTimeout(...a), clearTimeout: (...a: unknown[]) => t.clearTimeout(...a),
      setInterval: (...a: unknown[]) => t.setInterval(...a), clearInterval: (...a: unknown[]) => t.clearInterval(...a) });
    vi.stubGlobal("document", { addEventListener() {}, removeEventListener() {}, visibilityState: "visible" });
    vi.stubGlobal("location", { protocol: "https:", host: "x" });
    vi.stubGlobal("WebSocket", FakeWs);
    try {
      const { LiveSocket } = await import("./liveSocket");
      const s = new LiveSocket("m1", () => undefined, () => undefined);
      s.start();
      const a = all[0]; a.readyState = 1; a.onopen?.();
      a.readyState = 2; listeners.online();          // связь вернулась, пока старый сокет ещё закрывается
      const b = all[1]; b.readyState = 1; b.onopen?.();
      a.readyState = 3; a.onclose?.({ code: 1006 }); // запоздалое закрытие старого: обработчик отвязан
      vi.advanceTimersByTime(20_000);
      expect(all).toHaveLength(2);
      s.stop();
      expect(all.filter((w) => w.readyState <= 1)).toHaveLength(0);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });
});

describe("сеанс истёк во время встречи (код 4401)", () => {
  it("сокет сообщает об этом один раз и оживает после повторного входа, а после stop() — нет", async () => {
    const on: Record<string, () => void> = {};
    const all: { readyState: number; onclose: ((e: { code: number }) => void) | null; close(): void }[] = [];
    class FakeWs { static OPEN = 1; static CLOSING = 2; readyState = 1; onopen = null; onmessage = null; onclose = null; constructor() { all.push(this); } send() { /* нет */ } close() { this.readyState = 3; } }
    const { vi } = await import("vitest");
    vi.stubGlobal("window", { addEventListener: (k: string, f: () => void) => { on[k] = f; }, removeEventListener: (k: string) => { delete on[k]; }, setTimeout, clearTimeout, setInterval, clearInterval });
    vi.stubGlobal("document", { addEventListener() {}, removeEventListener() {}, visibilityState: "visible" });
    vi.stubGlobal("location", { protocol: "https:", host: "x" });
    vi.stubGlobal("WebSocket", FakeWs);
    try {
      const { setUnauthorizedHandler } = await import("./api");
      const { LiveSocket } = await import("./liveSocket");
      const lost = vi.fn();
      setUnauthorizedHandler(lost);
      const s = new LiveSocket("m1", () => undefined, () => undefined);
      s.start();
      all[0].readyState = 3; all[0].onclose?.({ code: 4401 });
      expect(lost).toHaveBeenCalledTimes(1);
      on.online(); expect(all).toHaveLength(1);              // без входа не стучимся
      on["pg:relogin"](); expect(all).toHaveLength(2);
      s.stop(); expect(on["pg:relogin"]).toBeUndefined();
      setUnauthorizedHandler(null);
    } finally { vi.unstubAllGlobals(); }
  });
});
