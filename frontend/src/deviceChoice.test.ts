import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const app = vi.hoisted(() => ({ media: null as null | { mic: string; speaker: string; camera: string } }));
vi.mock("./desktopMedia", () => ({
  desktopMediaCached: () => app.media,
  pickByLabel: <T extends { label: string }>(list: T[], label: string) => (label ? list.find((d) => d.label === label) ?? null : null),
}));
import { preferredDevice, rememberDevice } from "./deviceChoice";

const store = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } }; };
const mics = [{ deviceId: "default", label: "По умолчанию", kind: "audioinput" }, { deviceId: "a", label: "Встроенный", kind: "audioinput" }, { deviceId: "b", label: "Гарнитура", kind: "audioinput" }];

describe("запомненное устройство", () => {
  beforeEach(() => { vi.stubGlobal("localStorage", store()); app.media = null; });
  afterEach(() => vi.unstubAllGlobals());

  it("ничего не выбрано — системное", () => expect(preferredDevice("audioinput", mics)).toBeUndefined());

  it("выбор переживает перезапуск; сменился идентификатор — находим по названию; отключено — системное", async () => {
    await rememberDevice("audioinput", "b", mics);
    expect(preferredDevice("audioinput", mics)).toBe("b");
    expect(preferredDevice("audioinput", [mics[0], { deviceId: "b2", label: "Гарнитура", kind: "audioinput" }])).toBe("b2");
    expect(preferredDevice("audioinput", mics.slice(0, 2))).toBeUndefined();
    expect(preferredDevice("audiooutput", mics)).toBeUndefined();          // виды не смешиваются
  });

  it("приложение: свой выбор важнее настроек, но более поздняя правка настроек важнее выбора", async () => {
    app.media = { mic: "Встроенный", speaker: "", camera: "" };
    expect(preferredDevice("audioinput", mics)).toBe("a");
    await rememberDevice("audioinput", "b", mics);
    expect(preferredDevice("audioinput", mics)).toBe("b");
    expect(preferredDevice("audioinput", mics.slice(0, 2))).toBe("a");    // гарнитуру отключили — как в настройках
    app.media = { mic: "", speaker: "", camera: "" };
    expect(preferredDevice("audioinput", mics)).toBeUndefined();
  });

  it("хранилище недоступно — без ошибок", async () => {
    vi.stubGlobal("localStorage", { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } });
    await expect(rememberDevice("audioinput", "b", mics)).resolves.toBeUndefined();
    expect(preferredDevice("audioinput", mics)).toBeUndefined();
  });
});
