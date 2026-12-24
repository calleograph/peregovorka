import { describe, expect, it } from "vitest";
// @ts-expect-error модуль на JavaScript, типы не нужны
import { CrystalsEngine as E } from "./engine.js";

/** Партия случайными ходами: после каждого хода поле обязано быть целым (без дыр, двойников и оставшихся совпадений). */
function play(level: number, seed: number, custom?: unknown) {
  const g = E.createGame(level, seed, {}, custom), rng = E.makeRng(seed);
  E.checkBoard(g);
  let moves = 0;
  while (!g.won && !g.lost && moves < 60) {
    const all = E.findMoves(g);
    expect(all.length, `уровень ${level}: нет ходов`).toBeGreaterThan(0);
    const [a, b] = all[rng.int(all.length)];
    E.trySwap(g, a, b);
    E.checkBoard(g);
    moves++;
  }
  return g.score as number;
}

describe("движок мини-игры", () => {
  it("все авторские уровни и несколько бесконечных проходятся случайными ходами без повреждения поля", () => {
    for (let level = 1; level <= E.LEVELS.length + 7; level++) play(level, 1000 + level);
  });
  it("одно зерно — одна и та же партия; испытание дня строится по дате", () => {
    expect(play(5, 42)).toBe(play(5, 42));
    play(0, 20261224, E.dailyLevel(20261224));
  });
});
