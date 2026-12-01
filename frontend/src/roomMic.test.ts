import { expect, it, vi } from "vitest";
import { publishPreparedMic, RoomMicOperations } from "./roomMic";

it("serializes starting capture and concurrent manual enable for the same room", async () => {
  const room = {};
  const operations = new RoomMicOperations();
  const track = { stop: vi.fn() };
  let finishCapture!: (value: typeof track) => void;
  const capture = new Promise<typeof track>((resolve) => { finishCapture = resolve; });
  const unpublish = vi.fn(async () => undefined);
  let published = false;
  const publish = vi.fn(async () => { published = true; });

  const startup = operations.run(room, () => publishPreparedMic(capture, () => true, publish, unpublish));
  const manual = operations.run(room, async () => {
    if (!published) await publish();
  });
  await operations.run({}, async () => expect(publish).not.toHaveBeenCalled());
  finishCapture(track);
  await Promise.all([startup, manual]);
  expect(publish).toHaveBeenCalledTimes(1);
  expect(track.stop).not.toHaveBeenCalled();
});

it("releases capture after rejection and skips an obsolete publication", async () => {
  const track = { stop: vi.fn() };
  const unpublish = vi.fn(async () => undefined);
  const publish = vi.fn(async () => { throw new Error("denied"); });
  await expect(publishPreparedMic(Promise.resolve(track), () => true, publish, unpublish)).rejects.toThrow("denied");
  expect(track.stop).toHaveBeenCalledOnce();
  expect(unpublish).not.toHaveBeenCalled();

  publish.mockClear();
  track.stop.mockClear();
  await publishPreparedMic(Promise.resolve(track), () => false, publish, unpublish);
  expect(publish).not.toHaveBeenCalled();
  expect(track.stop).toHaveBeenCalledOnce();
});

it("stops and unpublishes a track if intent changes during publication", async () => {
  const track = { stop: vi.fn() };
  let wanted = true;
  const unpublish = vi.fn(async () => undefined);
  await publishPreparedMic(Promise.resolve(track), () => wanted, async () => { wanted = false; }, unpublish);
  expect(track.stop).toHaveBeenCalledOnce();
  expect(unpublish).toHaveBeenCalledWith(track);
});
