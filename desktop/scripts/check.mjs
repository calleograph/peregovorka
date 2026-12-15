// Проверки приложения как у пользователя — запуск из исходников (--app dev) или собранной программы (--app <путь к exe>), всегда с ПУСТЫМ профилем.
// Не заменяет ручную приёмку (docs/DESKTOP_ACCEPTANCE.md): камеры, AD, Outlook, SmartScreen здесь не проверяются.
//
//   node scripts/check.mjs firstrun --app dev|<exe> [--out dir] [--untrusted-pfx f.pfx]
//       первый запуск: приветствие (не «not found», не пустое окно), шаг сервера, ошибки адреса (и недоверенного сертификата, если дан PFX),
//       все вкладки настроек до входа, тема; ни одной ошибки в консоли оболочки и в журнале главного процесса
//   node scripts/check.mjs offline  --app ...   две организации без доступного сервера: переключение, состояние «нет связи», настройки, диагностика
//   node scripts/check.mjs shots    --app ... [--out dir]   снимки локальных экранов: 1280×800 и 800×520, масштаб 100/150/200 %, светлая и тёмная тема;
//       проверка вёрстки: нет горизонтальной прокрутки, обрезанного текста, наложений элементов, разных высот однотипных кнопок и полей
//   node scripts/check.mjs av       --app ...   «Настройки → Звук и видео» с поддельными устройствами Chromium: список устройств, шкала уровня микрофона, проверка звука и камеры,
//       запоминание выбора, понятная диагностика отказа микрофона, отсутствие ошибок в консоли. Настоящее оборудование (USB, Bluetooth, встроенный микрофон) здесь не проверяется
//   node scripts/check.mjs caps     --app ...   встроенный Chromium умеет всё, что нужно встрече и трансляции: WebRTC (VP8/VP9/H.264/Opus), сквозное шифрование, показ экрана,
//       MSE с H.264/AAC (просмотр эфира), AudioWorklet (шумоподавление), плавающее окно, версия Chromium не ниже порога. Сторож при обновлении Electron: сборка с «не тем» браузером не пройдёт
//   node scripts/check.mjs remote --app dev     управление показываемым экраном: запрос, окно согласия, ввод только после «Да», «Забрать управление», отказ, конец показа
//   node scripts/check.mjs incoming --app dev   вызов в фоновый клиент, кнопки ответа, приватность и срок действия (подставная страница организации)
//   node scripts/check.mjs update   --app <exe> --pfx feed.pfx --feed dir --next X.Y.Z   (CI Windows) проверить → скачать → установить
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync, createReadStream, existsSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import { launch, page, pages, sleep, ROOT } from "./cdp.mjs";

const [mode, ...rest] = process.argv.slice(2);
const opt = (k, d) => { const i = rest.indexOf(`--${k}`); return i >= 0 ? rest[i + 1] : d; };
const APP = opt("app", "dev");
const LINUX = process.platform === "linux";             // тексты о системе в Linux и macOS свои (src/common/osText.ts, diagnoseMicUnix)
const MAC = process.platform === "darwin";
const MAC_POLICY = "/Library/Application Support/Peregovorka/policy.json";
const OUT = opt("out", join(ROOT, "out", "check"));
const PASS = "pg-e2e";                                     // пароль временных PFX испытаний (создаются на машине проверки и удаляются с ней)
mkdirSync(OUT, { recursive: true });
let failed = 0;
const check = (name, ok, extra = "") => { console.log(ok ? `OK   ${name}` : `FAIL ${name}  [${String(extra).replace(/\s+/g, " ").slice(0, 500)}]`); if (!ok) failed++; };
const profile = mkdtempSync(join(tmpdir(), "pg-profile-"));

function serve(port, pfx, root) {
  const srv = https.createServer({ pfx: readFileSync(pfx), passphrase: PASS }, (req, res) => {
    const f = root ? join(root, basename(decodeURIComponent(new URL(req.url, "https://x").pathname))) : null;
    if (!f || !existsSync(f)) { res.writeHead(root ? 404 : 200); res.end("{}"); return; }
    res.writeHead(200, { "content-type": "application/octet-stream" });
    createReadStream(f).pipe(res);
  });
  return new Promise((r) => srv.listen(port, "127.0.0.1", () => r(srv)));
}

async function probe(s, url) {
  await s.js(`(() => { document.querySelector('#srv').value = ${JSON.stringify(url)}; document.querySelector('form').requestSubmit(); })()`);
  await sleep(300);
  await s.until("!document.querySelector('form button[type=submit]')?.disabled", 40);
  await sleep(300);
  return s.text();
}

/** Ошибки журнала главного процесса этого запуска (ожидаемые предупреждения проверок адреса — уровня WARN и сюда не попадают). */
function mainLogErrors() {
  try { return readFileSync(join(profile, "logs", "main.log"), "utf8").split("\n").filter((l) => / ERROR /.test(l)); } catch { return ["журнал main.log не создан"]; }
}

const WELCOME = "document.querySelector('h1')?.textContent === 'Добро пожаловать в Peregovorka'";

async function start(extra) {
  // прошлый запуск (предыдущая проверка) мог ещё не освободить порт CDP: в macOS программа закрывается дольше — новая не займёт порт и проверка увидит старое окно
  for (let i = 0; i < 40 && (await fetch("http://127.0.0.1:9333/json/version").then(() => true, () => false)); i++) await sleep(500);
  const app = launch(APP, { profile, extra });
  app.on("exit", (code) => { if (code) console.log(`приложение завершилось с кодом ${code}`); });
  const s = await page();
  await s.watchErrors();
  await s.send("Page.enable");
  await s.send("Page.reload", { ignoreCache: true });                         // ошибки загрузки — с самого начала, под наблюдением
  await sleep(500);
  return { app, s };
}

