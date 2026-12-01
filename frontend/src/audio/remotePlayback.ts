import { Track, type RemoteTrack, type RemoteTrackPublication, type Room } from "livekit-client";

/** LiveKit buffers subscribe during reconnect, but delivers unsubscribe immediately. */
export class RemotePlayback {
  private entries = new Map<string, { track: RemoteTrack; element: HTMLMediaElement; mute: () => void }>();

  constructor(private root: () => HTMLElement | null, private silenced: (identity: string) => boolean) {}

  subscribe(track: RemoteTrack, publication: RemoteTrackPublication, identity: string): void {
    const root = this.root();
    if (!root || track.kind !== Track.Kind.Audio || publication.track !== track) return;
    const sid = publication.trackSid;
    const old = this.entries.get(sid);
    if (old?.track === track) return;
    if (old) this.unsubscribe(sid, old.track);

    // Keep ownership even when the SDK detaches its elements before announcing unsubscribe.
    const element = document.createElement("audio");
    element.dataset.identity = identity;
    const mute = () => {
      const silenced = this.silenced(identity);
      if (element.muted !== silenced) element.muted = silenced;
    };
    track.attach(element);
    mute();
    element.addEventListener("playing", mute);
    element.addEventListener("volumechange", mute);
    this.entries.set(sid, { track, element, mute });
    root.appendChild(element);
  }

  unsubscribe(sid: string, track: RemoteTrack): void {
    const entry = this.entries.get(sid);
    if (!entry || entry.track !== track) return;
    this.entries.delete(sid);
    entry.element.removeEventListener("playing", entry.mute);
    entry.element.removeEventListener("volumechange", entry.mute);
    entry.element.muted = true;
    track.detach(entry.element);
    entry.element.remove();
  }

  clear(): void {
    for (const [sid, { track }] of this.entries) this.unsubscribe(sid, track);
  }

  private restoreMute(): void {
    for (const entry of this.entries.values()) entry.mute();
  }

  async start(room: Pick<Room, "startAudio">): Promise<void> {
    try {
      const playing = room.startAudio();
      // 2.23.0 unmutes every attached element synchronously, including ones already playing.
      this.restoreMute();
      await playing;
    } finally { this.restoreMute(); }
  }
}
