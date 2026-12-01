import type { AudioProcessorOptions, Track, TrackProcessor } from "livekit-client";

/** RNNoise и WASM подгружаются при первом включении. Звук обрабатывается локально в контексте 48 кГц. */
const SAMPLE_RATE = 48000;
const STARTUP_TIMEOUT_MS = 8000;
const CONTEXT_PAUSE_MS = 1000;
export const GATE_OPTIONS = { depthDb: 24, floorDb: -64, reduceDb: 14, holdMs: 200, lookaheadMs: 24, debounceMs: 18, attackMs: 2.5, releaseMs: 90, makeupDb: 0 };
const GATE_URL = "/audio/noise-gate.worklet.js";
const FALLBACK_GAIN_DB = 5;

export function rnnoiseSupported(): boolean {
  return typeof AudioContext !== "undefined" && typeof AudioWorkletNode !== "undefined" && typeof WebAssembly !== "undefined";
}

export class RnnoiseProcessor implements TrackProcessor<Track.Kind.Audio, AudioProcessorOptions> {
  name = "rnnoise";
  processedTrack?: MediaStreamTrack;
  onError?: (reason: string) => void;
  private ctx?: AudioContext;
  private source?: MediaStreamAudioSourceNode;
  private node?: { destroy(): void } & AudioWorkletNode;
  private dest?: MediaStreamAudioDestinationNode;
  private tail?: AudioNode;
  private startup?: AbortController;
  private pauseTimer?: ReturnType<typeof setTimeout>;
  private failureReported = false;
  stage: "gate" | "gain" | "none" = "none";

  constructor(private readonly canStart: () => boolean = () => true) {}

  init(opts: AudioProcessorOptions): Promise<void> {
    return this.configure(opts, this.canStart);
  }

  restart(opts: AudioProcessorOptions): Promise<void> {
    return this.configure(opts);
  }

  async destroy(): Promise<void> {
    this.startup?.abort();
    this.startup = undefined;
    clearTimeout(this.pauseTimer);
    this.pauseTimer = undefined;

    const { ctx, source, node, tail, dest, processedTrack } = this;
    this.ctx = this.source = this.node = this.dest = this.tail = this.processedTrack = undefined;
    this.stage = "none";
    this.failureReported = false;
    if (ctx) ctx.onstatechange = null;
    if (node) node.onprocessorerror = null;
    if (tail && tail instanceof AudioWorkletNode) tail.onprocessorerror = null;
    try { source?.disconnect(); node?.disconnect(); tail?.disconnect(); node?.destroy(); dest?.disconnect(); } catch { /* уже отключено */ }
    processedTrack?.stop();
    // Закрытие контекста не должно продлевать блокировку SDK.
    if (ctx && ctx.state !== "closed") void ctx.close().catch(() => undefined);
  }

  private async configure(opts: AudioProcessorOptions, canStart = () => true): Promise<void> {
    if (!rnnoiseSupported()) throw new Error("not_supported");
    const startup = new AbortController();
    this.startup = startup;
    const { signal } = startup;
    const check = () => {
      if (signal.aborted) throw signal.reason ?? new Error("cancelled");
      if (!canStart() || opts.localTrack?.isStopped || opts.track.readyState === "ended") throw new Error("capture_changed");
    };
    const interrupted = new Promise<never>((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason ?? new Error("cancelled")), { once: true });
    });
    // SDK держит блокировку дорожки, пока ждёт init/restart. Ограничиваем сам обработчик.
    const timer = setTimeout(() => startup.abort(new Error("timeout")), STARTUP_TIMEOUT_MS);
    try {
      await Promise.race([this.prepare(opts.track, check), interrupted]);
      check();
    } catch (e) {
      if (this.startup === startup) await this.destroy();
      throw e;
    } finally {
      clearTimeout(timer);
      if (this.startup === startup) this.startup = undefined;
    }
  }

  private async prepare(track: MediaStreamTrack, check: () => void): Promise<void> {
    check();
    if (!this.ctx) await this.build(check);
    check();
    const ctx = this.ctx!;
    this.source?.disconnect();
    this.source = ctx.createMediaStreamSource(new MediaStream([track]));
    this.source.connect(this.node!);
    await ctx.resume();
    check();
    if (ctx.state !== "running") throw new Error("audio_context_not_running");
    ctx.onstatechange = () => {
      clearTimeout(this.pauseTimer);
      if (ctx.state === "running") return;
      this.pauseTimer = setTimeout(() => {
        if (this.ctx === ctx && ctx.state !== "running") this.fail("audio_context_" + ctx.state);
      }, CONTEXT_PAUSE_MS);
    };
  }

  private fail(reason: string): void {
    if (this.startup) {
      this.startup.abort(new Error(reason));
    } else if (!this.failureReported) {
      this.failureReported = true;
      this.onError?.(reason);
    }
  }

  private async build(check: () => void): Promise<void> {
    const [{ RnnoiseWorkletNode, loadRnnoise }, worklet, wasm, simd] = await Promise.all([
      import("@sapphi-red/web-noise-suppressor"),
      import("@sapphi-red/web-noise-suppressor/rnnoiseWorklet.js?url"),
      import("@sapphi-red/web-noise-suppressor/rnnoise.wasm?url"),
      import("@sapphi-red/web-noise-suppressor/rnnoise_simd.wasm?url"),
    ]);
    check();
    // Контекст ничего не воспроизводит. Chromium не должен захватывать системное устройство вывода.
    const ctx = this.ctx = new AudioContext({ sampleRate: SAMPLE_RATE, latencyHint: "interactive", sinkId: { type: "none" } } as AudioContextOptions);
    const wasmBinary = await loadRnnoise({ url: wasm.default, simdUrl: simd.default });
    check();
    await ctx.audioWorklet.addModule(worklet.default);
    check();
    const node = this.node = new RnnoiseWorkletNode(ctx, { maxChannels: 1, wasmBinary });
    node.onprocessorerror = () => this.fail("processorerror");

    const dest = this.dest = ctx.createMediaStreamDestination();
    this.processedTrack = dest.stream.getAudioTracks()[0];
    try {
      await ctx.audioWorklet.addModule(GATE_URL);
      check();
      const gate = this.tail = new AudioWorkletNode(ctx, "pg-noise-gate", { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], processorOptions: GATE_OPTIONS });
      gate.onprocessorerror = () => this.fail("gate_processorerror");
      this.stage = "gate";
    } catch {
      check();
      // При недоступном модуле затвора остаётся RNNoise с компенсацией громкости.
      const gain = this.tail = ctx.createGain();
      gain.gain.value = Math.pow(10, FALLBACK_GAIN_DB / 20);
      this.stage = "gain";
    }
    node.connect(this.tail);
    this.tail.connect(dest);
  }
}