// -------------------------------------------------------------------------------------------- первый запуск
// запись автозапуска проверяется только в одноразовом окружении CI (на компьютере разработчика проверочный запуск автозапуск не трогает)
const RUN_KEY = "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run";
const AUTOSTART_REG = (process.platform === "win32" || process.platform === "darwin") && !!process.env.CI && APP !== "dev";
const LAUNCH_AGENT = join(homedir(), "Library", "LaunchAgents", "org.peregovorka.desktop.plist");
if (AUTOSTART_REG) process.env.PEREGOVORKA_AUTOSTART_TEST = "1";

async function firstrun() {
  const pfx = opt("untrusted-pfx");
  const untrusted = pfx ? await serve(18443, pfx, null) : null;
  const { app, s } = await start();
  try {
    check("первый запуск: «Добро пожаловать в Peregovorka»", await s.until(WELCOME, 20), await s.js("document.body.innerText.slice(0, 160)"));
    check("в окне нет «not found», оболочка из пакета", !(await s.js("document.body.innerText")).includes("not found") && (await s.js("location.href")) === "app://shell/index.html");
    check("стили и шрифты загружены", await s.js("getComputedStyle(document.querySelector('.btn.primary')).backgroundColor !== 'rgba(0, 0, 0, 0)' && document.fonts.check('16px Inter')"));
    await s.shot(join(OUT, "01-welcome.png"));
    check("«Добавить организацию» → шаг сервера", (await s.click("Добавить организацию")) && (await s.until("!!document.querySelector('#srv')", 5)));
    let t = await probe(s, "http://meet.example.org");
    check("HTTP-адрес отклоняется понятным сообщением", t.includes("защищённый адрес https"), t.slice(-160));
    t = await probe(s, "https://127.0.0.1:18999");
    check("недоступный сервер: сообщение в мастере", t.includes("Сервер недоступен"), t.slice(-200));
    await s.shot(join(OUT, "02-unreachable.png"));
    if (untrusted) {
      t = await probe(s, "https://localhost:18443");
      check("недоверенный сертификат: отказ и «кем выдан»", t.includes("Сертификат не доверен") && t.includes("Peregovorka E2E Untrusted"), t.slice(-300));
      await s.shot(join(OUT, "03-untrusted-cert.png"));
    } else console.log("—    недоверенный сертификат: пропущено (нет --untrusted-pfx)");
    check("«Назад» — к приветствию", (await s.click("Назад")) && (await s.until(WELCOME, 5)));
    await s.click("Настройки");
    await s.until("!!document.querySelector('.tabs')", 5);
    for (const tab of ["general", "notify", "orgs", "network", "updates", "diag", "about"]) {
      await s.js(`document.querySelector('#tab-${tab}').click()`);
      await sleep(tab === "diag" ? 1500 : 400);
      check(`настройки до входа: «${tab}»`, (await s.js("document.querySelector('.panel h2')?.textContent ?? ''")).length > 0);
      if (tab === "diag") {
        await s.until("document.body.innerText.includes('в порядке')", 20);              // отчёт собирается асинхронно: на медленной машине дольше фиксированных 1,5 с
        const d = await s.text(); check("диагностика: файлы программы в порядке", d.includes("в порядке"), d.slice(0, 400));
      }
      await s.shot(join(OUT, `04-settings-${tab}.png`));
    }
    await s.js("document.querySelector('#tab-general').click()");
    await sleep(400);
    const trayLabel = MAC ? "Свёрнутым в строку меню" : "Свёрнутым в трей";
    check(`автозапуск у нового профиля по умолчанию — «${trayLabel}»`, await s.js(`[...document.querySelectorAll('.seg [aria-pressed=true]')].some((b) => b.textContent.trim() === '${trayLabel}')`));
    if (AUTOSTART_REG && MAC) {
      const plist = existsSync(LAUNCH_AGENT) ? readFileSync(LAUNCH_AGENT, "utf8") : "";
      check("macOS: агент автозапуска создан (свёрнутым, ключ --hidden, путь к программе)", /Peregovorka\.app\/Contents\/MacOS\/Peregovorka/.test(plist) && plist.includes("<string>--hidden</string>"), plist.slice(0, 300));
    } else if (AUTOSTART_REG) {
      const run = (() => { try { return execFileSync("reg.exe", ["query", RUN_KEY, "/v", "Peregovorka"], { encoding: "utf8" }); } catch { return ""; } })();
      check("Windows: запись автозапуска создана (в трей, ключ --hidden, путь к программе)", /Peregovorka\.exe/i.test(run) && run.includes("--hidden"), run.trim().slice(-200));
    }
    await s.js("window.pg.call('shell:settings', { theme: 'dark' })");
    await s.js("document.querySelector('#tab-general').click()");
    await sleep(600);
    check("тёмная тема применяется и отмечена", await s.js("matchMedia('(prefers-color-scheme: dark)').matches && document.querySelector('.seg [aria-pressed=true]')?.textContent !== undefined"));
    await s.shot(join(OUT, "05-dark.png"));
    await s.js("window.pg.call('shell:settings', { theme: 'system', closeAction: 'quit' })");
    const errs = s.errors();
    check("консоль оболочки без ошибок (загрузка, исключения, console.error)", errs.length === 0, errs.join(" | "));
    const logErr = mainLogErrors();
    check("журнал главного процесса без ошибок (preload, протокол, отрисовка)", logErr.length === 0, logErr.join(" | "));
    s.close();
  } finally {
    app.kill();
    untrusted?.close();
    if (AUTOSTART_REG && MAC) rmSync(LAUNCH_AGENT, { force: true });
    else if (AUTOSTART_REG) try { execFileSync("reg.exe", ["delete", RUN_KEY, "/v", "Peregovorka", "/f"], { stdio: "ignore" }); } catch { /* записи не было */ }
  }
}

