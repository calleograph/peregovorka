import { test } from "node:test";
import assert from "node:assert/strict";
import { diagnoseMic } from "../src/common/media";
import { osText } from "../src/common/osText";

const base = { osAccess: "unknown", securityProducts: [], micCount: 1, selectedMissing: false };
const mac = (name: string, message = "", extra = {}) => diagnoseMic({ platform: "darwin", error: { name, message }, ...base, ...extra } as Parameters<typeof diagnoseMic>[0]);

test("macOS: тексты интерфейса — macOS и строка меню, без Windows и трея", () => {
  const t = osText("darwin");
  assert.equal(t.product, "Peregovorka для macOS");
  assert.equal(t.trayInto, "в строку меню");
  for (const v of Object.values(t)) assert.ok(!/Windows|DPAPI|трей|трее/.test(v), v);
  assert.equal(osText("win32").trayInto, "в трей");
  assert.equal(osText("linux").trayInto, "в трей");
});

test("macOS: микрофон запрещён — где включить, кнопка настроек конфиденциальности, перезапуск", () => {
  const p = mac("NotAllowedError");
  assert.equal(p.cause, "denied");
  assert.ok(p.steps.some((s) => s.includes("Конфиденциальность и безопасность → Микрофон")));
  assert.deepEqual(p.actions, ["open_privacy_mic", "retry"]);
});

test("macOS: нет микрофона и сбой запуска — слова macOS, без Windows, ALSA и звукового сервера", () => {
  const none = mac("NotFoundError", "", { micCount: 0 });
  assert.equal(none.title, "macOS не видит ни одного микрофона");
  const start = mac("NotReadableError", "Could not start audio source");
  assert.equal(start.title, "Микрофон не удалось открыть");
  for (const p of [none, start, mac("NotAllowedError")]) {
    const all = [p.title, p.text, ...p.steps].join(" ");
    assert.ok(!/Windows|ALSA|pipewire|звуковой сервер/i.test(all), all);
    assert.ok(all.includes("Системные настройки"), all);
  }
});

test("Linux: тексты диагностики микрофона прежние", () => {
  const p = diagnoseMic({ platform: "linux", error: { name: "NotFoundError", message: "" }, ...base, micCount: 0 } as Parameters<typeof diagnoseMic>[0]);
  assert.equal(p.title, "Система не видит ни одного микрофона");
  assert.equal(p.text, "Микрофон не подключён, выключен в звуковом сервере или для звуковой карты нет драйвера.");
  assert.deepEqual(p.actions, ["retry"]);
});

test("macOS: агент автозапуска — «свёрнутым» с --hidden, путь экранирован, «не запускать» удаляет", async () => {
  const { launchAgentPlist } = await import("../src/common/linux");
  const p = launchAgentPlist("tray", "/Applications/R&D/Peregovorka.app/Contents/MacOS/Peregovorka", "org.peregovorka.desktop")!;
  assert.match(p, /<string>\/Applications\/R&amp;D\/Peregovorka\.app\/Contents\/MacOS\/Peregovorka<\/string>\n {4}<string>--hidden<\/string>/);
  assert.match(p, /<key>RunAtLoad<\/key>\n {2}<true\/>/);
  assert.ok(!launchAgentPlist("window", "/x", "l")!.includes("--hidden"));
  assert.equal(launchAgentPlist("off", "/x", "l"), null);
});
