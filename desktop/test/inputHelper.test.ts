// Настоящий ввод: помощник запускается и двигает указатель, а затем сам сообщает, где тот оказался (команда Q).
// Windows — в CI (windows-2025, интерактивный сеанс раннера); Linux — при доступном X-сервере (Xvfb). Иначе тест пропускается.
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { helperCommand, inputOs } from "../src/main/inputHelper";

const os = inputOs(process.platform, process.env);
const skip = !os ? "нет Windows или X-сервера" : os === "x11" && !existsSync("/usr/bin/python3") ? "нет python3" : false;

test("помощник ввода: указатель встаёт в заданную точку", { skip, timeout: 60_000 }, async () => {
  const { exe, args } = helperCommand(os!);
  const p = spawn(exe, args, { windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
  let out = "", err = "";
  p.stdout.on("data", (d: Buffer) => { out += d.toString(); });
  p.stderr.on("data", (d: Buffer) => { err += d.toString(); });
  const answer = (n: number) => new Promise<string>((res, rej) => {
    const t0 = Date.now();
    const poll = () => { const l = out.split(/\r?\n/).filter((x) => x.startsWith("P ")); if (l.length >= n) res(l[n - 1]); else if (Date.now() - t0 > 45_000 || p.exitCode !== null) rej(new Error(`нет ответа помощника: ${err.slice(-400)}`)); else setTimeout(poll, 50); };
    poll();
  });
  try {
    p.stdin.write("M 123 45\nQ\n");
    assert.equal(await answer(1), "P 123 45");
    // колесо, нажатие кнопки и клавиши, текст: помощник не падает и продолжает отвечать
    p.stdin.write(`W -120 0\nB 0 1\nB 0 0\nK ${os === "x11" ? "50 0" : "160 0"} 1\nK ${os === "x11" ? "50 0" : "160 0"} 0\nT ${Buffer.from("Да").toString("base64")}\nM 200 160\nQ\n`);
    assert.equal(await answer(2), "P 200 160");
  } finally {
    p.stdin.end();
    setTimeout(() => { if (p.exitCode === null) p.kill(); }, 3000).unref();
  }
});
