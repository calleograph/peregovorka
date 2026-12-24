import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mfaError, parseReturn, readPending, savePending } from "./mfa";

const store = new Map<string, string>();
beforeEach(() => { store.clear(); vi.stubGlobal("sessionStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v), removeItem: (k: string) => store.delete(k) }); });
afterEach(() => vi.unstubAllGlobals());

const p = { challenge: "c", url: "https://access.example.org/1", until: 2000, path: "/rooms/a?x=1" };

describe("ожидание подтверждения MULTIFACTOR", () => {
  it("переживает уход со страницы и забывается по сроку", () => {
    savePending(p);
    expect(readPending(1000)).toEqual(p);
    expect(readPending(3000)).toBeNull();
    expect(store.size).toBe(0);
  });
  it("не открывает адрес с опасной схемой", () => {
    savePending({ ...p, url: "javascript:alert(1)" });
    expect(readPending(1000)).toBeNull();
  });
  it("разбирает возврат", () => {
    expect(parseReturn("#code=abc")).toEqual({ code: "abc" });
    expect(parseReturn("#error=mfa_used")).toEqual({ error: "mfa_used" });
    expect(parseReturn("#test")).toEqual({ test: true });
    expect(parseReturn("")).toEqual({});
    expect(mfaError("mfa_used")).toContain("уже использовано");
    expect(mfaError("что-то новое")).toContain("не прошёл проверку");
  });
});
