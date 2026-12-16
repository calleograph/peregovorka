import { describe, expect, it } from "vitest";
import { SpeechRun, SPEECH_LEVEL } from "./mutedSpeech";

const feed = (run: SpeechRun, values: number[]) => values.map((v) => run.push(v));

describe("речь при выключенном микрофоне", () => {
  it("фраза 1,5 с — подсказка один раз; дальше счёт заново", () => {
    const r = feed(new SpeechRun(), Array(30).fill(0.3));
    expect(r.filter(Boolean).length).toBe(2);
    expect(r.indexOf(true)).toBe(14);
  });
  it("тишина, фон и короткие щелчки клавиатуры — без подсказки", () => {
    expect(feed(new SpeechRun(), Array(50).fill(SPEECH_LEVEL / 3)).some(Boolean)).toBe(false);
    const clicks = Array.from({ length: 50 }, (_, i) => (i % 4 === 0 ? 0.5 : 0.01));
    expect(feed(new SpeechRun(), clicks).some(Boolean)).toBe(false);
  });
  it("речь с паузами между словами — подсказка", () => {
    const words = Array.from({ length: 15 }, (_, i) => (i % 3 === 2 ? 0.02 : 0.25));
    expect(feed(new SpeechRun(), words).at(-1)).toBe(true);
  });
});
