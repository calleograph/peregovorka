import { afterEach, describe, expect, it, vi } from "vitest";
import type { LocalAudioTrack } from "livekit-client";
import { applyNoiseMode, browserNoiseSuppression, isNoiseMode, migrateNoiseMode } from "./noiseMode";

const fakeTrack = (setProcessor: () => Promise<void>) => ({
  mediaStreamTrack: { getSettings: () => ({ noiseSuppression: false }) },
  getProcessor: vi.fn(() => undefined), stopProcessor: vi.fn(async () => undefined), setProcessor: vi.fn(setProcessor),
}) as unknown as LocalAudioTrack;

function supportWorklet() {
  vi.stubGlobal("AudioContext", class {});
  vi.stubGlobal("AudioWorkletNode", class {});
}

afterEach(() => vi.unstubAllGlobals());

describe("режимы шумоподавления", () => {
  it("распознаёт режимы и переносит старый флаг", () => {
    expect(["off", "standard", "enhanced"].every(isNoiseMode)).toBe(true);
    expect(isNoiseMode("loud")).toBe(false);
    expect(migrateNoiseMode({ noiseSuppression: false })).toBe("off");
    expect(migrateNoiseMode({})).toBe("enhanced");            // выбора нет — режим по умолчанию
    expect(migrateNoiseMode({ noiseSuppression: true })).toBe("standard");   // прежний явный выбор не меняется
    expect(migrateNoiseMode({ noiseMode: "enhanced", noiseSuppression: false })).toBe("enhanced");
  });

  it("браузерное подавление включено только в стандартном режиме", () => {
    expect([browserNoiseSuppression("off"), browserNoiseSuppression("standard"), browserNoiseSuppression("enhanced")]).toEqual([false, true, false]);
  });

  it("стандартный и выключенный режимы только перезапускают захват с нужным флагом", async () => {
    const restart = vi.fn(async () => undefined);
    const t = fakeTrack(async () => undefined);
    expect(await applyNoiseMode(t, "standard", restart, () => undefined)).toEqual({ mode: "standard", fellBack: false });
    expect(await applyNoiseMode(t, "off", restart, () => undefined)).toEqual({ mode: "off", fellBack: false });
    expect(restart.mock.calls).toEqual([[true], [false]]);
    expect(t.setProcessor).not.toHaveBeenCalled();
  });

  it("усиленный режим без AudioWorklet (среда без браузерных API) откатывается на стандартный", async () => {
    const restart = vi.fn(async () => undefined);
    const t = fakeTrack(async () => undefined);
    const r = await applyNoiseMode(t, "enhanced", restart, () => undefined);
    expect(r).toMatchObject({ mode: "standard", fellBack: true });
    expect(restart).toHaveBeenLastCalledWith(true);          // после отката браузерное подавление снова включено
    expect(t.setProcessor).not.toHaveBeenCalled();
  });

  it("в усиленном режиме применяет настройки захвата даже при уже выключенном NS", async () => {
    supportWorklet();
    const capture = vi.fn(async () => undefined);
    const track = fakeTrack(async () => undefined);
    await expect(applyNoiseMode(track, "enhanced", capture, () => undefined)).resolves.toMatchObject({ mode: "enhanced" });
    expect(capture).toHaveBeenCalledExactlyOnceWith(false);
    expect(track.setProcessor).toHaveBeenCalledOnce();
  });

  it("при отказе стандартного захвата не подтверждает откат", async () => {
    supportWorklet();
    const capture = vi.fn(async (ns: boolean) => { if (ns) throw new Error("device_busy"); });
    const track = fakeTrack(async () => { throw new Error("worklet_failed"); });
    await expect(applyNoiseMode(track, "enhanced", capture, () => undefined)).rejects.toThrow("device_busy");
    expect(capture.mock.calls).toEqual([[false], [true]]);
  });

  it("отложенный отказ после выхода из комнаты не открывает микрофон повторно", async () => {
    supportWorklet();
    const capture = vi.fn(async () => undefined);
    let current = true;
    const track = fakeTrack(async () => {
      current = false;
      throw new Error("worklet_failed");
    });
    expect(await applyNoiseMode(track, "enhanced", capture, () => undefined, () => current)).toBeNull();
    expect(capture).toHaveBeenCalledExactlyOnceWith(false);
  });

  it("игнорирует ошибку обработчика после отмены настроек", async () => {
    supportWorklet();
    const callback = vi.fn();
    const track = fakeTrack(async () => undefined);
    let current = true;
    await applyNoiseMode(track, "enhanced", async () => undefined, callback, () => current);
    const [processor] = vi.mocked(track.setProcessor).mock.calls[0];
    current = false;
    (processor as { onError?: (reason: string) => void }).onError?.("processorerror");
    expect(callback).not.toHaveBeenCalled();
  });
});