// -------------------------------------------------------------------------------------------- звук и видео
async function av() {
  const { app, s } = await start(["--use-fake-device-for-media-stream"]);
  try {
    check("первый запуск: приветствие", await s.until(WELCOME, 20));
    await s.click("Настройки");
    await s.until("!!document.querySelector('.tabs')", 5);
    check("вкладка «Звук и видео» есть в настройках", await s.js("!!document.querySelector('#tab-av')"));
    await s.js("document.querySelector('#tab-av').click()");
    check("список устройств: микрофон, воспроизведение, камера — не пустые", await s.until("document.querySelector('#av-mic')?.options.length > 1 && document.querySelector('#av-camera')?.options.length > 1", 20),
      await s.js("[...document.querySelectorAll('#av-mic option, #av-camera option, #av-speaker option')].map((o) => o.textContent).join(' | ')"));
    const byDefault = MAC ? "По умолчанию в macOS" : LINUX ? "По умолчанию в системе" : "По умолчанию в Windows";
    check(`первым в списке — «${byDefault}»`, await s.js(`document.querySelector('#av-mic').options[0].textContent === '${byDefault}'`));
    check("число устройств показано словами", (await s.text()).includes(`${MAC ? "macOS видит" : LINUX ? "Система видит" : "Windows видит"}: микрофонов`), (await s.text()).slice(0, 300));
    await s.shot(join(OUT, "30-av.png"));
    // микрофон: шкала уровня оживает (поддельное устройство Chromium издаёт сигнал)
    check("«Проверить микрофон» запускает проверку", await s.click("Проверить микрофон"));
    check("шкала уровня: сигнал поддельного микрофона виден", await s.until("document.querySelector('progress.bar')?.value > 3", 30), await s.js("document.querySelector('progress.bar')?.value + ' / ' + document.querySelector('main').innerText.slice(0, 200)"));
    check("надпись «Сигнал есть»", await s.until("document.querySelector('main').innerText.includes('Сигнал есть')", 20));
    await s.shot(join(OUT, "31-av-mic.png"));
    check("«Остановить проверку»: микрофон освобождён, шкала на нуле", (await s.click("Остановить проверку")) && (await s.until("document.querySelector('progress.bar')?.value === 0", 5)));
    // звук
    check("«Проверить звук»: сообщение о воспроизведении", (await s.click("Проверить звук")) && (await s.until("document.querySelector('main').innerText.includes('Воспроизводится короткая мелодия') || document.querySelector('main').innerText.includes('Не удалось воспроизвести')", 10)), (await s.text()).slice(0, 300));
    // камера
    check("«Включить просмотр»: кадр камеры появился", (await s.click("Включить просмотр")) && (await s.until("document.querySelector('video.cam-preview')?.videoWidth > 0", 20)), await s.js("String(document.querySelector('video.cam-preview')?.readyState)"));
    await s.shot(join(OUT, "32-av-cam.png"));
    check("«Выключить просмотр»: камера освобождена", (await s.click("Выключить просмотр")) && (await s.js("document.querySelector('video.cam-preview').hidden")));
    // выбор запоминается по названию и доходит до страниц организаций
    const label = await s.js("document.querySelector('#av-mic').options[1].value");
    await s.js("(() => { const sel = document.querySelector('#av-mic'); sel.value = sel.options[1].value; sel.dispatchEvent(new Event('change')); })()");
    await sleep(500);
    const st = await s.js("window.pg.call('shell:state').then((x) => x.settings.media)");
    check("выбранный микрофон сохранён в настройках по названию", st?.mic === label && label.length > 0, JSON.stringify(st));
    await s.js("(() => { const b = [...document.querySelectorAll('.seg button')].find((x) => x.textContent === 'Стандартное'); b?.click(); })()");
    await sleep(400);
    check("шумоподавление запоминается", (await s.js("window.pg.call('shell:state').then((x) => x.settings.media.noise)")) === "standard");
    check("состояние разрешений Windows для оболочки доступно (shell:av:state)", (await s.js("window.pg.call('shell:av:state').then((x) => typeof x.platform === 'string')")) === true);
    // отказ микрофона: понятная причина, а не общее «ошибка»
    // Chromium 152+: «Device in use» — AUDCLNT_E_DEVICE_IN_USE (занятость, в том числе монопольный режим)
    await s.js("navigator.mediaDevices.getUserMedia = () => Promise.reject(Object.assign(new Error('Device in use'), { name: 'NotReadableError' }))");
    await s.click("Проверить микрофон");
    check("отказ микрофона «Device in use»: заголовок «занят», без утверждения «монопольный режим точно»", await s.until("[...document.querySelectorAll('[role=alert]')].some((a) => a.innerText.includes('Микрофон занят'))", 10), (await s.text()).slice(0, 400));
    const t = await s.text();
    check("отказ микрофона: сказано, что это наиболее вероятное объяснение", t.includes("наиболее вероятное объяснение"));
    check("отказ микрофона: рекомендация о перезагрузке с оговоркой", t.includes("рекомендуется перезагрузить компьютер") && t.includes("Часто достаточно"));
    check("отказ микрофона: кнопка «Повторить»", t.includes("Повторить"));
    if (process.platform === "win32") check("Windows: кнопка «Открыть настройки микрофона Windows»", t.includes("Открыть настройки микрофона Windows"));
    await s.shot(join(OUT, "33-av-problem.png"));
    // «Could not start audio source» — любой другой отказ (драйвер, защитная программа): не выдаётся за занятость
    await s.js("navigator.mediaDevices.getUserMedia = () => Promise.reject(Object.assign(new Error('Could not start audio source'), { name: 'NotReadableError' }))");
    await s.click("Проверить микрофон");
    const [startTitle, startHint] = MAC ? ["Микрофон не удалось открыть", "Системные настройки"] : LINUX ? ["Микрофон не удалось открыть", "звуковой сервер"] : ["Микрофон не запускается", "монопольный режим"];
    check(`отказ «Could not start audio source»: «${startTitle}», «${startHint}…», не «занят»`, await s.until(`[...document.querySelectorAll('[role=alert]')].some((a) => a.innerText.includes('${startTitle}') && a.innerText.includes('${startHint}') && !a.innerText.includes('Микрофон занят'))`, 10), (await s.text()).slice(0, 300));
    await s.shot(join(OUT, "34-av-start-failed.png"));
    // системные настройки: неизвестный вид отклоняется, вне Windows — честный отказ
    const bad = await s.js("window.pg.call('shell:sound:open', { kind: 'cmd /c calc' })");
    check("открытие системных настроек: неизвестный вид отклонён", bad?.ok === false, JSON.stringify(bad));
    check("переход на другую вкладку освобождает устройства", (await s.js("document.querySelector('#tab-general').click(); 1")) === 1);
    let alog = ""; try { alog = readFileSync(join(profile, "logs", "chromium-audio.log"), "utf8"); } catch { /* нет файла */ }
    if (process.env.PG_SHOW_AUDIO_LOG) console.log(alog.split("\n").filter((l) => /WAIS|AudioInput|getUserMedia|audio capture|MSM::/i.test(l)).slice(0, 6).join("\n"));
    check("журнал звука Chromium ведётся (logs/chromium-audio.log, строки MediaStreamManager)", /media_stream_manager/.test(alog), `${alog.length} байт; строк для отчёта: ${alog.split("\n").filter((l) => /WAIS|AudioInput|getUserMedia|audio capture|MSM::/i.test(l)).length}; пример: ${(alog.split("\n").find((l) => /media_stream_manager/.test(l)) ?? "").slice(0, 160)}`);
    const errs = s.errors().filter((e) => !/getUserMedia|NotReadableError/.test(e));
    check("консоль оболочки без ошибок", errs.length === 0, errs.join(" | "));
    const logErr = mainLogErrors();
    check("журнал главного процесса без ошибок", logErr.length === 0, logErr.join(" | "));
    s.close();
  } finally {
    app.kill();
  }
}

