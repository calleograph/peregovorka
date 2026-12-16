import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { describeMediaError } from "../mediaErrors";
import { levelFromTimeDomain, toneWav, type PreJoin } from "../prejoin";
import { copyText } from "../util";
import { reportEvent } from "../clientEvents";
import { deniedText, HINT_DELAY_MS, inAppBrowser, planFor, type HintPlan } from "../permissionHint";
import MicProbe from "./MicProbe";
import { loadDesktopMedia, openWindowsSound } from "../desktopMedia";
import { preferredDevice, rememberDevice } from "../deviceChoice";
import { desktop } from "../desktop";

type Perm = PermissionState | "unknown";

/** Адрес настроек сайта в браузере пользователя (страницу браузера нельзя открыть из веб-страницы — показываем адрес, его можно скопировать). */
function settingsAddress(): { url: string; name: string } {
  const ua = navigator.userAgent;
  if (/YaBrowser/i.test(ua)) return { url: "browser://settings/content/microphone", name: "Яндекс.Браузер" };
  if (/Edg\//.test(ua)) return { url: "edge://settings/content/microphone", name: "Microsoft Edge" };
  if (/Firefox/i.test(ua)) return { url: "about:preferences#privacy", name: "Firefox" };
  return { url: "chrome://settings/content/microphone", name: "Chrome" };
}

async function queryPerm(name: "microphone" | "camera"): Promise<{ state: Perm; sub?: (cb: (s: Perm) => void) => () => void }> {
  try {
    const st = await navigator.permissions.query({ name: name as PermissionName });
    return { state: st.state, sub: (cb) => { const h = () => cb(st.state); st.addEventListener("change", h); return () => st.removeEventListener("change", h); } };
  } catch { return { state: "unknown" }; }          // браузер не умеет (Safari/Firefox для camera/microphone): узнаем по результату запроса
}

/** Подсказка поверх страницы, пока браузер ждёт ответа на системный запрос доступа: приглушает страницу и показывает, куда смотреть. Исчезает сама, когда запрос решён. */
function PermissionCallout({ plan }: { plan: HintPlan }) {
  return createPortal(
    <div className="perm-scrim">
      <div className={`perm-callout at-${plan.arrow}`} role="alert" aria-live="assertive">
        {plan.arrow !== "none" && (
          <svg className="perm-pointer" viewBox="0 0 48 48" width="76" height="76" aria-hidden>
            <path d="M34 40 L12 14 M12 14 L12 28 M12 14 L26 17" fill="none" stroke="currentColor" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
        <b>{plan.title}</b>
        <p>{plan.text}</p>
      </div>
    </div>, document.body);
}

type Kind = "audioinput" | "audiooutput" | "videoinput";
const NAMES: Record<Kind, string> = { audioinput: "Микрофон", audiooutput: "Динамики", videoinput: "Камера" };

/**
 * Проверка оборудования перед входом: выбор микрофона с живым индикатором уровня, проверка динамиков (короткий тон), выбор камеры с превью.
 * Ничего не отправляется на сервер; выбранные устройства передаются комнате. Вход возможен и без микрофона/камеры (с понятным пояснением).
 */
export default function PreJoinCheck({ cameraAllowed, onChange, previewHost }: { cameraAllowed: boolean; /** Крупная область предпросмотра слева (создаёт PreJoin): картинка камеры выводится туда, а не в маленькое окно карточки. */ previewHost?: HTMLElement | null; onChange: (p: PreJoin & { micOk: boolean; micDenied: boolean }) => void }) {
  const [devices, setDevices] = useState<Record<Kind, MediaDeviceInfo[]>>({ audioinput: [], audiooutput: [], videoinput: [] });
  const [micId, setMicId] = useState("");
  const [speakerId, setSpeakerId] = useState("");
  const [camId, setCamId] = useState("");
  const [camOn, setCamOn] = useState(false);          // поток получен
  const [camStarting, setCamStarting] = useState(false);    // идёт включение: кнопка отвечает сразу, повторные нажатия не создают параллельных запросов
  const [camReady, setCamReady] = useState(false);        // пришёл первый реальный кадр
  const [camMs, setCamMs] = useState<{ gum: number; frame: number } | null>(null);
  const camTicket = useRef(0);                           // номер актуальной операции: устаревший ответ getUserMedia отбрасывается, а его поток освобождается
  const camT0 = useRef(0);
  const micTicket = useRef(0);                           // то же для микрофона: запоздавший getUserMedia не должен оставить поток открытым (иначе браузер держит устройство со старыми настройками обработки звука, и в комнате шумоподавление не переключается)
  const [level, setLevel] = useState(0);
  const [micErr, setMicErr] = useState("");
  const [camErr, setCamErr] = useState("");
  const [micOk, setMicOk] = useState(false);
  const [asked, setAsked] = useState(false);
  const [perm, setPerm] = useState<{ mic: Perm; cam: Perm }>({ mic: "unknown", cam: "unknown" });
  const [copied, setCopied] = useState(false);
  const [toneBusy, setToneBusy] = useState(false);
  const micStream = useRef<MediaStream | null>(null);
  const camStream = useRef<MediaStream | null>(null);
  const video = useRef<HTMLVideoElement>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const raf = useRef(0);
  // Системный запрос браузера «висит», пока пользователь не ответит: считаем незавершённые обращения к устройствам; подсказка появляется, только если ответ не пришёл сразу
  const [pending, setPending] = useState(false);
  const inFlight = useRef(0);
  const hintTimer = useRef(0);
  const track = useCallback(async <T,>(fn: () => Promise<T>): Promise<T> => {
    inFlight.current += 1;
    if (!hintTimer.current) hintTimer.current = window.setTimeout(() => setPending(true), HINT_DELAY_MS);
    try { return await fn(); }
    finally {
      inFlight.current -= 1;
      if (inFlight.current <= 0) { inFlight.current = 0; window.clearTimeout(hintTimer.current); hintTimer.current = 0; setPending(false); }
    }
  }, []);
  useEffect(() => () => window.clearTimeout(hintTimer.current), []);

  const listDevices = useCallback(async () => {
    const all = await navigator.mediaDevices.enumerateDevices().catch(() => [] as MediaDeviceInfo[]);
    setDevices({ audioinput: all.filter((d) => d.kind === "audioinput"), audiooutput: all.filter((d) => d.kind === "audiooutput"), videoinput: all.filter((d) => d.kind === "videoinput") });
  }, []);

  const stopMic = useCallback(() => {
    micTicket.current++;
    cancelAnimationFrame(raf.current);
    micStream.current?.getTracks().forEach((t) => t.stop()); micStream.current = null;
    void ctxRef.current?.close().catch(() => undefined); ctxRef.current = null;
    setMicOk(false); setLevel(0);
  }, []);

  const startMic = useCallback(async (id?: string) => {
    stopMic();
    const ticket = micTicket.current;
    setMicErr("");
    try {
      const stream = await track(() => navigator.mediaDevices.getUserMedia({ audio: id ? { deviceId: { exact: id } } : true }));
      if (ticket !== micTicket.current) { stream.getTracks().forEach((t) => t.stop()); return; }          // за время запроса запустили другой или закрыли проверку: этот поток никому не нужен
      micStream.current = stream;
      const audio = stream.getAudioTracks()[0];
      audio?.addEventListener("ended", () => {
        if (ticket !== micTicket.current) return;
        stopMic(); setMicId("");
        setMicErr("Проверка прервалась. Проверьте подключение микрофона и доступ к нему в браузере.");
      }, { once: true });
      setMicOk(true);
      const used = audio?.getSettings().deviceId;
      if (used && !id) setMicId(used);
      const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AC(); ctxRef.current = ctx;
      const an = ctx.createAnalyser(); an.fftSize = 512;
      ctx.createMediaStreamSource(stream).connect(an);
      const data = new Uint8Array(an.fftSize);
      const tick = () => { an.getByteTimeDomainData(data); setLevel(levelFromTimeDomain(data)); raf.current = requestAnimationFrame(tick); };
      tick();
      await listDevices(); // подписи устройств доступны только после разрешения
    } catch (e) {
      if (ticket !== micTicket.current) return;
      stopMic();
      setMicErr(describeMediaError(e, "mic").message);
    }
  }, [listDevices, stopMic, track]);

  /** Включить (или переключить) камеру. Каждая операция получает номер: пока идёт запрос, новое нажатие/выбор отменяет предыдущую, а запоздавший ответ освобождается — потоки не копятся,
   *  и индикатор камеры гаснет. При переключении прежняя камера работает, пока новая не запустилась; если новая недоступна — остаётся прежняя и показывается причина. */
  const startCam = useCallback(async (id?: string) => {
    const ticket = ++camTicket.current;
    camT0.current = performance.now();
    setCamStarting(true); setCamErr(""); setCamMs(null);
    const prevId = camStream.current?.getVideoTracks()[0]?.getSettings().deviceId;
    try {
      const video: MediaTrackConstraints = { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 }, ...(id ? { deviceId: { exact: id } } : {}) };
      const stream = await track(() => navigator.mediaDevices.getUserMedia({ video }));
      const gum = Math.round(performance.now() - camT0.current);
      if (ticket !== camTicket.current) { stream.getTracks().forEach((t) => t.stop()); return; }       // нажали «выключить» или выбрали другую — этот ответ уже не нужен
      const old = camStream.current;
      camStream.current = stream;
      old?.getTracks().forEach((t) => t.stop());
      const used = stream.getVideoTracks()[0]?.getSettings().deviceId;
      if (used) setCamId(used);
      setCamReady(false); setCamOn(true);
      setCamMs({ gum, frame: 0 });
      void listDevices();
    } catch (e) {
      if (ticket !== camTicket.current) return;
      setCamErr(describeMediaError(e, "camera").message);
      if (camStream.current && prevId) setCamId(prevId);        // прежняя камера продолжает работать — интерфейс остаётся в рабочем состоянии
      else { setCamOn(false); setCamReady(false); }
    } finally {
      if (ticket === camTicket.current) setCamStarting(false);
    }
  }, [listDevices, track]);

  const stopCam = useCallback(() => {
    camTicket.current++;                                         // отменяет возможный незавершённый запрос
    camStream.current?.getTracks().forEach((t) => { t.onended = null; t.stop(); }); camStream.current = null;
    if (video.current) video.current.srcObject = null;
    setCamOn(false); setCamReady(false); setCamStarting(false); setCamMs(null);
  }, []);
  const onFirstFrame = useCallback(() => {
    if (camReady) return;
    const frame = Math.round(performance.now() - camT0.current);
    setCamReady(true);
    const gum = camMs?.gum ?? frame;
    setCamMs({ gum, frame });
    reportEvent("camera_preview", { reason: "first_frame", data: { gum_ms: gum, first_frame_ms: frame } });       // в журнал: сколько заняли getUserMedia и первый кадр
  }, [camReady, camMs]);

  // Состояние разрешений браузера: «запрещено» — повторно getUserMedia не вызываем (браузер всё равно не покажет запрос), даём инструкцию
  useEffect(() => {
    let alive = true; const offs: (() => void)[] = [];
    void (async () => {
      for (const [k, name] of [["mic", "microphone"], ["cam", "camera"]] as const) {
        const r = await queryPerm(name);
        if (!alive) return;
        setPerm((p) => ({ ...p, [k]: r.state }));
        const off = r.sub?.((s) => setPerm((p) => ({ ...p, [k]: s })));
        if (off) offs.push(off);
      }
    })();
    return () => { alive = false; offs.forEach((f) => f()); };
  }, []);

  /** Один клик «Запросить разрешения»: микрофон (проверка уровня) и, если комната допускает камеру, доступ к камере (камера при этом не включается). */
  const requestAll = async (permissions = perm) => {
    setAsked(true);
    const camera = camTicket.current;
    if (permissions.mic !== "denied") await startMic(micId || undefined);
    if (camera === camTicket.current && cameraAllowed && permissions.cam !== "denied" && !camOn && !camStarting) {
      try {
        const stream = await track(() => navigator.mediaDevices.getUserMedia({ video: true }));
        stream.getTracks().forEach(t => t.stop());
        if (camera !== camTicket.current) return;
        setCamErr("");
        await listDevices();
      } catch (e) {
        if (camera === camTicket.current) setCamErr(describeMediaError(e, "camera").message);
      }
    }
  };
  const denied = perm.mic === "denied" || (cameraAllowed && perm.cam === "denied");
  const plan = planFor(navigator.userAgent);
  const inApp = inAppBrowser(navigator.userAgent);
  /** «Проверить снова»: прочитать состояние разрешений заново (после того как пользователь поправил их у адресной строки) и повторить запрос, если он больше не запрещён. */
  const recheck = async () => {
    const ticket = micTicket.current;
    const [mic, cam] = await Promise.all([queryPerm("microphone"), queryPerm("camera")]);
    if (ticket !== micTicket.current) return;
    const permissions = { mic: mic.state, cam: cam.state };
    setPerm(permissions);
    setMicErr(""); setCamErr("");
    await listDevices();
    if (ticket === micTicket.current) await requestAll(permissions);
  };

  // Запомненный выбор пользователя (или, в приложении, «Настройки → Звук и видео») подставляется один раз — когда браузер отдал настоящие
  // идентификаторы устройств (до разрешения они пустые) и пока пользователь сам ничего не выбрал. Идущая проверка переключается на него.
  const picked = useRef<Partial<Record<Kind, boolean>>>({});
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || ![...devices.audioinput, ...devices.audiooutput, ...devices.videoinput].some((d) => d.deviceId)) return;
    restored.current = true;
    void (desktop?.media ? loadDesktopMedia() : Promise.resolve(null)).then(() => {
      const mic = preferredDevice("audioinput", devices.audioinput), spk = preferredDevice("audiooutput", devices.audiooutput), cam = preferredDevice("videoinput", devices.videoinput);
      if (mic && !picked.current.audioinput) {
        setMicId(mic);
        if (micStream.current && micStream.current.getAudioTracks()[0]?.getSettings().deviceId !== mic) void startMic(mic);
      }
      if (spk && !picked.current.audiooutput) setSpeakerId(spk);
      if (cam && !picked.current.videoinput) {
        setCamId(cam);
        if (camStream.current && camStream.current.getVideoTracks()[0]?.getSettings().deviceId !== cam) void startCam(cam);
      }
    });
  }, [devices, startMic, startCam]);
  const pick = (kind: Kind, id: string) => { picked.current[kind] = true; void rememberDevice(kind, id, devices[kind]); };
  useEffect(() => { void listDevices(); return () => { stopMic(); camTicket.current++; camStream.current?.getTracks().forEach((t) => t.stop()); camStream.current = null; }; }, [listDevices, stopMic]);
  // подключили или отключили устройство: список обновляется; если пропала камера, которая сейчас включена, — выключаем её и говорим об этом
  useEffect(() => {
    const md = navigator.mediaDevices;
    if (!md?.addEventListener) return;
    const on = async () => {
      const all = await md.enumerateDevices().catch(() => [] as MediaDeviceInfo[]);
      setDevices({ audioinput: all.filter((d) => d.kind === "audioinput"), audiooutput: all.filter((d) => d.kind === "audiooutput"), videoinput: all.filter((d) => d.kind === "videoinput") });
      const used = camStream.current?.getVideoTracks()[0]?.getSettings().deviceId;
      if (used && !all.some((d) => d.kind === "videoinput" && d.deviceId === used)) { stopCam(); setCamErr("Камера отключена от компьютера. Выберите другую или включите снова."); }
    };
    md.addEventListener("devicechange", on);
    return () => md.removeEventListener("devicechange", on);
  }, [stopCam]);
  useEffect(() => { if (video.current) video.current.srcObject = camOn ? camStream.current : null; }, [camOn, camId, previewHost]);
  useEffect(() => { onChange({ micId: micId || undefined, speakerId: speakerId || undefined, camId: camId || undefined, camOn, micOk, micDenied: perm.mic === "denied" }); }, [micId, speakerId, camId, camOn, micOk, perm.mic, onChange]);

  const playTone = async () => {
    setToneBusy(true);
    try {
      const url = URL.createObjectURL(new Blob([toneWav() as BlobPart], { type: "audio/wav" }));
      const a = new Audio(url);
      const sink = (a as HTMLAudioElement & { setSinkId?: (id: string) => Promise<void> }).setSinkId;
      if (speakerId && sink) await sink.call(a, speakerId).catch(() => undefined);
      a.onended = () => { URL.revokeObjectURL(url); setToneBusy(false); };
      await a.play();
    } catch { setToneBusy(false); }
  };

  const canSink = "setSinkId" in HTMLMediaElement.prototype;
  const bars = 16;
  const needsAccess = (!micOk && perm.mic !== "granted") || (cameraAllowed && !camOn && perm.cam !== "granted" && perm.cam !== "denied");
  const micState = perm.mic === "denied" ? "запрещён" : micOk || perm.mic === "granted" ? "разрешён" : "не разрешён";
  const camState = perm.cam === "denied" ? "запрещена" : camOn || perm.cam === "granted" ? "разрешена" : "не разрешена";
  return (
    <div className="precheck" role="group" aria-label="Проверка оборудования — по желанию">
      {inApp && <div className="alert warn pc-wide" role="alert">Ссылка открыта во встроенном браузере {inApp}: микрофон и камера в нём часто не работают. Откройте её в Safari или Chrome (меню «⋯» → «Открыть в браузере») или в приложении Peregovorka.</div>}
      {denied && (
        <div className="alert error small pc-wide" role="alert">
          <b>{deniedText(perm.mic === "denied", cameraAllowed && perm.cam === "denied")}</b>
          <div className="pc-btns" style={{ marginTop: 6 }}>
            <button type="button" className="btn mini primary" onClick={() => void recheck()}>Проверить снова</button>
            <button type="button" className="btn mini" onClick={async () => { setCopied(await copyText(settingsAddress().url)); }}>{copied ? "Скопировано — вставьте в адресную строку" : `Скопировать адрес настроек (${settingsAddress().name})`}</button>
          </div>
        </div>
      )}
      <div className="pc-card pc-perm">
        <div className="pc-h"><b>Разрешения</b><span className="pc-note">по желанию</span></div>
        <p className="pc-p">Разрешите доступ к микрофону{cameraAllowed ? " и камере" : ""}, чтобы проверить оборудование.</p>
        <div className="pc-pills">
          <span className={`pill ${perm.mic === "granted" || micOk ? "live" : ""}`}>Микрофон: {micState}</span>
          {cameraAllowed && <span className={`pill ${perm.cam === "granted" || camOn ? "live" : ""}`}>Камера: {camState}</span>}
        </div>
        {perm.mic !== "denied" && (needsAccess || !micOk) && (
          <div className="pc-btns">
            <button type="button" className="btn mini primary" onClick={() => void requestAll()}>
              {needsAccess ? "Разрешить доступ" : "Проверить устройства"}
            </button>
          </div>
        )}
      </div>

      <div className="pc-card">
        <div className="pc-h"><b>{NAMES.audioinput}</b>{micOk && <span className="badge ok">работает</span>}</div>
        <select aria-label={NAMES.audioinput} value={micId} onChange={(e) => { setMicId(e.target.value); pick("audioinput", e.target.value); void startMic(e.target.value); }} disabled={!devices.audioinput.length}>
          {!devices.audioinput.length && <option value="">Микрофон не найден</option>}
          {devices.audioinput.map((d, i) => <option key={d.deviceId || i} value={d.deviceId}>{d.label || `${NAMES.audioinput} ${i + 1}`}</option>)}
        </select>
        <div className="level" role="meter" aria-label="Уровень микрофона" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(level * 100)}>
          {Array.from({ length: bars }, (_, i) => <span key={i} className={i < Math.round(level * bars) ? (i > bars * 0.8 ? "hot" : "on") : ""} />)}
        </div>
        <div className="pc-btns">
          {!asked || !micOk
            ? <button type="button" className="btn mini" disabled={perm.mic === "denied"} onClick={() => { setAsked(true); void startMic(micId || undefined); }}>Проверить микрофон</button>
            : <span className="pc-hint">Скажите что-нибудь — полоса должна двигаться.</span>}
        </div>
        {micErr && <div className="alert error small" role="alert">{micErr} Войти можно и без микрофона.
          {desktop?.openSoundSettings && <div className="pc-btns" style={{ marginTop: 6 }}><button type="button" className="btn mini" onClick={() => void openWindowsSound("mic-classic")}>Открыть настройки микрофона Windows</button></div>}</div>}
        <MicProbe />
      </div>

      {cameraAllowed && (
        <div className="pc-card">
          <div className="pc-h"><b>{NAMES.videoinput}</b>{camStarting ? <span className="badge warn">включаем…</span> : camOn && camReady ? <span className="badge ok">включена{camMs?.frame ? ` · ${(camMs.frame / 1000).toFixed(1)} с` : ""}</span> : camOn ? <span className="badge warn">ждём кадр…</span> : <span className="badge">выключена</span>}</div>
          <select aria-label={NAMES.videoinput} title={devices.videoinput.find((d) => d.deviceId === camId)?.label} value={camId} onChange={(e) => { setCamId(e.target.value); pick("videoinput", e.target.value); if (camOn || camStarting) void startCam(e.target.value); }} disabled={!devices.videoinput.length}>
            {!devices.videoinput.length && <option value="">Камера не обнаружена</option>}
            {devices.videoinput.map((d, i) => <option key={d.deviceId || i} value={d.deviceId}>{d.label || `${NAMES.videoinput} ${i + 1}`}</option>)}
          </select>
          <div className="pc-btns">
            {camStarting && !camOn
              ? <><button type="button" className="btn mini" disabled aria-busy="true"><i className="spin" aria-hidden /> Включаем камеру…</button>
                  <button type="button" className="btn mini ghost" onClick={stopCam}>Отмена</button></>
              : camOn
                ? <button type="button" className="btn mini" onClick={stopCam}>Выключить камеру</button>
                : <button type="button" className="btn mini" disabled={!devices.videoinput.length} onClick={() => void startCam(camId || undefined)}>Проверить камеру</button>}
            {!devices.videoinput.length && <span className="pc-hint">Камера не обнаружена. Войти можно без видео.</span>}
          </div>
          {camErr && <div className="alert error small" role="alert">{camErr}</div>}
        </div>
      )}

      <div className="pc-card">
        <div className="pc-h"><b>{NAMES.audiooutput}</b></div>
        <select aria-label={NAMES.audiooutput} title={devices.audiooutput.find((d) => d.deviceId === speakerId)?.label} value={speakerId} onChange={(e) => { setSpeakerId(e.target.value); pick("audiooutput", e.target.value); }} disabled={!canSink || !devices.audiooutput.length}>
          {(!canSink || !devices.audiooutput.length) && <option value="">По умолчанию</option>}
          {canSink && devices.audiooutput.map((d, i) => <option key={d.deviceId || i} value={d.deviceId}>{d.label || `${NAMES.audiooutput} ${i + 1}`}</option>)}
        </select>
        <div className="pc-btns">
          <button type="button" className="btn mini" onClick={() => void playTone()} disabled={toneBusy}>{toneBusy ? "Играет…" : "Проверить динамики"}</button>
          {!canSink && <span className="pc-hint">Звук пойдёт на устройство по умолчанию.</span>}
        </div>
      </div>

      {pending && <PermissionCallout plan={plan} />}
      {previewHost && cameraAllowed && createPortal(
        <div className={`pj-video ${camReady ? "on" : "off"}${perm.cam === "denied" && !camOn ? " blocked" : ""}`}>
          <video ref={video} className="pj-video-el" autoPlay playsInline muted aria-label="Предпросмотр камеры" hidden={!camOn} onPlaying={onFirstFrame} onLoadedData={onFirstFrame} />
          {!camReady && (
            <div className="pj-video-ph" role="status">
              <b role="status">{camStarting || camOn ? "Включаем камеру…" : perm.cam === "denied" ? "Доступ к камере запрещён" : !devices.videoinput.length ? "Камера не обнаружена" : "Камера выключена"}</b>
              <span>{camStarting || camOn ? "Первый кадр появится через мгновение." : perm.cam === "denied" ? "Вы можете войти без видео." : !devices.videoinput.length ? "Войти можно без видео." : "Нажмите «Проверить камеру», чтобы увидеть себя до входа."}</span>
            </div>
          )}
        </div>, previewHost)}
    </div>
  );
}
