import { describe, expect, it, vi } from "vitest";
import type { Room, UpcomingMeeting } from "./api";
import { readPins, roomDirectory, type RoomFilter } from "./roomDirectory";

const active = { id: "session", started_at: "2026-10-12T10:00:00Z", participants: 2 };
const rooms: Room[] = ["Северная", "Зал совещаний", "Малая"].map((name, i) => ({
  id: String(i), slug: String(i), name, description: i === 1 ? "Первый этаж" : null, max_participants: 8,
  has_password: false, transcription_enabled: false, record_audio: false, camera_allowed: true,
  screen_share_allowed: true, active_meeting: i ? active : null, live: i === 1,
}));
const agenda: UpcomingMeeting[] = ["Планёрка", "Совет", "Обзор"].map((name, i) => ({
  id: "m" + i, slug: "m" + i, name, kind: "scheduled", start: active.started_at, end: null, opens_at: null,
  recurring: false, organizer: "Отдел разработки", cancelled: false, live: i ? active : null, last_ended_at: null,
  invitees: { count: 0, names: [], can_list: false }, mine: i !== 2, can_join: true, can_manage: false,
  has_password: false, url: "/m/" + i, guest_token: null, sync: null,
}));

describe("Встречи и комнаты на главной", () => {
  it.each([true, false])("одна область поиска для счётчиков и выдачи, только свои = %s", mineOnly => {
    const expected = { all: mineOnly ? 5 : 6, permanent: 3, upcoming: mineOnly ? 2 : 3, live: mineOnly ? 3 : 4, free: 1, onair: 1 };
    for (const filter of Object.keys(expected) as RoomFilter[]) {
      const result = roomDirectory(rooms, agenda, mineOnly, "", filter, new Set());
      expect(result.counts).toEqual(expected);
      expect(result.shown.length + result.meetings.length).toBe(expected[filter]);
      if (mineOnly) expect(result.meetings.every(m => m.mine)).toBe(true);
    }
  });

  it("слова могут быть в разных полях, в любом регистре и порядке", () => {
    const find = (q: string) => roomDirectory(rooms, agenda, true, q, "all", new Set());
    expect(find("  ЭТАЖ   зал ").shown).toEqual([rooms[1]]);
    expect(find("разраб планЕрка").meetings).toEqual([agenda[0]]);
    expect(find("обзор").counts.all).toBe(0);
    expect(find("сов").counts.all).toBe(2);
  });

  it("закрепление сохраняет порядок сервера в группах, не расширяет доступ и не меняет исходный список", () => {
    const pins = new Set(["2", "утраченный доступ", "1"]);
    expect(roomDirectory(rooms, [], false, "", "all", pins).shown.map(r => r.id)).toEqual(["1", "2", "0"]);
    expect(roomDirectory(rooms, [], false, "", "free", pins).shown.map(r => r.id)).toEqual(["0"]);
    expect(rooms.map(r => r.id)).toEqual(["0", "1", "2"]);
  });

  it("испорченные или недоступные настройки браузера не прерывают загрузку", () => {
    try {
      const getItem = vi.fn().mockReturnValueOnce('["1", "1", 2, null]').mockReturnValueOnce("{").mockImplementation(() => { throw new Error(); });
      vi.stubGlobal("localStorage", { getItem });
      expect([...readPins("a")]).toEqual(["1"]);
      expect(readPins("b").size).toBe(0);
      expect(readPins("c").size).toBe(0);
    } finally { vi.unstubAllGlobals(); }
  });
});