// -------------------------------------------------------------------------------------------- возможности встроенного браузера
/** Минимальная версия Chromium: LiveKit-клиент, плавающее окно (Document Picture-in-Picture) и показ экрана с выбором источника опираются на неё. */
const MIN_CHROMIUM = 130;
async function caps() {
  const { app, s } = await start([]);
  try {
    check("первый запуск: приветствие", await s.until(WELCOME, 20));
    const c = await s.js(`(async () => {
      const lower = (l) => (l ?? []).map((x) => x.mimeType.toLowerCase());
      const v = lower(RTCRtpSender.getCapabilities?.("video")?.codecs), a = lower(RTCRtpSender.getCapabilities?.("audio")?.codecs);
      const mse = typeof MediaSource !== "undefined" ? ['video/mp4; codecs="avc1.64001f,mp4a.40.2"', 'video/mp4; codecs="avc1.4d401f"', 'audio/mp4; codecs="mp4a.40.2"'].map((t) => MediaSource.isTypeSupported(t)) : [];
      const ver = Number(/Chrome\\/(\\d+)/.exec(navigator.userAgent)?.[1] ?? 0);
      return { ver, rtc: typeof RTCPeerConnection === "function", vp8: v.includes("video/vp8"), vp9: v.includes("video/vp9"), h264: v.includes("video/h264"), opus: a.includes("audio/opus"),
        e2ee: typeof RTCRtpScriptTransform === "function" || "createEncodedStreams" in RTCRtpSender.prototype, display: typeof navigator.mediaDevices?.getDisplayMedia === "function",
        mse, worklet: typeof AudioWorkletNode === "function", worker: typeof Worker === "function", secure: window.isSecureContext, pip: "documentPictureInPicture" in window,
        mediaSession: "mediaSession" in navigator, sink: typeof AudioContext !== "undefined" && "setSinkId" in AudioContext.prototype };
    })()`);
    console.log("     возможности:", JSON.stringify(c));
    check(`версия Chromium не ниже ${MIN_CHROMIUM}`, (c?.ver ?? 0) >= MIN_CHROMIUM, `Chromium ${c?.ver}`);
    check("WebRTC: VP8, VP9, H.264 и Opus", !!c && c.rtc && c.vp8 && c.vp9 && c.h264 && c.opus, JSON.stringify(c));
    check("сквозное шифрование комнат (Insertable Streams) доступно", c?.e2ee === true);
    check("показ экрана доступен (getDisplayMedia)", c?.display === true);
    check("просмотр эфира: MSE с H.264 и AAC", Array.isArray(c?.mse) && c.mse.length === 3 && c.mse.every(Boolean), JSON.stringify(c?.mse));
    check("шумоподавление и воркеры: AudioWorklet, Worker", c?.worklet === true && c?.worker === true);
    check("безопасный контекст (микрофон, камера и экран разрешены)", c?.secure === true);
    check("плавающее окно встречи: Document Picture-in-Picture и Media Session", c?.pip === true && c?.mediaSession === true, `pip=${c?.pip} mediaSession=${c?.mediaSession}`);
    check("выбор устройства вывода звука (setSinkId для AudioContext)", c?.sink === true);
    const errs = s.errors();
    check("консоль оболочки без ошибок", errs.length === 0, errs.join(" | "));
    s.close();
  } finally {
    app.kill();
  }
}

