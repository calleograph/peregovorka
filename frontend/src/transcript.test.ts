import { describe, expect, it } from "vitest";
import type { Segment } from "./api";
import { mergeSegment, renderProtocol } from "./transcript";

const seg = (uid: string, id: number, at: string, name: string, text: string): Segment => ({
  id, uid, meeting_id: "m", user_id: null, display_name: name, identity: "u-x",
  started_at: at, ended_at: at, text, language: "ru",
});

describe("transcript", () => {
  it("ignores duplicates by uid (WS + загрузка истории)", () => {
    const a = seg("1", 1, "2026-01-01T10:00:00Z", "Алиса", "привет");
    expect(mergeSegment(mergeSegment([], a), a)).toHaveLength(1);
  });

  it("keeps parallel replies of different speakers as separate ordered entries", () => {
    let list: Segment[] = [];
    list = mergeSegment(list, seg("2", 2, "2026-01-01T10:00:02Z", "Боб", "второй"));
    list = mergeSegment(list, seg("1", 1, "2026-01-01T10:00:01Z", "Алиса", "первый"));
    expect(list.map((s) => s.display_name)).toEqual(["Алиса", "Боб"]);
  });

  it("renders protocol with participants header", () => {
    const text = renderProtocol("Переговорка 1", "2026-01-01T10:00:00Z", ["Алиса", "Боб"],
      [seg("1", 1, "2026-01-01T10:00:01Z", "Алиса", "добрый день")]);
    expect(text).toContain("Участвовали: Алиса, Боб");
    expect(text).toContain("Алиса: добрый день");
  });
});

describe("стенограмма длинной встречи", () => {
  it("догружает все страницы после 2000 реплик и продолжает с последнего id", async () => {
    const { fetchTranscript } = await import("./transcript");
    const rows = Array.from({ length: 4500 }, (_, i) => ({ id: i + 1 }));
    const asked: number[] = [];
    const page = async (after: number) => {
      asked.push(after);
      const segs = rows.filter((r) => r.id > after).slice(0, 2000);
      return { segments: segs as never[], has_more: segs.length === 2000 && segs[segs.length - 1].id < rows.length };
    };
    const t = await fetchTranscript(page);
    expect(t.segments).toHaveLength(4500);
    expect(t.lastId).toBe(4500);
    expect(asked).toEqual([0, 2000, 4000]);
    expect((await fetchTranscript(page, t.lastId)).segments).toHaveLength(0);
  });

  it("пакетное слияние не дублирует и упорядочивает по времени", async () => {
    const { mergeSegments } = await import("./transcript");
    const s = (uid: string, id: number, t: string) => ({ uid, id, started_at: t }) as never;
    const out = mergeSegments([s("b", 2, "2026-01-01T10:00:02Z")], [s("a", 1, "2026-01-01T10:00:01Z"), s("b", 2, "2026-01-01T10:00:02Z"), s("a", 1, "2026-01-01T10:00:01Z")]);
    expect(out.map((x: { uid: string }) => x.uid)).toEqual(["a", "b"]);
  });
});
