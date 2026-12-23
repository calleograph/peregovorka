import { afterEach, describe, expect, it, vi } from "vitest";
import { browserProbe } from "./OutlookAdmin";

const O = "https://meet.example.org";

describe("проверка внешнего адреса из браузера (сервер к своему адресу не пускают)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("со страницы того же адреса: ответ 200 — открывается, 403 от WAF — сбой с кодом, сеть — не открылся", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
    expect(await browserProbe(`${O}/api/v1/outlook/config`, O)).toEqual({ ok: true, text: "Из этого браузера адрес открывается." });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 403 })));
    expect(await browserProbe(`${O}/outlook/taskpane.html`, O)).toEqual({ ok: false, text: "Из этого браузера: HTTP 403." });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    expect((await browserProbe(`${O}/outlook/taskpane.html`, O)).ok).toBe(false);
  });

  it("с другого адреса (по IP) не проверяет: браузер не покажет код ответа, и «не открылся» был бы ложным", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const r = await browserProbe(`${O}/api/v1/outlook/config`, "https://192.0.2.10");
    expect(r.ok).toBeNull();
    expect(r.text).toContain(O);
    expect(fetch).not.toHaveBeenCalled();
  });
});