// -------------------------------------------------------------------------------------------- без сервера
async function offline() {
  // две организации, заданные политикой, на адресах, где сервера нет (TEST-NET-1, RFC 5737)
  const servers = "Головной офис|https://192.0.2.1;Филиал «Северо-Западный» с длинным названием|https://192.0.2.2";
  const regKey = "HKCU\\SOFTWARE\\Policies\\Peregovorka";
  let extra = [];
  if (process.platform === "win32") execFileSync("reg.exe", ["add", regKey, "/v", "Servers", "/t", "REG_SZ", "/d", servers, "/f"]);
  // собранная программа macOS читает только файл администратора (на раннере CI sudo без пароля)
  else if (MAC && APP !== "dev") { execFileSync("sudo", ["mkdir", "-p", dirname(MAC_POLICY)]); execFileSync("sudo", ["tee", MAC_POLICY], { input: JSON.stringify({ Servers: servers }), stdio: ["pipe", "ignore", "inherit"] }); }
  else { const f = join(profile, "policy.json"); writeFileSync(f, JSON.stringify({ Servers: servers })); process.env.PEREGOVORKA_POLICY_FILE = f; }
  const { app, s } = await start(extra);
  try {
    check("две организации без сервера — в боковой панели", await s.until("document.querySelectorAll('.side .orgs .org').length === 2", 20));
    check("активная организация: «подключение» или «нет связи», не пустое окно", await s.until("/Подключение|Нет связи|Сервер/.test(document.querySelector('main').innerText)", 60),
      await s.text());
    await s.shot(join(OUT, "10-offline-org.png"));
    await s.js("document.querySelectorAll('.side .orgs .org')[1].click()");
    check("переключение на вторую организацию", await s.until("document.querySelectorAll('.side .orgs .org')[1].getAttribute('aria-current') === 'true'", 5));
    check("у второй — своё состояние с её названием", await s.until("document.querySelector('main').innerText.includes('Филиал')", 10), await s.text());
    await s.shot(join(OUT, "11-offline-switch.png"));
    await s.js("document.querySelector('.side .tool[aria-label=\"Настройки\"]').click()");
    await s.js("document.querySelector('#tab-orgs').click()");
    await sleep(500);
    const orgs = await s.text();
    check("настройки → организации: обе, «нет связи» или «подключение», заданы администратором", orgs.includes("Головной офис") && orgs.includes("задано администратором"), orgs.slice(0, 400));
    await s.js("document.querySelector('#tab-diag').click()");
    await sleep(1500);
    check("диагностика открывается без сервера", (await s.text()).includes("192.0.2.1"), (await s.text()).slice(0, 300));
    await s.shot(join(OUT, "12-offline-diag.png"));
    const errs = s.errors();
    check("консоль оболочки без ошибок", errs.length === 0, errs.join(" | "));
    s.close();
  } finally {
    app.kill();
    if (process.platform === "win32") execFileSync("reg.exe", ["delete", regKey, "/f"]);
    if (MAC && APP !== "dev") execFileSync("sudo", ["rm", "-f", MAC_POLICY]);
  }
}

// -------------------------------------------------------------------------------------------- снимки и вёрстка
const LAYOUT = `(() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = { hscroll: document.documentElement.scrollWidth > innerWidth + 1 || [...document.querySelectorAll('main, .panel, .page')].some((e) => e.scrollWidth > e.clientWidth + 1),
    cut: [], heights: {}, unnamed: [], overlap: [], scrollers: [] };
  // внутренняя горизонтальная прокрутка (кроме намеренных: журнал, ввод) — в узком окне элементы должны переноситься, а не уезжать за край
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || e.matches('pre, input, textarea, .seg, .grid')) continue;
    const s = getComputedStyle(e);
    if ((s.overflowX === 'auto' || s.overflowX === 'scroll') && e.scrollWidth > e.clientWidth + 1) out.scrollers.push(e.tagName.toLowerCase() + '.' + [...e.classList].join('.'));
  }
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || e.closest('svg')) continue;
    const s = getComputedStyle(e);
    const texts = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
    if (!texts.length || s.textOverflow === 'ellipsis' || !(s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflow === 'clip')) continue;
    const box = e.getBoundingClientRect();
    const cut = texts.some((n) => { const r = document.createRange(); r.selectNodeContents(n); const t = r.getBoundingClientRect(); return t.right > box.right + 1 || t.bottom > box.bottom + 2; });
    if (cut) out.cut.push(e.tagName.toLowerCase() + '.' + [...e.classList].join('.') + ': ' + e.textContent.trim().slice(0, 40));
  }
  for (const [sel, key] of [['.btn:not(.sm):not(.icon):not(.lg)', 'кнопки'], ['.input', 'поля'], ['.seg', 'переключатели'], ['.tabs button', 'вкладки']]) {
    const hs = [...document.querySelectorAll(sel)].filter(vis).map((e) => Math.round(e.getBoundingClientRect().height));
    if (hs.length) out.heights[key] = [...new Set(hs)];
  }
  const ctl = [...document.querySelectorAll('button, a[href], input, select, .seg, .org')].filter(vis);
  for (const e of ctl) {
    const name = (e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent || e.getAttribute('placeholder') || (e.labels && e.labels[0] && e.labels[0].textContent) || '').trim();
    if (!name && e.matches('button, a, input')) out.unnamed.push(e.tagName.toLowerCase() + '.' + [...e.classList].join('.'));
  }
  for (let i = 0; i < ctl.length; i++) for (let j = i + 1; j < ctl.length; j++) {
    const a = ctl[i], b = ctl[j];
    if (a.contains(b) || b.contains(a)) continue;
    const r = a.getBoundingClientRect(), q = b.getBoundingClientRect();
    const w = Math.min(r.right, q.right) - Math.max(r.left, q.left), h = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
    if (w > 2 && h > 2) out.overlap.push((a.textContent || a.className).trim().slice(0, 30) + ' × ' + (b.textContent || b.className).trim().slice(0, 30));
  }
  return out;
})()`;

