import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { blocks } from "../src/common/notesMd";

const MD = "**Коллега может управлять.** Ответ **Да** передаёт мышь.\nВторая строка `python3`.\n\n### Исправления\n\n- пункт [страница](https://example.org/x) и **жирный**\n  продолжение\n- второй\n";

test("заметки к выпуску: абзацы, заголовок, список, жирный, код, ссылка текстом — без звёздочек и обратных кавычек", () => {
  const b = blocks(MD);
  assert.deepEqual(b.map((x) => x.t), ["p", "h", "ul"]);
  assert.deepEqual(b[0], { t: "p", c: [{ t: "b", s: "Коллега может управлять." }, { t: "text", s: " Ответ " }, { t: "b", s: "Да" }, { t: "text", s: " передаёт мышь. Вторая строка " }, { t: "code", s: "python3" }, { t: "text", s: "." }] });
  assert.equal(b[2].t === "ul" && b[2].items.length, 2);
  const flat = JSON.stringify(b);
  for (const junk of ["**", "`", "](", "###", "- "]) assert.ok(!flat.includes(junk), junk);
  assert.ok(flat.includes("продолжение"));
});

test("лента обновлений: notes — простой текст для старых версий, notesMd — исходный Markdown", () => {
  const d = mkdtempSync(join(tmpdir(), "pg-notes-"));
  writeFileSync(join(d, "n.md"), MD); writeFileSync(join(d, "s.exe"), "x");
  const m = JSON.parse(execFileSync(process.execPath, ["scripts/update-manifest.mjs", "make", "1.2.3", join(d, "s.exe"), "https://example.org/s.exe", join(d, "n.md")], { encoding: "utf8" }));
  assert.equal(m.notesMd, MD);
  for (const junk of ["**", "`", "](", "###"]) assert.ok(!m.notes.includes(junk), junk);
  assert.match(m.notes, /^Коллега может управлять\. Ответ Да/);
  assert.match(m.notes, /• пункт страница и жирный/);
});
