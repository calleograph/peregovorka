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