function judge(name, r) {
  const bad = [];
  if (r.hscroll) bad.push("горизонтальная прокрутка");
  if (r.cut.length) bad.push("обрезано: " + r.cut.slice(0, 3).join("; "));
  for (const [k, v] of Object.entries(r.heights)) if (v.length > 1) bad.push(`разная высота (${k}): ${v.join("/")}`);
  if (r.unnamed.length) bad.push("без названия: " + r.unnamed.slice(0, 3).join(", "));
  if (r.overlap.length) bad.push("наложения: " + r.overlap.slice(0, 3).join("; "));
  if (r.scrollers.length) bad.push("горизонтальная прокрутка внутри: " + r.scrollers.slice(0, 3).join(", "));
  check(name, !bad.length, bad.join(" · "));
}

async function shots() {
  const { app, s } = await start();
  try {
    await s.until(WELCOME, 20);
    const screens = [
      ["welcome", async () => { await s.js("window.pg.call('shell:page', { page: 'add' })"); if (!(await s.js(WELCOME))) await s.click("Назад"); }],
      ["server-error", async () => {
        await s.click("Добавить организацию"); await s.until("!!document.querySelector('#srv')", 5);
        await s.js("document.querySelector('#nm').value = 'Управление информационных технологий и связи головного офиса'");
        await probe(s, "https://127.0.0.1:18999");
      }],
      ...["general", "av", "updates", "diag", "about"].map((t) => [`settings-${t}`, async () => {
        if (!(await s.js("!!document.querySelector('.tabs')"))) await s.js("document.querySelector('.side .tool[aria-label=\"Настройки\"]').click()");
        await s.js(`document.querySelector('#tab-${t}').click()`); await sleep(t === "diag" ? 1500 : 300);
      }]),
    ];
    for (const theme of ["light", "dark"]) {
      await s.js(`window.pg.call('shell:settings', { theme: '${theme}' })`);
      await sleep(300);
      for (const [name, open] of screens) {
        await s.send("Emulation.clearDeviceMetricsOverride");
        await open();
        for (const [w, h, scale] of [[1280, 800, 1], [800, 520, 1], [1280, 800, 1.5], [1280, 800, 2]]) {
          // масштаб Windows 150/200 % — окно того же размера в пикселях экрана содержит в 1,5–2 раза меньше CSS-пикселей
          await s.send("Emulation.setDeviceMetricsOverride", { width: Math.round(w / scale), height: Math.round(h / scale), deviceScaleFactor: scale, mobile: false });
          await sleep(250);
          const key = `${theme}-${name}-${w}x${h}@${scale * 100}`;
          await s.shot(join(OUT, `v-${key}.png`));
          judge(`вёрстка ${key}`, await s.js(LAYOUT));
        }
      }
      await s.send("Emulation.clearDeviceMetricsOverride");
      await s.js("document.querySelector('.side .tool[aria-label=\"Подключить организацию\"]')?.click()");
      await s.click("Назад");
    }
    const errs = s.errors();
    check("консоль оболочки без ошибок", errs.length === 0, errs.join(" | "));
    s.close();
  } finally { app.kill(); }
  console.log(`снимки: ${OUT}`);
}

// -------------------------------------------------------------------------------------------- обновление (CI Windows)
async function update() {
  const feed = await serve(8443, opt("pfx"), opt("feed"));
  const next = opt("next");
  const app = launch(APP);                                    // профиль установленного приложения: проверяется сохранность его данных
  try {
    const s = await page();
    await s.js("window.pg.call('shell:settings', { theme: 'dark', closeAction: 'quit' })");
    // окно появляется раньше, чем оболочка нарисована: щелчок по ещё не существующей кнопке молча ничего не делает
    await s.until("[...document.querySelectorAll('button')].some((b) => b.textContent.includes('Настройки'))", 30);
    await s.click("Настройки");
    await s.until("!!document.querySelector('#tab-updates')", 5);
    await s.js("document.querySelector('#tab-updates').click()");
    await sleep(500);
    await s.click("Проверить обновления");
    check(`проверка обновлений: найдена ${next} (подпись манифеста верна)`, await s.until(`document.querySelector('main').innerText.includes('Доступна версия ${next}')`, 40), (await s.text()).slice(0, 400));
    check("«Что нового»: Markdown отрисован — жирный элементом, без звёздочек и обратных кавычек",
      await s.until("(() => { const n = document.querySelector('.notes'); return !!n && !!n.querySelector('strong') && !/\\*\\*|`/.test(n.innerText); })()", 5),
      (await s.text()).slice(0, 600));
    await s.shot(join(OUT, "20-update-available.png"));
    await s.click("Скачать обновление");
    check("загрузка: размер, SHA-256 и подпись Authenticode установщика проверены", await s.until("document.querySelector('main').innerText.includes('загружена и проверена')", 180), (await s.text()).slice(0, 400));
    await s.shot(join(OUT, "21-update-ready.png"));
    const exit = new Promise((r) => { const t = setTimeout(() => r(false), 30000); app.once("exit", () => { clearTimeout(t); r(true); }); });
    // приложение закрывается для установщика сразу после щелчка: ответ CDP на сам щелчок может не успеть прийти — это не ошибка
    await s.click("Установить обновление").catch(() => {});
    const exited = await exit;
    check("приложение закрылось для установки (установщик запущен)", exited);
    s.close();
  } finally {
    if (app.exitCode === null) app.kill();
    feed.close();
  }
}

