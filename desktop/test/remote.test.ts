import { test } from "node:test";
import assert from "node:assert/strict";
import { Held, RateLimit, helperLines, matchDisplay, parseRcEvent, vkOf } from "../src/common/remoteInput";

test("управление экраном: события от страницы проверяются заново", () => {
  assert.deepEqual(parseRcEvent({ t: "m", x: 0.25, y: 1, extra: "x" }), { t: "m", x: 0.25, y: 1 });
  assert.deepEqual(parseRcEvent({ t: "k", c: "ControlLeft", d: true }), { t: "k", c: "ControlLeft", d: true });
  for (const bad of [null, "M 1 1", { t: "m", x: -0.1, y: 0 }, { t: "m", x: NaN, y: 0 }, { t: "b", b: 5, d: true, x: 0, y: 0 }, { t: "k", c: "Power", d: true },
    { t: "k", c: "constructor", d: true }, { t: "w", dx: 1.5, dy: 0 }, { t: "w", dx: 0, dy: 1e6 }, { t: "x" }])
    assert.equal(parseRcEvent(bad), null, JSON.stringify(bad));
});

test("управление экраном: клавиши по физическому коду → виртуальные клавиши Windows", () => {
  assert.deepEqual(vkOf("KeyA"), [0x41, false]);
  assert.deepEqual(vkOf("Digit7"), [0x37, false]);
  assert.deepEqual(vkOf("F12"), [0x7b, false]);
  assert.deepEqual(vkOf("Numpad5"), [0x65, false]);
  assert.deepEqual(vkOf("ArrowLeft"), [0x25, true]);
  assert.deepEqual(vkOf("NumpadEnter"), [0x0d, true]);
  assert.equal(vkOf("F25"), null);
  assert.equal(vkOf("toString"), null);
});

test("управление экраном: команды помощника и отпускание нажатого при завершении", () => {
  const px = (x: number, y: number) => ({ x: 1920 + x * 2560, y: y * 1440 });              // второй экран справа
  assert.deepEqual(helperLines({ t: "b", b: 2, d: true, x: 0.5, y: 0.5 }, px), ["M 3200 720", "B 2 1"]);
  assert.deepEqual(helperLines({ t: "w", dx: 0, dy: -120 }, px), ["W -120 0"]);
  assert.deepEqual(helperLines({ t: "k", c: "Delete", d: false }, px), ["K 46 1 0"]);
  const held = new Held();
  held.track({ t: "k", c: "ControlLeft", d: true });
  held.track({ t: "b", b: 0, d: true, x: 0, y: 0 });
  held.track({ t: "k", c: "KeyC", d: true });
  held.track({ t: "k", c: "KeyC", d: false });
  assert.deepEqual(held.release().sort(), ["B 0 0", "K 162 0 0"]);
  assert.deepEqual(held.release(), []);
});

test("управление экраном: ограничение частоты событий", () => {
  const r = new RateLimit(3);
  assert.deepEqual([r.ok(1000), r.ok(1100), r.ok(1200), r.ok(1300)], [true, true, true, false]);
  assert.equal(r.ok(2100), true);
});

test("управление экраном: X11 — коды клавиш evdev + 8 для всех клавиш, которые принимает Windows", () => {
  const codes = ["KeyA", "KeyQ", "KeyP", "KeyL", "KeyZ", "KeyM", "Digit0", "Digit1", "Digit9", "F1", "F10", "F11", "F12", "F13", "F24", "Numpad0", "Numpad5",
    "Enter", "Escape", "Backspace", "Tab", "Space", "ShiftLeft", "ControlRight", "AltRight", "MetaLeft", "ArrowUp", "ArrowLeft", "Delete", "Home", "PageDown",
    "Semicolon", "Quote", "Backquote", "Slash", "IntlBackslash", "NumpadEnter", "NumpadDivide", "NumLock", "ScrollLock", "Pause", "PrintScreen", "ContextMenu", "CapsLock"];
  const x = (c: string) => helperLines({ t: "k", c, d: true }, () => ({ x: 0, y: 0 }), "x11")[0];
  for (const c of codes) assert.match(x(c), /^K \d+ 0 1$/, c);
  // проверочные значения: xmodmap -pke в Ubuntu (a=38, q=24, z=52, 1=10, 0=19, Return=36, Escape=9, F1=67, F11=95, Up=111, Super_L=133)
  const want: Record<string, number> = { KeyA: 38, KeyQ: 24, KeyZ: 52, KeyM: 58, Digit1: 10, Digit0: 19, Enter: 36, Escape: 9, F1: 67, F10: 76, F11: 95, F12: 96, ArrowUp: 111, MetaLeft: 133 };
  for (const [c, kc] of Object.entries(want)) assert.equal(x(c), `K ${kc} 0 1`, c);
});

test("управление экраном: текст — base64 UTF-8, без управляющих символов", () => {
  assert.deepEqual(parseRcEvent({ t: "t", s: "Привет, мир!" }), { t: "t", s: "Привет, мир!" });
  for (const bad of [{ t: "t", s: "" }, { t: "t", s: "a\nb" }, { t: "t", s: "x".repeat(201) }, { t: "t", s: 5 }]) assert.equal(parseRcEvent(bad), null, JSON.stringify(bad));
  assert.deepEqual(helperLines({ t: "t", s: "Да" }, () => ({ x: 0, y: 0 })), [`T ${Buffer.from("Да").toString("base64")}`]);
});

test("управление экраном: показанный монитор находится и при нескольких мониторах, даже без совпадения display_id", () => {
  const laptop = { id: 2779098405, size: { width: 1536, height: 960 } };      // 16:10
  const wide = { id: 4128464, size: { width: 1920, height: 1080 } };          // 16:9
  const twin = { id: 77, size: { width: 1920, height: 1080 } };
  assert.equal(matchDisplay({ displayId: "", index: 0, aspect: null }, [wide])?.by, "single");
  assert.deepEqual(matchDisplay({ displayId: "4128464", index: 0, aspect: 1.6 }, [laptop, wide]), { display: wide, by: "id" });
  assert.deepEqual(matchDisplay({ displayId: "", index: 0, aspect: 320 / 180 }, [laptop, wide]), { display: wide, by: "aspect" });
  assert.deepEqual(matchDisplay({ displayId: "999", index: 1, aspect: 1.6 }, [wide, laptop]), { display: laptop, by: "aspect" });
  assert.deepEqual(matchDisplay({ displayId: "", index: 1, aspect: 320 / 180 }, [wide, twin]), { display: twin, by: "order" });
  assert.equal(matchDisplay({ displayId: "", index: 5, aspect: null }, [wide, twin]), null);
});
