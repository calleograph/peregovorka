import { describe, expect, it } from "vitest";
import { callRoomPath, isRinging, type RoomCall } from "./roomCalls";

describe("приглашение в активную встречу", () => {
  const origin = "https://meet.example.org";
  it("сохраняет точную встречу при входе через публичный адрес комнаты", () => {
    const path = callRoomPath(origin + "/rooms/desk", "meeting-1", origin);
    expect(path).toBe("/rooms/desk?meeting_id=meeting-1&as=speaker");
    expect(() => callRoomPath("https://other.example.org/rooms/desk", "meeting-1", origin)).toThrow();
    expect(() => callRoomPath("/admin", "meeting-1", origin)).toThrow();
  });
  it("закрывает вызов на границе срока и после ответа с другого устройства", () => {
    const expires_at = "2026-01-01T10:00:00Z";
    const call = { status: "pending", expires_at } as RoomCall;
    expect(isRinging(call, Date.parse(expires_at) - 1)).toBe(true);
    expect(isRinging(call, Date.parse(expires_at))).toBe(false);
    expect(isRinging({ ...call, status: "declined" }, 0)).toBe(false);
  });
});