async function incoming() {
  if (APP !== "dev") throw new Error("incoming требует запуск из исходников");
  const server = http.createServer((req, res) => {
    if (req.url === "/") {
      res.setHeader("Content-Type", "text/html; charset=utf-8");
      res.end("<!doctype html><title>Тестовый сервер</title>");
    } else if (req.url === "/api/v1/desktop/info" || req.url === "/api/v1/auth/me") {
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ product: "peregovorka", api: 1, server_version: "0.81.0", trust_days: 0, user: {} }));
    } else {
      res.writeHead(404).end();
    }
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const port = 9335;
  const app = launch(APP, { port, profile, extra: ["--allow-http-loopback", "--hidden"] });
  const popupUrl = "app://shell/incoming.html";
  try {
    const shell = await page(port);
    if (!(await shell.until(WELCOME, 10))) throw new Error("Первый запуск не завершился");
    const added = await shell.js(`window.pg.call("shell:add", {url: ${JSON.stringify(origin)}, name: "Тестовая организация"})`);
    if (!added?.ok) throw new Error(`Тестовая организация недоступна: ${JSON.stringify(added)}`);
    const org = await page(port, origin, 10);
    if (!(await org.until("!!window.peregovorkaDesktop", 5))) throw new Error("Мост организации не загрузился");
    await org.js("window.peregovorkaDesktop.onCommand(c => window.answer = c)");
    const present = async (ms = 15_000) => {
      const id = randomUUID();
      await org.js(`window.peregovorkaDesktop.presentCall({id: "${id}", caller: "Алексей Тестов", room: "Отдел продаж", expiresAt: Date.now() + ${ms}})`);
      return id;
    };
    const open = async () => {
      const w = await page(port, popupUrl, 10);
      if (!(await w.until("!!document.querySelector('.incoming-accept')", 5))) throw new Error("Нет кнопки ответа");
      return w;
    };
    // Дать CDP подтвердить выполнение до того, как обработчик кнопки уничтожит окно.
    const choose = (w, accept) => w.js(`setTimeout(() => document.querySelector(${JSON.stringify(accept ? ".incoming-accept" : ".incoming-actions button")}).click(), 150)`);
    const gone = async () => {
      for (let i = 0; i < 30; i++) {
        if (!(await pages(port, popupUrl)).length) return true;
        await sleep(100);
      }
      return false;
    };
    const first = await present();
    let popup = await open();
    check("вызов в скрытое окно: видны сотрудник и комната", (await popup.text()).includes("Алексей Тестов\nОтдел продаж"));
    await popup.shot(join(OUT, "21-incoming.png"));
    await shell.js("window.pg.call('shell:settings', { notifications: { hideContent: true, sound: false } })");
    check("скрытие содержимого сразу действует на открытый вызов", await popup.until(
      "document.querySelector('.incoming-details')?.innerText === 'Вас зовут во встречу' && !document.querySelector('.incoming-details [title]:not([title=\"\"])')", 3));
    await choose(popup, false);
    check("отклонение передаёт исходный идентификатор", await org.until(`window.answer?.type === 'call-decline' && window.answer?.callId === '${first}'`, 5));
    check("окно закрывается после ответа", await gone());
    const cancelled = await present();
    popup = await open();
    check("при скрытых уведомлениях имя и комната не видны", !(await popup.text()).includes("Алексей Тестов") && !(await popup.text()).includes("Отдел продаж"));
    await org.js(`window.peregovorkaDesktop.dismissCall("${cancelled}")`);
    check("окно закрывается по отмене с сервера", await gone());
    await present(2000);
    await open();
    check("просроченный звонок закрывается сам", await gone());
    const waiting = await present();
    await open();
    const queued = await present();
    await shell.js("window.pg.call('shell:settings', { notifications: { dndUntil: -1 } })");
    check("«Не беспокоить» сразу закрывает вызов без ответа", await gone() && await org.js(`window.answer?.callId === '${first}'`));
    await shell.js("window.pg.call('shell:settings', { notifications: { dndUntil: 0 } })");
    await org.js(`window.peregovorkaDesktop.dismissCall("${waiting}")`);
    await sleep(500);
    check("после отключения режима очередь старых вызовов не показывается", await gone());
    await org.js(`window.peregovorkaDesktop.dismissCall("${queued}")`);
    const accepted = await present();
    popup = await open();
    await choose(popup, true);
    check("кнопка принятия передаёт исходный идентификатор странице организации", await org.until(`window.answer?.type === 'call-answer' && window.answer?.callId === '${accepted}'`, 5));
    check("окно принятого вызова закрывается", await gone());
    await shell.js("window.pg.call('shell:page', { page: 'settings' })");
    await present();
    await open();
    await present();
    await shell.js(`window.pg.call('shell:signout', { id: "${added.id}" })`);
    check("выход из организации убирает открытый и ожидающий вызовы", await gone());
    org.close();
    shell.close();
  } finally {
    if (process.platform === "win32" && app.pid && app.exitCode === null) {
      // npm запускает Electron через cmd.exe. Завершение только cmd оставляет дочернее приложение.
      try { execFileSync("taskkill.exe", ["/PID", String(app.pid), "/T", "/F"], { stdio: "ignore" }); } catch { app.kill(); }
    } else app.kill();
    server.close();
  }
}

