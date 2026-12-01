import type { LocalAudioTrack } from "livekit-client";

type CaptureProcessing = { echoCancellation: boolean; autoGainControl: boolean; noiseSuppression: boolean };

/** Some browsers accept constraints on a running source but only apply them on a new capture. */
export async function applyMicCapture(
  track: Pick<LocalAudioTrack, "getSourceTrackSettings" | "applyConstraints" | "restartTrack">,
  processing: CaptureProcessing, deviceId: string | undefined, current: () => boolean,
): Promise<void> {
  const keys = ["echoCancellation", "autoGainControl", "noiseSuppression"] as const;
  const matches = (settings: MediaTrackSettings, ignoreUnsupported = false) => keys.every((key) => (
    settings[key] === undefined ? ignoreUnsupported : Boolean(settings[key]) === processing[key]
  ));
  const initial = track.getSourceTrackSettings();
  if (!current() || matches(initial)) return;
  try {
    await track.applyConstraints(processing);
  } catch (e) {
    if (!(e instanceof Error) || e.name !== "OverconstrainedError") throw e;
  }
  if (!current() || matches(track.getSourceTrackSettings(), true)) return;
  const device = deviceId ?? initial.deviceId;
  await track.restartTrack({ ...processing, ...(device ? { deviceId: { exact: device } } : {}) });
  if (current() && !matches(track.getSourceTrackSettings(), true)) {
    throw new Error("Браузер не применил выбранные настройки микрофона.");
  }
}

/** Serializes capture, device and processor changes for each LiveKit room. */
export class RoomMicOperations {
  private readonly pending = new WeakMap<object, Promise<void>>();

  run<T>(room: object, operation: () => Promise<T>): Promise<T> {
    const result = (this.pending.get(room) ?? Promise.resolve()).then(operation);
    this.pending.set(room, result.then(() => undefined, () => undefined));
    return result;
  }
}

/** A track prepared before connect is ours until LiveKit has successfully published it. */
export async function publishPreparedMic<T extends { stop(): void }>(
  prepared: Promise<T | Error>,
  wanted: () => boolean,
  publish: (track: T) => Promise<void>,
  unpublish: (track: T) => Promise<void>,
): Promise<void> {
  const track = await prepared;
  if (track instanceof Error) {
    if (wanted()) throw track;
    return;
  }
  let published = false;
  try {
    if (!wanted()) return;
    await publish(track);
    published = true;
  } finally {
    if (!published || !wanted()) {
      track.stop();
      if (published) await unpublish(track);
    }
  }
}
