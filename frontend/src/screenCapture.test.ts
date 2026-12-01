import { Track, type LocalParticipant, type LocalTrack } from "livekit-client";
import { expect, it, vi } from "vitest";
import { ScreenCapture } from "./screenCapture";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function fixture(displaySurface?: string) {
  const track = (source: Track.Source) => {
    const raw = Object.assign(new EventTarget(), { readyState: "live", getSettings: () => ({ displaySurface }) });
    return { source, mediaStreamTrack: raw, stop: vi.fn(() => { raw.readyState = "ended"; }) } as unknown as LocalTrack;
  };
  const video = track(Track.Source.ScreenShare), audio = track(Track.Source.ScreenShareAudio);
  const createScreenTracks = vi.fn(async () => [video, audio]);
  const publishTrack = vi.fn(async (_track: LocalTrack) => {});
  const unpublishTrack = vi.fn(async (_track: LocalTrack) => {});
  const owner = { createScreenTracks, publishTrack, unpublishTrack } as unknown as LocalParticipant;
  return { video, audio, createScreenTracks, publishTrack, unpublishTrack, owner };
}

it.each([
  ["browser", false, false, false],
  ["browser", true, false, true],
  ["monitor", true, false, false],
  ["window", true, false, false],
  [undefined, true, false, false],
  ["monitor", true, true, true],
  ["monitor", false, true, false],
] as const)("surface=%s audio=%s native=%s publishes audio=%s", async (surface, requested, desktop, allowed) => {
  const { video, audio, owner, publishTrack, unpublishTrack } = fixture(surface);
  const capture = new ScreenCapture();
  expect(await capture.start(owner, { audio: requested }, {}, desktop)).toBe(true);
  expect(publishTrack.mock.calls.map(([t]) => t)).toEqual(allowed ? [video, audio] : [video]);
  expect(audio.mediaStreamTrack.readyState).toBe(allowed ? "live" : "ended");
  await capture.stop();
  expect(audio.mediaStreamTrack.readyState).toBe("ended");
  expect(video.mediaStreamTrack.readyState).toBe("ended");
  expect(unpublishTrack.mock.calls.map(([t]) => t)).toEqual(allowed ? [video, audio] : [video]);
});

it("discards the result of a picker closed by leaving the room, even after the next share starts", async () => {
  const old = fixture("browser"), next = fixture("browser");
  const capture = new ScreenCapture();
  const picker = deferred<LocalTrack[]>();
  old.createScreenTracks.mockReturnValue(picker.promise);
  const pending = capture.start(old.owner, { audio: true }, {}, false);
  await capture.stop();
  await capture.start(next.owner, { audio: true }, {}, false);
  picker.resolve([old.video, old.audio]);
  expect(await pending).toBe(false);
  expect(old.publishTrack).not.toHaveBeenCalled();
  expect(old.audio.mediaStreamTrack.readyState).toBe("ended");
  expect(capture.owns(next.audio)).toBe(true);
});

it("stops both captured tracks during a pending audio publication and unpublishes the late result", async () => {
  const old = fixture("browser"), next = fixture("browser");
  const capture = new ScreenCapture();
  const late = deferred<void>();
  old.publishTrack.mockImplementation(async (t) => { if (t === old.audio) await late.promise; });
  const pending = capture.start(old.owner, { audio: true }, {}, false);
  await vi.waitFor(() => expect(old.publishTrack).toHaveBeenCalledTimes(2));
  old.video.mediaStreamTrack.dispatchEvent(new Event("ended"));
  expect(old.audio.mediaStreamTrack.readyState).toBe("ended");
  expect(old.unpublishTrack).toHaveBeenCalledWith(old.video);
  await capture.start(next.owner, { audio: true }, {}, false);
  late.resolve();
  expect(await pending).toBe(false);
  expect(old.unpublishTrack).toHaveBeenCalledWith(old.audio);
  expect(next.audio.mediaStreamTrack.readyState).toBe("live");
});

it("cleans up a partially published capture on an audio publication error or video removal", async () => {
  const { owner, video, audio, publishTrack, unpublishTrack } = fixture("browser");
  const capture = new ScreenCapture();
  publishTrack.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("publish failed"));
  await expect(capture.start(owner, { audio: true }, {}, false)).rejects.toThrow("publish failed");
  expect(unpublishTrack).toHaveBeenCalledWith(video);
  expect(audio.mediaStreamTrack.readyState).toBe("ended");
  const next = fixture("browser");
  await capture.start(next.owner, { audio: true }, {}, false);
  capture.unpublished(next.video);
  expect(next.unpublishTrack).toHaveBeenCalledWith(next.audio);
  expect(next.audio.mediaStreamTrack.readyState).toBe("ended");
});