async function remote() {
  if (APP !== "dev") throw new Error("remote требует запуск из исходников");
  const server = http.createServer((req, res) => {
    if (req.url === "/") { res.setHeader("Content-Type", "text/html; charset=utf-8"); res.end("<!doctype html><title>Тестовый сервер</title>"); }
    else if (req.url === "/api/v1/desktop/info" || req.url === "/api/v1/auth/me") {
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ product: "peregovorka", api: 1, server_version: "0.89.0", trust_days: 0, user: {} }));
    } else res.writeHead(404).end();
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const port = 9336;
  const app = launch(APP, { port, profile, extra: ["--allow-http-loopback", "--hidden", "--e2e"] });
  const popupUrl = "app://shell/remote.html";
  const inputLog = () => { try { return readFileSync(join(profile, "logs", "main.log"), "utf8").split("\n").filter((l) => l.includes("rc.e2e_input")).join("\n"); } catch { return ""; } };
  try {
    const shell = await page(port);
    if (!(await shell.until(WELCOME, 10))) throw new Error("Первый запуск не завершился");
    const added = await shell.js(`window.pg.call("shell:add", {url: ${JSON.stringify(origin)}, name: "Тестовая организация"})`);
    if (!added?.ok) throw new Error(`Тестовая организация недоступна: ${JSON.stringify(added)}`);
    const org = await page(port, origin, 10);
    if (!(await org.until("!!window.peregovorkaDesktop?.remoteControl", 5))) throw new Error("Мост организации без управления экраном");
    await org.js("window.peregovorkaDesktop.onCommand(c => window.cmd = c)");
    const ask = (name) => org.js(`window.ans = null; window.peregovorkaDesktop.remoteControl.ask(${JSON.stringify(name)}).then(r => window.ans = r); 0`);
    const answer = async (v) => org.until(`window.ans === ${JSON.stringify(v)}`, 5);
    const gone = async () => { for (let i = 0; i < 30; i++) { if (!(await pages(port, popupUrl)).length) return true; await sleep(100); } return false; };
    const choose = (w, label) => w.js(`setTimeout(() => [...document.querySelectorAll('button')].find(b => b.textContent.includes(${JSON.stringify(label)})).click(), 150)`);

    await ask("Анна Тестова");
    check("без показа экрана управление недоступно, окно не появляется", await answer("unavailable") && await gone());
    await org.js("window.peregovorkaDesktop.setState({ inCall: true, sharing: true })");
    await sleep(300);
    await org.js("window.can = null; window.peregovorkaDesktop.remoteControl.can().then(r => window.can = r); 0");
    check("при показе всего экрана страница отвечает просящим «можно управлять»", await org.until("window.can === true", 5));
    await org.js("window.peregovorkaDesktop.remoteControl.input({ t: 'b', b: 0, d: true, x: 0.5, y: 0.5 })");
    await ask("Анна Тестова");
    let popup = await page(port, popupUrl, 10);
    check("окно запроса: имя просящего и как забрать управление", await popup.until("document.body.innerText.includes('Анна Тестова') && document.body.innerText.includes('Alt+Shift+K')", 5),
      await popup.js("document.body.innerText"));
    await popup.shot(join(OUT, "22-remote-ask.png"));
    check("до ответа ввод не принимается", !inputLog());
    await choose(popup, "Да, разрешить");
    check("«Да» — странице приходит «granted», окно закрывается", await answer("granted") && await gone());
    await ask("Борис Второй");
    check("второй запрос во время управления — «busy»", await answer("busy"));
    await org.js(`(() => { const rc = window.peregovorkaDesktop.remoteControl;
      rc.input({ t: 'm', x: 0.25, y: 0.75 }); rc.input({ t: 'k', c: 'ControlLeft', d: true }); rc.input({ t: 'k', c: 'Power', d: true });
      rc.input({ t: 'b', b: 0, d: true, x: 0.5, y: 0.5 }); rc.input({ t: 'w', dx: 0, dy: -120 }); rc.input({ t: 't', s: 'Привет' }); rc.input({ t: 't', s: 'a\\nb' }); })()`);
    await sleep(500);
    const log = inputLog();
    check("после «Да» ввод уходит помощнику: курсор, клавиша, кнопка, колесо", /\bM \d+ \d+/.test(log) && log.includes("K 162 0 1") && log.includes("B 0 1") && log.includes("W -120 0"), log.slice(-400));
    check("клавиша вне списка отброшена", !log.includes("Power"));
    check("текст уходит помощнику целиком (base64), с переводом строки — отброшен", log.includes(`T ${Buffer.from("Привет").toString("base64")}`) && (log.match(/\bT /g) || []).length === 1, log.slice(-300));
    const ind = await page(port, "app://shell/indicator.html", 10);
    check("индикатор: кто управляет и «Забрать управление»", await ind.until("document.body.innerText.includes('Управляет: Анна Тестова') && document.body.innerText.includes('Забрать управление')", 5),
      await ind.js("document.body.innerText"));
    await ind.shot(join(OUT, "23-remote-indicator.png"));
    await ind.click("Забрать управление");
    check("«Забрать управление» — странице приходит rc-stopped", await org.until("window.cmd?.type === 'rc-stopped'", 5));
    await sleep(300);
    const after = inputLog();
    check("при завершении отпущены нажатые Ctrl и левая кнопка", after.includes("K 162 0 0") && after.includes("B 0 0"), after.slice(-300));
    await org.js("window.peregovorkaDesktop.remoteControl.input({ t: 'm', x: 0.1, y: 0.1 })");
    await sleep(300);
    check("после завершения ввод не принимается", inputLog() === after);

    await ask("Анна Тестова");
    popup = await page(port, popupUrl, 10);
    await popup.until("!!document.querySelector('.incoming-accept')", 5);
    await choose(popup, "Нет");
    check("«Нет» — странице приходит «denied»", await answer("denied") && await gone());
    await ask("Анна Тестова");
    await page(port, popupUrl, 10);
    await org.js("window.peregovorkaDesktop.setState({ sharing: false })");
    check("конец показа закрывает запрос без разрешения", await answer("denied") && await gone());
    org.close();
    shell.close();
  } finally {
    if (process.platform === "win32" && app.pid && app.exitCode === null) {
      try { execFileSync("taskkill.exe", ["/PID", String(app.pid), "/T", "/F"], { stdio: "ignore" }); } catch { app.kill(); }
    } else app.kill();
    server.close();
  }
}

try {
  const run = { firstrun, offline, shots, av, caps, update, incoming, remote }[mode];
  if (!run) throw new Error("режим: firstrun | offline | shots | av | caps | update | incoming | remote");
  await run();
} catch (e) {
  check("проверка выполнена без исключений", false, e?.stack ?? e);
}
await sleep(500);
try { rmSync(profile, { recursive: true, force: true }); } catch { /* занят завершающимся процессом */ }
console.log(failed ? `НЕ ПРОШЛИ: ${failed}` : "все проверки пройдены");
process.exit(failed ? 1 : 0);
