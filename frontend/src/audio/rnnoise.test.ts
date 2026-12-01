import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Track, type AudioProcessorOptions } from "livekit-client";
import { RnnoiseProcessor } from "./rnnoise";

const loadRnnoise = vi.hoisted(() => vi.fn(async (): Promise<ArrayBuffer> => new ArrayBuffer(0)));

vi.mock("@sapphi-red/web-noise-suppressor", () => ({
  RnnoiseWorkletNode: class extends AudioWorkletNode { destroy() {} },
  loadRnnoise,
}));
vi.mock("@sapphi-red/web-noise-suppressor/rnnoiseWorklet.js?url", () => ({ default: "/rnnoise.js" }));
vi.mock("@sapphi-red/web-noise-suppressor/rnnoise.wasm?url", () => ({ default: "/rnnoise.wasm" }));
vi.mock("@sapphi-red/web-noise-suppressor/rnnoise_simd.wasm?url", () => ({ default: "/rnnoise_simd.wasm" }));

class NodeStub {
  connect() {}
  disconnect() {}
}

class ContextStub {
  static current: ContextStub;
  constructor() { ContextStub.current = this; }
  state: AudioContextState = "suspended";
  onstatechange?: (() => void) | null;
  output = { stop: vi.fn() };
  resume = vi.fn(async () => { this.state = "running"; });
  close = vi.fn(async () => { this.state = "closed"; });
  audioWorklet = { addModule: vi.fn(async (_url: string) => undefined) };
  createMediaStreamDestination() { return Object.assign(new NodeStub(), { stream: { getAudioTracks: () => [this.output] } }); }
  createMediaStreamSource() { return new NodeStub(); }
  createGain() { return Object.assign(new NodeStub(), { gain: { value: 1 } }); }
}

const options = () => ({ kind: Track.Kind.Audio, track: { readyState: "live" } }) as AudioProcessorOptions;

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("AudioContext", ContextStub);
  vi.stubGlobal("AudioWorkletNode", NodeStub);
  vi.stubGlobal("MediaStream", class {});
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("запуск и остановка RNNoise", () => {
  it("при зависшем контексте завершает init и останавливает выход до завершения resume", async () => {
    const processor = new RnnoiseProcessor();
    let finishResume!: () => void;
    loadRnnoise.mockImplementationOnce(async () => {
      ContextStub.current.resume.mockImplementationOnce(() => new Promise(resolve => { finishResume = resolve; }));
      return new ArrayBuffer(0);
    });

    const rejected = expect(processor.init(options())).rejects.toThrow("timeout");
    await vi.dynamicImportSettled();
    await vi.advanceTimersByTimeAsync(8000);
    await rejected;
    const ctx = ContextStub.current;
    expect(ctx.close).toHaveBeenCalledOnce();
    expect(ctx.output.stop).toHaveBeenCalledOnce();
    expect(processor.processedTrack).toBeUndefined();
    finishResume();
    await vi.advanceTimersByTimeAsync(0);
    expect(ctx.onstatechange).toBeNull();
    expect(processor.stage).toBe("none");
  });

  it("при отмене во время загрузки worklet освобождает контекст и выход", async () => {
    let finishGate!: () => void;
    let active = true;
    loadRnnoise.mockImplementationOnce(async () => {
      ContextStub.current.audioWorklet.addModule.mockImplementation(url =>
        url.endsWith("noise-gate.worklet.js") ? new Promise(resolve => { finishGate = () => resolve(undefined); }) : Promise.resolve(undefined));
      return new ArrayBuffer(0);
    });
    const processor = new RnnoiseProcessor(() => active);
    const rejected = expect(processor.init(options())).rejects.toThrow("capture_changed");
    await vi.dynamicImportSettled();
    await vi.advanceTimersByTimeAsync(0);
    active = false;
    finishGate();
    await rejected;
    expect(ContextStub.current.output.stop).toHaveBeenCalledOnce();
    expect(ContextStub.current.close).toHaveBeenCalledOnce();
    expect(processor.processedTrack).toBeUndefined();
  });

  it("после запуска сообщает только о длительной остановке контекста", async () => {
    const processor = new RnnoiseProcessor();
    processor.onError = vi.fn();
    await processor.init(options());
    const ctx = ContextStub.current;
    expect(processor.stage).toBe("gate");

    ctx.state = "suspended";
    ctx.onstatechange?.();
    await vi.advanceTimersByTimeAsync(500);
    ctx.state = "running";
    ctx.onstatechange?.();
    await vi.advanceTimersByTimeAsync(1000);
    expect(processor.onError).not.toHaveBeenCalled();

    ctx.state = "suspended";
    ctx.onstatechange?.();
    await vi.advanceTimersByTimeAsync(1000);
    expect(processor.onError).toHaveBeenCalledExactlyOnceWith("audio_context_suspended");
    await processor.destroy();
  });
});
