import { Track, type RemoteTrack, type RemoteTrackPublication } from "livekit-client";
import { afterEach, expect, it, vi } from "vitest";
import { RemotePlayback } from "./remotePlayback";

function setup() {
  const elements = new Set<Audio>();
  class Audio extends EventTarget {
    muted = false;
    dataset: Record<string, string> = {};
    remove() { elements.delete(this); }
  }
  vi.stubGlobal("document", { createElement: () => new Audio() });
  const root = { appendChild: (element: Audio) => elements.add(element) };
  const makeTrack = () => ({ kind: Track.Kind.Audio, attach: vi.fn(), detach: vi.fn() }) as unknown as RemoteTrack;
  const first = makeTrack(), next = makeTrack();
  const pub = { trackSid: "TR_test", track: first };
  const muted = new Set<string>();
  const playback = new RemotePlayback(() => root as unknown as HTMLElement, (id) => muted.has(id));
  const subscribe = (track: RemoteTrack) => playback.subscribe(track, pub as RemoteTrackPublication, "participant");
  return { elements, first, next, pub, muted, playback, subscribe };
}
afterEach(() => vi.unstubAllGlobals());

it("keeps a single current SID through repeated and buffered subscribe/unsubscribe events", () => {
  const { elements, first, next, pub, playback, subscribe } = setup();
  subscribe(first);
  const old = [...elements][0];
  subscribe(first);
  expect(first.attach).toHaveBeenCalledTimes(1);
  pub.track = next;
  subscribe(next);
  subscribe(first); // buffered earlier subscribe after reconnect
  playback.unsubscribe(pub.trackSid, first); // stale unsubscribe after replacement
  expect(elements.size).toBe(1);
  expect(elements.has(old)).toBe(false);
  expect(next.attach).toHaveBeenCalledTimes(1);
  playback.unsubscribe(pub.trackSid, next); // SDK can already have detached the element
  expect(elements.size).toBe(0);
  old.muted = false;
  old.dispatchEvent(new Event("playing"));
  expect(old.muted).toBe(false);
});

it("restores local mute immediately when SDK startAudio unmutes an already playing element, also after failure", async () => {
  const { elements, first, muted, playback, subscribe } = setup();
  muted.add("participant");
  subscribe(first);
  const current = [...elements][0];
  expect(current.muted).toBe(true);
  let reject!: () => void;
  const start = playback.start({ startAudio: () => {
    current.muted = false;
    return new Promise<void>((_, fail) => { reject = () => fail(new Error("blocked")); });
  } });
  expect(current.muted).toBe(true);
  current.muted = false;
  reject();
  await expect(start).rejects.toThrow("blocked");
  expect(current.muted).toBe(true);
  current.muted = false; // e.g. SDK's own iOS foreground resume
  current.dispatchEvent(new Event("volumechange"));
  expect(current.muted).toBe(true);
  playback.clear();
  current.muted = false;
  current.dispatchEvent(new Event("volumechange"));
  expect(current.muted).toBe(false);
});
