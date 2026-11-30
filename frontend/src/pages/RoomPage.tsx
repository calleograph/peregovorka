import { InviteEmployee } from "../calls/InviteEmployee";
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import MeetingClock from "../components/MeetingClock";
import { useNavigate, useParams } from "react-router-dom";
import { ConnectionState, DisconnectReason, ExternalE2EEKeyProvider, LogLevel, Participant, Room as LkRoom, RoomEvent, Track, TrackEvent, createLocalAudioTrack, isE2EESupported, setLogLevel, type LocalAudioTrack, type LocalVideoTrack } from "livekit-client";
import { describeConnection, describeProbe, failStage, probeSignal, redactSecrets, safeUrl, type FailStage, type SignalProbe } from "../lkDiag";
import { LiveDialog, showLiveQuestions, useLive } from "../components/LiveControl";
import { api, ApiError, leaveOnUnload, renewClientId, type GuestJoinInfo, type HandInfo, type JoinInfo, type Room, type VideoState } from "../api";
import Whiteboard from "../board/Whiteboard";
import PreJoin from "../components/PreJoin";
import ParticipantCardDialog from "../components/room/ParticipantCardDialog";
import { applyLocalMute, isSilenced, loadLocalMuted, sameUser, saveLocalMuted, toggleLocalMute } from "../localMute";
import { idleMinutes, useIdleEnd } from "../idleEnd";
import { handSoundEnabled, playHandSound, setHandSoundEnabled } from "../handSound";
import ConnectProgress from "../components/room/ConnectProgress";
import { ParticipantTile, ScreenStage, moderationItems, pipSupported, toggleFullscreen, togglePip, type PView, type TileActions } from "../components/room/Tiles";
import StageView from "../components/room/StageView";
import { useAutoPip } from "../components/room/AutoPip";
import { useContextMenu, type MenuItem } from "../components/ContextMenu";
import { useMeetingStage, type StageSource } from "../stage/useMeetingStage";
import { LAYOUTS, MAX_PINS, MOBILE_W, stripOrder, type StageItem } from "../stage/stageModel";
import { Icon } from "../components/Icons";
import RoundButton from "../components/room/RoundButton";
import { ConfirmDialog } from "../components/Dialogs";
import DevicePanel from "../components/DevicePanel";
import TranscriptPanel from "../components/TranscriptPanel";
import { FreezeDetector, JoinTimeline, RateMeter, metricsBody, publisherStats, newInstanceId, reportEvent, reportRoomPhase, reportScreenPhase, sampleRoom, type RoomPhase, type ScreenPhase, type Snapshot, type Stage } from "../diagnostics";
import { buildRoomOptions } from "../roomOptions";
import { captureOptions, loadMicPrefs, saveMicPrefs, type MicPrefs } from "../micPrefs";
import { MicGuard, type MicGuardState } from "../micGuard";
import { applyNoiseMode, NOISE_HINT, NOISE_LABEL, NOISE_MODES } from "../audio/noiseMode";
import { LEVELS, LEVEL_LABEL } from "../quality/adaptive";
import { inDesktopClient } from "../clientInfo";
import { QualityManager, type QualityState } from "../quality/manager";
import RoomIcon from "../components/RoomIcon";
import { transcriptionStoppedText } from "../recordingNotice";
import { stepNet, type NetRaw, type NetShown } from "../quality/tileNet";
import SignalBars from "../components/SignalBars";
import { signalOf } from "../quality/signal";
import ProtectionBadge from "../components/ProtectionBadge";
import { collectAll } from "../clientInfo";
import type { LiveEvent, SocketStatus } from "../liveSocket";
import { LiveBus, backoffDelay } from "../liveSocket";
import { copyText, fileBase as fileBaseName, TEMP_LINK_HINT } from "../util";
import { tileName } from "../phone";
import { setActiveMeeting } from "../activeMeeting";
import { setPreJoin, takePreJoin, type PreJoin as PreJoinHw } from "../prejoin";
import { joinMode, wantMicOnJoin } from "../prejoinMode";
import { describeMediaError, isDeviceBusyError, isTransientConnectError, SCREEN_STOP_TEXT, type MediaAction, type ScreenStopReason } from "../mediaErrors";
import { PROFILE_LABELS, PROFILE_ORDER, applyProfileLive, ecoReport, loadProfile, measureScreen, saveProfile, screenShareOptions, type ScreenProfile } from "../screenShare";
import AudiencePanel from "../components/room/AudiencePanel";
import { audienceLabel, sameList, splitStage } from "../presentation";
import { desktopState, onDesktopCommand } from "../desktop";

// диалог настроек нужен только руководителю — грузится по требованию (вместе с общим для администрирования выбором доступа)
const RoomManageDialog = lazy(() => import("../components/RoomManageDialog"));
const MeetingSettingsDialog = lazy(() => import("../components/MeetingSettingsDialog"));
const PhoneDialog = lazy(() => import("../components/PhoneDialog"));
const LiveDiagPanel = lazy(() => import("../livediag/LiveDiagPanel"));

type CtlKey = "mic" | "cam" | "screen" | "rec" | "vid" | "tr" | "device" | "audio" | "general";
type CtlErrors = Partial<Record<CtlKey, string>>;

// Библиотека звонков на уровне info пишет в консоль адрес подключения целиком (с токеном доступа и большим join_request) — оставляем только предупреждения.
/** Все места для показа экрана заняты (сервер держит не больше пяти одновременных показов, при «только один показывающий» — один). */
const sharesFullText = (max: number) => max <= 1 ? "Сейчас экран уже показывает другой участник: администратор разрешил только один показ одновременно (Админ → Демонстрация экрана). Показать свой можно, когда он завершит показ."
  : `Сейчас экран показывают ${max} участников — это предел. Место освободится, как только кто-то завершит показ.`;
setLogLevel(LogLevel.warn);

const ALL_SOURCES = ["microphone", "camera", "screen_share", "screen_share_audio"];
const MAX_REJOIN = 6;
/** Корзина участника 0..19 по идентификатору: стабильна, не требует случайных чисел. */
const statBucket = (identity: string): number => { let h = 0; for (let i = 0; i < identity.length; i++) h = (h * 31 + identity.charCodeAt(i)) >>> 0; return h % 20; };
const REFRESH_MS = 60;         // события звонка (вход, выход, дорожки, говорящий) сливаются в одно обновление списка: при сотнях участников — не по перерисовке на каждое
const PVIEW_KEYS = ["identity", "name", "local", "mic", "cam", "screen", "speaking", "participant", "netKey"] as const;
const MAX_CONNECT_TRIES = 3;   // первое подключение: до 3 попыток при сетевых/ICE-сбоях
const sleep = (ms: number) => new Promise<void>((r) => window.setTimeout(r, ms));
const TW_MIN = 240, TW_MAX = 760, TW_DEFAULT = 300;
const lsGet = (k: string): string | null => { try { return localStorage.getItem(k); } catch { return null; } };
const lsSet = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };
const clamp = (n: number, a: number, b: number) => Math.min(b, Math.max(a, n));

/** Ошибка действия — рядом с той кнопкой, которая её вызвала; действие («Повторить») — в том же сообщении, а не отдельным блоком поверх него. */
function Ctl({ error, extra, onClose, children }: { error?: string; extra?: React.ReactNode; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="ctl">
      {children}
      {(error || extra) && (
        <div className="ctl-err" role="alert">
          <div className="ctl-err-body">{error && <span>{error}</span>}{extra}</div>
          {error && <button className="x" onClick={onClose} aria-label="Закрыть сообщение">×</button>}
        </div>
      )}
    </div>
  );
}

/** Гостевой вход: сессия уже создана страницей гостя (имя, проверка оборудования); здесь — сама комната без административных функций. */
export interface GuestSession { info: GuestJoinInfo; onLeft: (why: "left" | "ended") => void }

function qualityTitle(q: QualityState): string {
  const conn: Record<string, string> = { excellent: "отличное", good: "хорошее", poor: "плохое", lost: "потеряно", unknown: "неизвестно" };
  const parts = [`Соединение: ${conn[q.conn] ?? q.conn}`, `видео: ${LEVEL_LABEL[q.level].toLowerCase()}${q.manual ? " (выбрано вручную)" : " (автоматически)"}`];
  if (q.limited) parts.push(`ограничение: ${q.limited === "bandwidth" ? "канал" : q.limited === "cpu" ? "процессор" : q.limited}`);
  if (q.lossPct !== undefined) parts.push(`потери ${q.lossPct.toFixed(1)}%`);
  if (q.rttMs !== undefined) parts.push(`задержка ${Math.round(q.rttMs)} мс`);
  if (q.cameraSuspended) parts.push(q.manual && q.level === "off" ? "камера выключена: режим «Только звук»" : "камера отключена из-за канала — звук продолжается");
  return parts.join(" · ") + ". Звук всегда в приоритете.";
}

export default function RoomPage({ guest, selfName, roomIdOverride, roomInfo, expectedMeeting, answeredCall }: { expectedMeeting?: string; answeredCall?: boolean; guest?: GuestSession; selfName?: string; roomIdOverride?: string; roomInfo?: Room | null }) {
  const { roomId: routeRoomId = "" } = useParams();
  // адрес в строке — технический идентификатор комнаты; для запросов к серверу RoomRoute передаёт её UUID
  const roomId = guest ? guest.info.room.id : (roomIdOverride ?? routeRoomId);
  const navigate = useNavigate();
  const bus = useMemo(() => new LiveBus(), []);
  const [boardMounted, setBoardMounted] = useState(false);
  const [boardOpen, setBoardOpen] = useState(false);
  const [boardNews, setBoardNews] = useState<string | null>(null);
  const [chatSignal, setChatSignal] = useState(0);
  const firstJoinRef = useRef(true);
  const guestRef = useRef(guest);
  guestRef.current = guest;
  const [join, setJoin] = useState<JoinInfo | null>(null);
  const [needPassword, setNeedPassword] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [ended, setEnded] = useState(false);
  const [recording, setRecording] = useState(false);          // идёт запись аудио
  const [video, setVideo] = useState<VideoState | null>(null);   // видеозапись встречи (отдельно от аудио)
  const liveRef = useRef(false);
  const wasLive = useRef(false);                             // панель вопросов остаётся и после эфира: ведущий успевает дочитать
  const lv = useLive(guest ? null : join?.meeting_id);       // прямой эфир (трансляция) встречи; гостю запрос закрыт (401 выбросил бы его из встречи как «ссылка отозвана»)
  if (lv.state?.live) wasLive.current = true;
  liveRef.current = !!lv.state?.live;
  const [liveOpen, setLiveOpen] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);
  const [liveFlag, setLiveFlag] = useState(false);               // «идёт эфир» по событию: гости состояние эфира запросить не могут, а метку видят
  const liveRefresh = useRef(lv.refresh);
  liveRefresh.current = lv.refresh;
  const [transcribing, setTranscribing] = useState(true);     // идёт транскрибация (по умолчанию всегда)
  const [sources, setSources] = useState<string[]>(ALL_SOURCES);   // что разрешено публиковать (сервер выдаёт в токене)
  const [hands, setHands] = useState<HandInfo[]>([]);                      // очередь поднятых рук (раньше поднявший — выше)
  // «Заглушить для себя»: только на этом устройстве; не серверный mute, права не нужны; держится до конца встречи (в том числе при переподключении)
  const [localMuted, setLocalMuted] = useState<Set<string>>(() => new Set());
  const localMutedRef = useRef<Set<string>>(localMuted);
  // «Звук выкл.»: общее отключение воспроизведения встречи только у себя; микрофон и остальные участники не затрагиваются
  const [soundOff, setSoundOff] = useState(false);
  const soundOffRef = useRef(false);
  const toggleSound = useCallback(() => {
    soundOffRef.current = !soundOffRef.current; setSoundOff(soundOffRef.current);
    applyLocalMute(audioBox.current, localMutedRef.current, roomRef.current?.localParticipant.identity ?? "", soundOffRef.current);
  }, []);
  const toggleLocalMuted = useCallback((identity: string) => {
    const next = toggleLocalMute(localMutedRef.current, identity);
    localMutedRef.current = next; setLocalMuted(next);
    applyLocalMute(audioBox.current, next, roomRef.current?.localParticipant.identity ?? "", soundOffRef.current);
    if (meetingRef.current) saveLocalMuted(meetingRef.current, next);
  }, []);
  const meetingId = join?.meeting_id;
  useEffect(() => {
    if (!meetingId) return;
    const saved = loadLocalMuted(meetingId);                  // после перезагрузки страницы во время встречи заглушённые остаются заглушёнными
    localMutedRef.current = saved; setLocalMuted(saved); applyLocalMute(audioBox.current, saved, roomRef.current?.localParticipant.identity ?? "", soundOffRef.current);
  }, [meetingId]);
  const [cardOf, setCardOf] = useState<{ identity: string; name: string; role?: string } | null>(null);
  const [handSound, setHandSound] = useState(handSoundEnabled);
  const [pubAllowed, setPubAllowed] = useState(true);      // у звонка есть право публикации (у зрителя презентации — нет; слово расширяет его на сервере, уже после подключения)
  const floorRevokedAt = useRef(0);        // когда у нас забрали слово: короткое отключение сервером звонков после этого — штатное, комната входит заново зрителем
  const dupRejoinAt = useRef(0);           // когда в последний раз перезашли после DUPLICATE_IDENTITY (повторно за 30 с — показываем сообщение, а не крутим цикл)
  const [floorIds, setFloorIds] = useState<Set<string>>(() => new Set());   // кому сейчас дано слово
  const [leaderIds, setLeaderIds] = useState<Set<string>>(() => new Set());
  const [canBoard, setCanBoard] = useState(true);
  const [canViewBoard, setCanViewBoard] = useState(true);       // при уровне «доска только у руководителей» остальные её не видят
  const [boardFocus, setBoardFocus] = useState(false);       // личный режим «Развернуть доску»: вся площадь окна, правая панель скрыта (панель остаётся смонтированной — канал событий не рвётся)
  const [devPop, setDevPop] = useState<{ left: number; bottom: number } | null>(null);
  const [manageOpen, setManageOpen] = useState(false);
  const [meetingSettingsOpen, setMeetingSettingsOpen] = useState(false);
  const [phoneOpen, setPhoneOpen] = useState(false);
  const [asrReady, setAsrReady] = useState(true);
  const [participants, setParticipants] = useState<PView[]>([]);
  // Аватарки участников: один запрос при входе и ещё один, когда в комнате появляется кто-то новый (без постоянных опросов); сбой не мешает комнате — остаются инициалы.
  // Все хуки комнаты обязаны стоять ВЫШЕ ранних return (join ещё null при первом рисовании), иначе React падает: «rendered more hooks than during the previous render».
  const [avatars, setAvatars] = useState<Record<string, string>>({});
  const presentationRoom = !!join?.client.presentation;
  const amLeader = !!join?.client.can_manage;
  // Сцена и список зрителей: в презентационной комнате плитки только у руководителей, тех, кому дали слово, и у тех, кто публикует; остальные — строки списка.
  const split = useMemo(() => splitStage(participants.map((p) => ({ ...p, floor: floorIds.has(p.identity), leader: leaderIds.has(p.identity) || (p.local && amLeader) })), presentationRoom),
                        [participants, floorIds, leaderIds, presentationRoom, amLeader]);
  const audienceView = useMemo(() => {
    const order = new Map(hands.map((h, i) => [h.identity, i + 1] as const));
    return split.audience.map((p) => ({ ...p, hand: order.has(p.identity), handOrder: order.get(p.identity) })) as PView[];
  }, [split, hands]);
  const [audOpen, setAudOpen] = useState(false);
  const avatarKey = useMemo(() => split.stage.map((p) => p.identity).sort().join(","), [split]);        // аватарки нужны тем, у кого есть плитка: приход зрителя запрос не вызывает
  useEffect(() => {
    if (guest || !meetingId) return;
    const t = window.setTimeout(() => { void api.meetingAvatars(meetingId).then(setAvatars).catch(() => undefined); }, 600);
    return () => window.clearTimeout(t);
  }, [guest, meetingId, avatarKey]);
  const [state, setState] = useState<ConnectionState>(ConnectionState.Disconnected);
  const [stage, setStage] = useState<Stage>("prepare");
  const [, setTick] = useState(0);
  const [confirmEnd, setConfirmEnd] = useState(false);
  const [confirmOffAir, setConfirmOffAir] = useState(false);
  const [airBusy, setAirBusy] = useState(false);
  const [ctlErr, setCtlErr] = useState<CtlErrors>({});
  const [withAudio, setWithAudio] = useState(false);
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [rejoin, setRejoin] = useState<{ attempt: number } | null>(null);
  const [, setSocket] = useState<SocketStatus>({ state: "connecting", attempt: 0 });
  const [, setSnapshot] = useState<Snapshot | null>(null);          // статистика уходит в журнал сервера; в комнате её не показываем — диагностика во «Встречи» администратора
  const [, setLog] = useState<string[]>([]);
  const [tw, setTw] = useState(() => clamp(Number(lsGet("room.tw")) || TW_DEFAULT, TW_MIN, TW_MAX));
  // Широкое окно — запомненный выбор; узкое (≤1000 px) — панель выезжает поверх сцены, поэтому по умолчанию свёрнута и не наследует «развёрнуто» с широкого окна. Выбор в узком окне не запоминается.
  const [tCollapsed, setTCollapsed] = useState(() => { const v = lsGet("room.tcollapsed"); return window.innerWidth <= 1000 ? true : v === null ? false : v === "1"; });
  const tCollapsedRef = useRef(tCollapsed);
  tCollapsedRef.current = tCollapsed;
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 1000px)");
    const on = () => { if (mq.matches) setTCollapsed(true); else { const v = lsGet("room.tcollapsed"); setTCollapsed(v === "1"); } };
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  // высота панели управления нужна выезжающей панели: она заканчивается над кнопками управления, а не закрывает их
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>(".controls.rbar");
    if (!bar) return;
    const set = () => document.body.style.setProperty("--rbar-h", `${Math.ceil(bar.getBoundingClientRect().height) + 12}px`);
    set();
    const ro = new ResizeObserver(set); ro.observe(bar);
    return () => { ro.disconnect(); document.body.style.removeProperty("--rbar-h"); };
  }, [stage]);                                                                                                             // eslint-disable-line react-hooks/exhaustive-deps
  const [redirectIn, setRedirectIn] = useState<number | null>(null);
  const [asrLost, setAsrLost] = useState(false);
  const [, setRoomsCreated] = useState(0);
  const [, setInstance] = useState("");
  const [micPrefs, setMicPrefs] = useState<MicPrefs>(() => loadMicPrefs());
  const qualityRef = useRef<QualityManager | null>(null);
  const e2eeWorkerRef = useRef<Worker | null>(null);
  const [e2eeActive, setE2eeActive] = useState(false);
  const [quality, setQuality] = useState<QualityState | null>(null);
  const [micFail, setMicFail] = useState<"busy" | "denied" | "other" | null>(null);
  const [notice, setNotice] = useState<{ kind: "info" | "ok" | "warn"; text: string } | null>(null);
  const [welcome, setWelcome] = useState<string | null>(null);
  const lastMicToggle = useRef(0);
  const [connectTry, setConnectTry] = useState<{ attempt: number; max: number } | null>(null);
  // Сцена встречи: раскладка отделена от медиа (LiveKit) и от модерации (сервер); см. stage/stageModel.ts
  const [mobile, setMobile] = useState(() => typeof window.matchMedia === "function" && window.matchMedia(`(max-width: ${MOBILE_W}px)`).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(`(max-width: ${MOBILE_W}px)`);
    const on = () => setMobile(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  useEffect(() => {
    if (!join) return;
    document.body.classList.add("in-room");
    const hdr = document.querySelector("header.topbar");
    const set = () => { if (hdr) document.documentElement.style.setProperty("--hdr", `${Math.round(hdr.getBoundingClientRect().height)}px`); };
    set();
    let raf = 0;
    const ro = hdr ? new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(set); }) : null;
    if (hdr) ro?.observe(hdr);
    return () => { cancelAnimationFrame(raf); document.body.classList.remove("in-room"); document.documentElement.style.removeProperty("--hdr"); ro?.disconnect(); };
  }, [join]);
  const stageSources: StageSource[] = useMemo(() => split.stage.map((p) => ({ identity: p.identity, name: p.name, local: p.local, screen: p.screen, speaking: p.speaking })), [split]);
  const st = useMeetingStage({ meetingId, sources: stageSources, boardOpen, canViewBoard, mobile });
  const focusOn = boardFocus && st.boardItem && !ended;
  useEffect(() => { document.body.classList.toggle("board-focus", focusOn); return () => document.body.classList.remove("board-focus"); }, [focusOn]);
  const [shareBlocked, setShareBlocked] = useState<Set<string>>(() => new Set());
  const menu = useContextMenu();         // меню «Макет» и плитки доски (то же единое меню, что и у плиток участников)
  useEffect(() => { if (st.boardItem) setBoardMounted(true); }, [st.boardItem]);     // ведущий показал доску всем — редактор нужен и тем, кто её не открывал

  const roomRef = useRef<LkRoom | null>(null);
  const audioBox = useRef<HTMLDivElement>(null);
  const meetingRef = useRef<string | null>(null);
  const infoRef = useRef<JoinInfo | null>(null);
  const timeline = useRef(new JoinTimeline());
  const meter = useRef(new RateMeter());
  const pwRef = useRef<string | undefined>(undefined);
  const userStopRef = useRef(false);
  const screenIntendedRef = useRef(false);
  const screenStoppedOnceRef = useRef(false);
  const micWantedRef = useRef(false);
  const leavingRef = useRef(false);
  const endedRef = useRef(false);
  const rejoinTimer = useRef<number | undefined>(undefined);
  const joinReportedRef = useRef(false);
  const instanceRef = useRef("");
  const prepMicRef = useRef<Promise<LocalAudioTrack | Error> | null>(null);
  const freezeRef = useRef(new FreezeDetector(3));
  const asrWasReadyRef = useRef(false);
  const signalReachedRef = useRef(false);   // в текущей попытке сигнальное соединение (WebSocket) установилось — значит, дальше этап ICE

  const dlog = useCallback((msg: string) => {
    setLog((l) => [...l.slice(-79), `${new Date().toLocaleTimeString("ru-RU")}  ${redactSecrets(msg, 300)}`]);
  }, []);
  const setErr = useCallback((k: CtlKey, msg?: string) => setCtlErr((e) => ({ ...e, [k]: msg })), []);
  /** Жизненный цикл Room: каждая фаза — в журнал комнаты и на сервер с идентификатором объекта (видно, создан ли НОВЫЙ Room). */
  const phase = useCallback((ph: RoomPhase, extra = "") => {
    reportRoomPhase(ph, instanceRef.current, meetingRef.current ?? undefined, extra);
    dlog(`[${ph}] instance=${instanceRef.current}${extra ? ` ${extra}` : ""}`);
  }, [dlog]);
  const screenPhase = useCallback((ph: ScreenPhase, extra = "") => {
    reportScreenPhase(ph, instanceRef.current, meetingRef.current ?? undefined, extra);
    dlog(`[${ph}]${extra ? ` ${extra}` : ""}`);
  }, [dlog]);

  const refreshNow = useCallback(() => {
    const r = roomRef.current;
    if (!r) return;
    const all: Participant[] = [r.localParticipant, ...Array.from(r.remoteParticipants.values())];
    const now = Date.now(), nets = netRef.current;
    const next: PView[] = all.map((p) => {
      const raw = (p.isLocal && r.state !== ConnectionState.Connected ? "lost" : p.connectionQuality) as NetRaw;     // своё переподключение — «нет связи»
      const net = stepNet(nets.get(p.identity), raw, now);
      nets.set(p.identity, net);
      return {
        identity: p.identity, name: tileName(p.identity, p.name, p.attributes), local: p.isLocal, mic: p.isMicrophoneEnabled, cam: p.isCameraEnabled,
        screen: p.isScreenShareEnabled, speaking: p.isSpeaking, participant: p, net, netKey: `${net.level}${net.lost ? "x" : ""}`,
      };
    });
    setParticipants((prev) => (sameList(prev, next, PVIEW_KEYS) ? prev : next));        // ничего не изменилось — состояние прежнее, перерисовки нет
  }, []);
  const netRef = useRef(new Map<string, NetShown>());
  const refreshTimer = useRef<number | undefined>(undefined);
  const refresh = useCallback(() => {
    if (refreshTimer.current !== undefined) return;
    refreshTimer.current = window.setTimeout(() => { refreshTimer.current = undefined; refreshNow(); }, REFRESH_MS);
  }, [refreshNow]);
  // сглаживание индикаторов связи по времени (3 с / 8 с / 15 с): один лёгкий пересчёт раз в 2 с, перерисовка — только если уровень на какой-то плитке сменился
  useEffect(() => {
    if (state !== ConnectionState.Connected) return;
    const t = window.setInterval(refresh, 2000);
    return () => window.clearInterval(t);
  }, [state, refresh]);

  /** Ошибка действия с устройством: конкретная причина у кнопки + запись в журнал сервера. */
  const fail = useCallback((action: MediaAction, key: CtlKey, event: string, e: unknown) => {
    const info = describeMediaError(e, action);
    if (!info.benign) setErr(key, info.message);
    dlog(`${action}: ${info.reason}${info.benign ? " (отмена пользователем)" : ""} — ${String((e as Error)?.message ?? e).slice(0, 140)}`);
    if (!info.benign) reportEvent(event, { meetingId: meetingRef.current ?? undefined, reason: info.reason, detail: String((e as Error)?.message ?? e) });
    return info;
  }, [dlog, setErr]);

  const stopScreenBookkeeping = useCallback((reason: ScreenStopReason) => {
    if (!screenIntendedRef.current && reason !== "user_button") return;
    screenIntendedRef.current = false;
    screenStoppedOnceRef.current = true;
    userStopRef.current = false;
    const mid = meetingRef.current ?? undefined;
    reportEvent("screen_track_unpublished", { meetingId: mid, reason });
    if (reason === "browser_stop") reportEvent("screen_share_ended_by_browser", { meetingId: mid, reason });
    else reportEvent("screen_share_stopped", { meetingId: mid, reason });
    dlog(`экран остановлен: ${reason}`);
    if (reason !== "user_button") setErr("screen", SCREEN_STOP_TEXT[reason]);
  }, [dlog, setErr]);

  const teardown = useCallback(async (notify: boolean) => {
    leavingRef.current = true;
    window.clearTimeout(rejoinTimer.current);
    window.clearTimeout(refreshTimer.current); refreshTimer.current = undefined;
    window.clearTimeout(floorTimer.current); floorTimer.current = undefined;
    const r = roomRef.current;
    roomRef.current = null;
    qualityRef.current?.stop(); qualityRef.current = null; setQuality(null);
    micGuardRef.current?.stop();
    e2eeWorkerRef.current?.terminate(); e2eeWorkerRef.current = null; setE2eeActive(false);
    const prep = prepMicRef.current;
    prepMicRef.current = null;
    void prep?.then((t) => { if (!(t instanceof Error)) t.stop(); });
    if (r) reportRoomPhase("ROOM_DISPOSE", instanceRef.current, meetingRef.current ?? undefined);
    await r?.disconnect().catch(() => undefined);
    audioBox.current?.replaceChildren();
    if (notify && meetingRef.current) await (guestRef.current ? api.guest.leave() : api.leave(meetingRef.current)).catch(() => undefined);
    meetingRef.current = null;
    setActiveMeeting(null);
    setParticipants([]);
  }, []);

  /** Данные для входа: сотрудник — запрос /join; гость — уже выданные при входе по ссылке, а при повторном входе — новый токен по сессии гостя. */
  const fetchJoin = useCallback(async (pw?: string): Promise<JoinInfo> => {
    const g = guestRef.current;
    if (g) {
      if (firstJoinRef.current) { firstJoinRef.current = false; return g.info; }
      return api.guest.rejoin();
    }
    return api.join(roomId, pw, expectedMeeting);
  }, [roomId, expectedMeeting]);

  useEffect(() => { leavingRef.current = false; return () => { void teardown(true); }; }, [teardown]);

  // Draw.io прогревается в фоне, когда звонок уже установлен (можно говорить): тяжёлый редактор не задерживает вход, а открытие доски потом мгновенное.
  // Пропускается на слабых устройствах и при экономии трафика.
  useEffect(() => {
    if (stage !== "ready" || boardMounted || !canViewBoard || ended) return;
    const nav = navigator as Navigator & { deviceMemory?: number; connection?: { saveData?: boolean } };
    if ((nav.deviceMemory ?? 8) <= 2 || nav.connection?.saveData) return;
    const run = () => setBoardMounted(true);
    const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }).requestIdleCallback;
    const h = ric ? ric(run, { timeout: 4000 }) : window.setTimeout(run, 2500);
    return () => { if (ric) (window as unknown as { cancelIdleCallback?: (n: number) => void }).cancelIdleCallback?.(h as number); else window.clearTimeout(h); };
  }, [stage, boardMounted, canViewBoard, ended]);
  useEffect(() => {
    const onHide = () => { if (meetingRef.current) leaveOnUnload(meetingRef.current); };
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, []);

  // секундомер этапов: обновляем экран, пока вход не завершён
  useEffect(() => {
    if (stage === "ready" && !busy) return;
    const t = window.setInterval(() => setTick((n) => n + 1), 500);
    return () => window.clearInterval(t);
  }, [stage, busy]);

  // ASR не входит в критический путь звонка: следим за его готовностью и показываем «запускается»/«временно недоступна»
  useEffect(() => {
    if (!join || !join.room.transcription_enabled) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const r = await fetch("/api/v1/health/ready", { credentials: "same-origin" });
        const j = await r.json().catch(() => null);
        if (cancelled) return;
        const ok = !!j?.checks?.asr?.ok;
        if (ok) asrWasReadyRef.current = true;
        setAsrReady(ok);
        setAsrLost(!ok && asrWasReadyRef.current);
      } catch { /* повторим */ }
    };
    const t = window.setInterval(poll, asrReady ? 15000 : 4000);
    return () => { cancelled = true; window.clearInterval(t); };
  }, [join, asrReady]);

  // ------------------------------------------------------------------------------ LiveKit
  const sendJoinReport = useCallback(() => {
    if (joinReportedRef.current || !meetingRef.current) return;
    joinReportedRef.current = true;
    api.clientMetrics(metricsBody(meetingRef.current, null, timeline.current.metrics()));
    const m = timeline.current.metrics();
    const lkUrl = infoRef.current?.livekit_url ?? "";
    // реальные параметры соединения (без токенов): адрес, время сигнала и ICE, выбранный транспорт, состояние ICE, пара кандидатов
    window.setTimeout(() => {
      const room = roomRef.current;
      if (!room) return;
      void describeConnection(room).then((c) => reportEvent("livekit_connection", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name,
        reason: c.transport ? `${c.transport} ${c.ice_state ?? ""}`.trim() : undefined, data: { livekit_url: safeUrl(lkUrl), signal_ms: m.signaling_connect_ms ?? null, ice_ms: m.ice_connect_ms ?? null, ...c } }));
    }, 1500);
    reportEvent("join_ok", { meetingId: meetingRef.current, room: infoRef.current?.room.name, detail: JSON.stringify(m) });
    // Долгая установка медиасоединения у отдельного клиента — частая жалоба: сразу записываем сеть и оборудование этого клиента
    const slow = (m.ice_connect_ms ?? 0) > 4000 || (m.total_join_ms ?? 0) > 8000;
    void collectAll().then((data) => {
      reportEvent(slow ? "ice_slow" : "network_info", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name,
        reason: slow ? `ice=${m.ice_connect_ms ?? "?"}мс всего=${m.total_join_ms ?? "?"}мс` : undefined, data: { ...data, ice_connect_ms: m.ice_connect_ms ?? null, signaling_ms: m.signaling_connect_ms ?? null, total_join_ms: m.total_join_ms ?? null } });
    });
  }, []);

  const noiseRestoreRef = useRef<() => void>(() => undefined);
  // Потеря микрофона посреди встречи (устройство отключили, его занял другой звонок): LiveKit пробует один раз и молча выключает микрофон — здесь повторные попытки и понятное сообщение
  const SILENT_MIC_TEXT = "Звук с микрофона не поступает. Проверьте кнопку выключения на гарнитуре или клавише ноутбука и уровень входа в Windows; закройте программы, которые могли занять микрофон.";
  const micGuardUi = useRef<(s: MicGuardState) => void>(() => undefined);
  micGuardUi.current = (st) => {
    if (st.phase === "lost") {
      setNotice({ kind: "warn", text: `Микрофон перестал работать: устройство отключено или занято другой программой. Включаем снова — попытка ${st.attempt} из ${st.max}…` });
      if (st.attempt === 1) reportEvent("mic_lost", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: st.reason });
    } else if (st.phase === "recovered") {
      setNotice({ kind: "ok", text: "Микрофон снова работает." }); setErr("mic", undefined); setMicFail(null); refresh(); noiseRestoreRef.current();
      reportEvent("mic_recovered", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: String(st.attempts) });
    } else if (st.phase === "failed") {
      const info = fail("mic", "mic", "mic_recovery_failed", st.error);
      setNotice(null); setMicFail(isDeviceBusyError(st.error) ? "busy" : "other");
      setErr("mic", `${info.message} Вы остаётесь в комнате без микрофона — включить его можно кнопкой «Повторить» или «Микрофон».`);
    } else if (st.phase === "silent") {
      setNotice({ kind: "warn", text: SILENT_MIC_TEXT });
      reportEvent("mic_silent", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name });
    } else {
      setNotice((n) => (n?.text === SILENT_MIC_TEXT ? null : n));
    }
  };
  const micGuardRef = useRef<MicGuard | null>(null);
  if (!micGuardRef.current) micGuardRef.current = new MicGuard({
    wanted: () => micWantedRef.current && !leavingRef.current && !endedRef.current,
    onState: (st) => micGuardUi.current(st),
    reopen: async () => {
      const lp = roomRef.current?.localParticipant;
      if (!lp) throw new Error("room_closed");
      const pub = lp.getTrackPublication(Track.Source.Microphone);
      if (pub?.audioTrack && !pub.isMuted && pub.audioTrack.mediaStreamTrack.readyState === "live") return;           // LiveKit уже справился сам
      try { await lp.setMicrophoneEnabled(true, captureOptions(loadMicPrefs())); }
      catch (e) {
        const gone = (e as Error)?.name === "NotFoundError" || (e as Error)?.name === "OverconstrainedError";           // выбранного устройства больше нет — берём устройство Windows по умолчанию
        if (!gone || !pub?.audioTrack) throw e;
        await pub.audioTrack.setDeviceId("default");
        await lp.setMicrophoneEnabled(true, captureOptions(loadMicPrefs()));
      }
    },
  });
  /** Следим за дорожкой микрофона: завершение (устройство пропало) и «mute» от системы (звук не поступает). Обработчики устойчивы по ссылке — повторный вызов их не дублирует. */
  const micWatch = useRef((() => {
    const seen = new WeakSet<MediaStreamTrack>();
    const h = {
      ended: () => micGuardRef.current?.lost("track_ended"),
      restarted: (t: LocalAudioTrack) => h.watch(t),
      watch: (t: LocalAudioTrack) => {
        t.off(TrackEvent.Ended, h.ended); t.on(TrackEvent.Ended, h.ended);
        t.off(TrackEvent.Restarted, h.restarted); t.on(TrackEvent.Restarted, h.restarted);
        const ms = t.mediaStreamTrack;
        if (!seen.has(ms)) {
          seen.add(ms);
          ms.addEventListener("mute", () => micGuardRef.current?.silent(true));
          ms.addEventListener("unmute", () => micGuardRef.current?.silent(false));
        }
      },
    };
    return h;
  })());
  const enableMic = useCallback(async () => {
    const lp = roomRef.current?.localParticipant;
    if (!lp) return;
    const tl = timeline.current;
    tl.mark("micStart");
    try {
      const prep = prepMicRef.current;
      prepMicRef.current = null;
      const ownMicElsewhere = [...(roomRef.current?.remoteParticipants.values() ?? [])].some((p) => sameUser(p.identity, lp.identity) && p.isMicrophoneEnabled);
      if (ownMicElsewhere) {
        // вы уже говорите с другого устройства: здесь микрофон не включаем (подготовленный поток освобождаем), чтобы не было эха и двойной стенограммы
        const track = prep ? await prep : null;
        if (track && !(track instanceof Error)) track.stop();
        micWantedRef.current = false;
        setNotice({ kind: "info", text: "Вы уже во встрече с другого устройства, поэтому микрофон здесь выключен. Включите его кнопкой «Микрофон» — на другом устройстве он выключится сам." });
        refresh();
        return;
      }
      if (prep) {
        const track = await prep; // getUserMedia начался сразу после /join и шёл параллельно с подключением
        if (track instanceof Error) throw track;
        await lp.publishTrack(track, { source: Track.Source.Microphone, name: "microphone" });
      } else {
        await lp.setMicrophoneEnabled(true, captureOptions(loadMicPrefs()));
      }
      tl.mark("micPublished");
      micWantedRef.current = true;
      micGuardRef.current?.stop();
      setErr("mic", undefined);
      setMicFail(null);
      refresh();
    } catch (e) {
      const info = fail("mic", "mic", "mic_failed", e);
      const kind = isDeviceBusyError(e) ? "busy" : info.reason === "NotAllowedError" || info.reason === "PermissionDeniedError" ? "denied" : "other";
      setMicFail(kind);
      setErr("mic", `${info.message} Вы остаётесь в комнате без микрофона — его можно включить позже кнопкой «Микрофон».`);
      // сведения для разбора: сколько микрофонов видит браузер, их названия и состояние разрешений
      void collectAll().then((data) => reportEvent(kind === "busy" ? "mic_busy" : kind === "denied" ? "mic_permission_denied" : "mic_failed", {
        meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: info.reason, detail: String((e as Error)?.message ?? e), data }));
      reportEvent("join_without_mic", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: kind });
    }
    sendJoinReport();
  }, [fail, refresh, sendJoinReport, setErr]);

  const connectLivekit = useCallback(async (info: JoinInfo, kind: "initial" | "rejoin" | "retry") => {
    const tl = timeline.current;
    setStage("server");
    signalReachedRef.current = false;
    const opts = buildRoomOptions();
    let e2eeKeys: ExternalE2EEKeyProvider | null = null;
    e2eeWorkerRef.current?.terminate();
    e2eeWorkerRef.current = null;
    if (info.e2ee) {
      // Комната со сквозным шифрованием: без поддержки в браузере входить нельзя — молча без шифрования мы не подключаемся (иначе заявленная защита была бы ложной)
      if (!isE2EESupported()) throw new Error("e2ee_unsupported");
      e2eeKeys = new ExternalE2EEKeyProvider();
      e2eeWorkerRef.current = new Worker(new URL("livekit-client/e2ee-worker", import.meta.url), { type: "module" });
      opts.encryption = { keyProvider: e2eeKeys, worker: e2eeWorkerRef.current };
    }
    const room = new LkRoom(opts);
    instanceRef.current = newInstanceId();
    setInstance(instanceRef.current);
    setRoomsCreated((n) => n + 1);
    roomRef.current = room;
    tl.mark("roomCreated");
    phase("ROOM_CREATE", `reason=${kind}`);
    if (kind === "initial") tl.mark("connectStart");
    phase("CONNECT_START");
    let connectedOnce = false; // отказ ПЕРВОГО подключения обрабатывает вызывающий код; автоматический повторный вход — только после успешного
    room
      .on(RoomEvent.ParticipantConnected, refresh).on(RoomEvent.ParticipantDisconnected, refresh)
      .on(RoomEvent.TrackMuted, (pub, who) => {
        refresh();
        // микрофон выключили не мы сами (кнопкой) — значит, руководитель комнаты
        if (who.isLocal && pub.source === Track.Source.Microphone && Date.now() - lastMicToggle.current > 2500) {
          setNotice({ kind: "warn", text: "Руководитель выключил ваш микрофон. Когда будете готовы говорить, нажмите «Микрофон»." });
          reportEvent("muted_by_moderator", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name });
        }
      }).on(RoomEvent.TrackUnmuted, refresh)
      .on(RoomEvent.TrackPublished, refresh).on(RoomEvent.TrackUnpublished, refresh)
      .on(RoomEvent.LocalTrackPublished, (pub) => {
        refresh();
        if (pub.source === Track.Source.Microphone) { tl.mark("micPublished"); dlog("микрофон опубликован"); if (pub.audioTrack) micWatch.current.watch(pub.audioTrack as LocalAudioTrack); void qualityRef.current?.onCameraPublished(); noiseRestoreRef.current(); }
        if (pub.source === Track.Source.Camera) void qualityRef.current?.onCameraPublished();
        if (pub.source === Track.Source.ScreenShare) {
          screenIntendedRef.current = true;
          reportEvent("screen_track_published", { meetingId: meetingRef.current ?? undefined });
          screenPhase("SCREEN_PUBLISH_OK");
          const ms = pub.track?.mediaStreamTrack;
          const st = ms?.getSettings?.();
          dlog(`экран опубликован ${st?.width ?? "?"}×${st?.height ?? "?"}@${Math.round(st?.frameRate ?? 0) || "?"} звук=${pub.track && room.localParticipant.getTrackPublication(Track.Source.ScreenShareAudio) ? "да" : "нет"}`);
          ms?.addEventListener("ended", () => {
            reportEvent("screen_track_ended", { meetingId: meetingRef.current ?? undefined, reason: userStopRef.current ? "user_button" : "browser_or_source_closed" });
            screenPhase("SCREEN_TRACK_ENDED", userStopRef.current ? "reason=user_button" : "reason=browser_or_source_closed");
            dlog("трек экрана завершён (ended)");
          }, { once: true });
        }
      })
      .on(RoomEvent.LocalTrackUnpublished, (pub) => {
        refresh();
        if (pub.source !== Track.Source.ScreenShare) return;
        screenPhase("SCREEN_UNPUBLISH");
        const connected = roomRef.current?.state === ConnectionState.Connected;
        stopScreenBookkeeping(userStopRef.current ? "user_button" : connected ? "browser_stop" : "connection_lost");
      })
      .on(RoomEvent.TrackSubscribed, (track, pub, participant) => {
        if (track.kind === Track.Kind.Audio && audioBox.current) {
          const el = track.attach();
          el.dataset.identity = participant.identity;
          const identity = participant.identity;
          // своё другое устройство не воспроизводится (нет акустической петли); заглушённый для себя и общий «Звук выкл.» держатся и после переподключения/перезагрузки
          const reapply = () => { el.muted = isSilenced(identity, localMutedRef.current, roomRef.current?.localParticipant.identity ?? "", soundOffRef.current); };
          reapply();
          el.addEventListener("loadedmetadata", reapply); el.addEventListener("playing", reapply);          // LiveKit при старте воспроизведения сам сбрасывает muted
          audioBox.current.appendChild(el);
          window.setTimeout(reapply, 500);
        }
        if (pub.source === Track.Source.ScreenShare) dlog("получен экран участника");
        refresh();
      })
      .on(RoomEvent.TrackUnsubscribed, (track, pub) => {
        track.detach().forEach((el) => el.remove());
        if (pub.source === Track.Source.ScreenShare) dlog("экран участника больше не приходит");
        refresh();
      })
      .on(RoomEvent.ActiveSpeakersChanged, refresh)
      .on(RoomEvent.AudioPlaybackStatusChanged, () => {
        const blocked = !room.canPlaybackAudio;
        setAudioBlocked(blocked);
        if (blocked) reportEvent("autoplay_blocked", { meetingId: meetingRef.current ?? undefined });
      })
      .on(RoomEvent.ParticipantPermissionsChanged, (_prev, p) => { if (p?.isLocal) setPubAllowed(!!p.permissions?.canPublish); })
      .on(RoomEvent.MediaDevicesError, (e) => { fail("device", "device", "device_error", e); })
      .on(RoomEvent.MediaDevicesChanged, () => micGuardRef.current?.retryNow())
      .on(RoomEvent.SignalConnected, () => { signalReachedRef.current = true; tl.mark("signalConnected"); setStage("media"); phase("SIGNALING_CONNECTED"); })
      .on(RoomEvent.ConnectionQualityChanged, () => refresh())            // оценку канала каждого участника рассылает сервер LiveKit — опроса нет
      .on(RoomEvent.ConnectionStateChanged, (s) => { setState(s); refresh(); })
      .on(RoomEvent.Reconnecting, () => { phase("RECONNECTING"); reportEvent("reconnecting", { meetingId: meetingRef.current ?? undefined }); })
      .on(RoomEvent.Reconnected, () => {
        phase("RECONNECTED");
        reportEvent("reconnected", { meetingId: meetingRef.current ?? undefined });
        if (screenIntendedRef.current && !room.localParticipant.isScreenShareEnabled) stopScreenBookkeeping("connection_lost");
        refresh();
      })
      .on(RoomEvent.ParticipantEncryptionStatusChanged, (enabled, participant) => { if (participant?.isLocal) setE2eeActive(!!e2eeKeys && enabled); })
      .on(RoomEvent.EncryptionError, () => setE2eeActive(false))
      .on(RoomEvent.Disconnected, (reason) => {
        setState(ConnectionState.Disconnected);
        phase("DISCONNECTED", `reason=${reason ?? "unknown"}`);
        reportEvent("disconnected", { meetingId: meetingRef.current ?? undefined, reason: String(reason ?? "") });
        if (roomRef.current !== room || !connectedOnce) return; // старая комната после повторного входа / подключение ещё не состоялось
        if (screenIntendedRef.current) stopScreenBookkeeping("connection_lost");
        if (leavingRef.current || endedRef.current || reason === DisconnectReason.CLIENT_INITIATED) return;
        if (reason === DisconnectReason.DUPLICATE_IDENTITY) {
          // Два подключения с одним идентификатором вкладки (дубликат вкладки, старый клиент): берём новый идентификатор и входим снова отдельным подключением — один раз; второй раз за полминуты — сообщение
          renewClientId();
          if (Date.now() - dupRejoinAt.current > 30000) { dupRejoinAt.current = Date.now(); scheduleRejoin(0); return; }
          setErr("general", describeMediaError(new Error("DUPLICATE_IDENTITY"), "connect").message); return;
        }
        if (reason === DisconnectReason.PARTICIPANT_REMOVED && Date.now() - floorRevokedAt.current < 30000) { scheduleRejoin(0); return; }       // слово забрали, а мы не успели снять дорожки: заходим зрителем
        if (reason === DisconnectReason.PARTICIPANT_REMOVED || reason === DisconnectReason.ROOM_DELETED) {
          setErr("general", "Вас отключили от комнаты: встреча закрыта или вас удалил руководитель.");
          return;
        }
        scheduleRejoin(0);
      });
    if (e2eeKeys && info.e2ee) {
      await e2eeKeys.setKey(info.e2ee.key);
      await room.setE2EEEnabled(true);                    // до подключения: ни один кадр не уйдёт в открытом виде
    }
    await room.connect(info.livekit_url, info.token);
    connectedOnce = true;
    setE2eeActive(!!e2eeKeys && room.isE2EEEnabled);
    qualityRef.current?.stop();
    qualityRef.current = new QualityManager(room, setQuality, (text) => setNotice({ kind: "info", text }));
    qualityRef.current.start();
    // качество камеры по умолчанию задаёт руководитель комнаты; применяется теми же уровнями, что меню «Качество видео» (участник потом может выбрать своё)
    const defaultLevel = (LEVELS as readonly string[]).includes(info.client.camera_quality ?? "") ? (info.client.camera_quality as (typeof LEVELS)[number]) : null;
    if (defaultLevel) void qualityRef.current.setManual(defaultLevel);
    tl.mark("mediaConnected");
    phase("ICE_CONNECTED");
    tl.mark("active");
    tl.finish();
    setStage("ready");
    // Токен зрителя презентации прав публикации не даёт; если у нас есть слово, сервер расширит права уже подключённого участника (webhook входа). Если право не пришло
    // само — просим сервер определить его заново (он считает по текущему состоянию, клиент ничего не указывает).
    const canPub = !!room.localParticipant.permissions?.canPublish;
    setPubAllowed(canPub);
    if (!canPub && (info.client.sources ?? []).length) {
      void (async () => {
        for (const wait of [600, 2000, 5000]) {
          await sleep(wait);
          if (roomRef.current !== room || room.localParticipant.permissions?.canPublish) return;
          await api.refreshRights(info.meeting_id).catch(() => undefined);
        }
      })();
    }
    phase("CONNECT_OK", `total=${tl.metrics().total_join_ms ?? "?"}ms`);
    // startAudio не должен задерживать публикацию микрофона и показ комнаты
    void room.startAudio().catch(() => undefined).then(() => setAudioBlocked(!room.canPlaybackAudio));
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dlog, fail, phase, refresh, screenPhase, setErr, stopScreenBookkeeping]);

  /** Права на публикацию и доску приходят вместе с токеном; после повторного входа применяются заново (слово сохраняется на сервере). */
  const applyClient = useCallback((info: JoinInfo) => {
    setSources(info.client.sources ?? ALL_SOURCES);
    setCanBoard(info.client.can_edit_board ?? true);
    setCanViewBoard(info.client.can_view_board ?? true);
    setTranscribing(info.transcription ?? true);
    setRecording(info.recording);
  }, []);

  const loadFloor = useCallback((mid: string) => {
    api.floor(mid).then((f) => { setFloorIds(new Set(f.floor)); setLeaderIds(new Set(f.leaders)); }).catch(() => undefined);
    api.hands(mid).then((r) => setHands(r.hands)).catch(() => undefined);
  }, []);
  /** Приход руководителя меняет список руководителей: перечитываем его не сразу и не чаще раза в несколько секунд (со случайной паузой, чтобы клиенты не били в сервер одновременно). */
  const floorTimer = useRef<number | undefined>(undefined);
  const floorSoon = useCallback((mid: string) => {
    if (floorTimer.current !== undefined) return;
    floorTimer.current = window.setTimeout(() => {
      floorTimer.current = undefined;
      if (meetingRef.current === mid) api.floor(mid).then((f) => { setFloorIds(new Set(f.floor)); setLeaderIds(new Set(f.leaders)); }).catch(() => undefined);
    }, 1500 + Math.random() * 3500);
  }, []);

  const scheduleRejoin = useCallback((attempt: number) => {
    window.clearTimeout(rejoinTimer.current);
    if (attempt >= MAX_REJOIN) {
      setRejoin(null);
      setErr("general", "Не удалось восстановить соединение с комнатой. Проверьте сеть и нажмите «Войти снова».");
      reportEvent("rejoin_failed", { meetingId: meetingRef.current ?? undefined, reason: "attempts_exhausted" });
      return;
    }
    setRejoin({ attempt: attempt + 1 });
    const delay = backoffDelay(attempt);
    dlog(`повторный вход: попытка ${attempt + 1} через ${Math.round(delay / 100) / 10} с`);
    rejoinTimer.current = window.setTimeout(async () => {
      if (leavingRef.current || endedRef.current) return;
      reportEvent("rejoin_started", { meetingId: meetingRef.current ?? undefined, reason: String(attempt + 1) });
      try {
        await roomRef.current?.disconnect().catch(() => undefined);
        const info = await fetchJoin(pwRef.current); // свежий токен: прежний мог устареть
        infoRef.current = info;
        applyClient(info);
        await connectLivekit(info, "rejoin");
        if (micWantedRef.current) void enableMic();
        setRejoin(null);
        setErr("general", undefined);
        dlog("повторный вход выполнен");
      } catch (e) {
        const ae = e as ApiError;
        if (ae instanceof ApiError && ae.status >= 400 && ae.status < 500 && ae.status !== 429) {
          setRejoin(null);
          setErr("general", `Повторный вход невозможен: ${ae.message}`);
          reportEvent("rejoin_failed", { meetingId: meetingRef.current ?? undefined, reason: ae.code, detail: ae.message });
          return;
        }
        scheduleRejoin(attempt + 1);
      }
    }, delay);
  }, [applyClient, connectLivekit, dlog, enableMic, fetchJoin, setErr]);

  const connect = async (pw?: string) => {
    setBusy(true);
    setError("");
    setCtlErr({});
    const tl = timeline.current;
    tl.reset(); joinReportedRef.current = false; leavingRef.current = false; endedRef.current = false;
    tl.mark("click"); tl.mark("joinStart");
    setStage("prepare");
    let info: JoinInfo;
    try {
      info = await fetchJoin(pw);
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "room_password_required" || ae.code === "room_password_invalid") {
        setNeedPassword(true);
        setError(ae.code === "room_password_invalid" ? ae.message : "");
      } else {
        setError(e instanceof ApiError ? ae.message || "Не удалось войти в комнату" : describeMediaError(e, "connect").message);
        reportEvent("join_failed", { reason: ae.code ?? "error", detail: ae.message });
      }
      setBusy(false);
      return;
    }
    tl.mark("joinEnd");
    pwRef.current = pw;
    infoRef.current = info;
    meetingRef.current = info.meeting_id;
    applyClient(info);
    setFloorIds(new Set()); setLeaderIds(new Set()); setHands([]);
    loadFloor(info.meeting_id);
    if (!guestRef.current) api.videoState(info.meeting_id).then(setVideo).catch(() => setVideo(null));   // гостю закрыто: 401 выбросил бы его из встречи
    setAsrReady(info.asr_ready);
    asrWasReadyRef.current = info.asr_ready;
    setAsrLost(false);
    setWithAudio(info.client.screen_share_audio);
    setNeedPassword(false);
    setWelcome(info.client.welcome_message ?? null);
    setNotice(info.client.presentation && !(info.client.sources ?? []).length
      ? { kind: "info", text: "Это презентационная комната: вы слушаете. Микрофон, камера и показ экрана появятся, когда руководитель даст вам слово." }
      : info.client.mute_on_join && !(info.client.presentation && info.client.can_manage) ? { kind: "info", text: "В этой переговорке микрофон по умолчанию выключен. Чтобы говорить, нажмите «Микрофон»." } : null);
    setJoin(info); // комната и канал событий открываются сразу — параллельно с подключением к LiveKit
    setActiveMeeting(info.meeting_id); // верхняя панель с этого момента открывает разделы в новых вкладках
    const pre = takePreJoin(); // устройства, выбранные на проверке оборудования (гость)
    setBusy(false);
    // Критический путь — Room.connect. Всё независимое идёт рядом: микрофон (getUserMedia, включая запрос разрешения) начинается
    // немедленно и не ждёт подключения; канал событий (WebSocket) открывает TranscriptPanel при появлении комнаты.
    // микрофон при входе: руководитель презентации — как выбрал на экране входа (в том числе «выключен»); везде остальное — как раньше (по настройке комнаты)
    const wantMic = !answeredCall && wantMicOnJoin({ presentation: !!info.client.presentation, canManage: !!info.client.can_manage, muteOnJoin: !!info.client.mute_on_join, chosen: pre?.micOn });
    tl.mark("gumStart");
    // «микрофон по умолчанию выключен» (настройка переговорки): звук не запрашиваем и не включаем — пользователь включит сам
    const mayPublishMic = (info.client.sources ?? ALL_SOURCES).includes("microphone") && !(info.client.presentation && !info.client.can_manage);        // выступающему со словом микрофон сам не включается и не запрашивается: он решает сам
    if (wantMic && mayPublishMic) prepMicRef.current = createLocalAudioTrack({ ...captureOptions(loadMicPrefs()), ...(pre?.micId ? { deviceId: pre.micId } : {}) }).then((t) => { tl.mark("gumEnd"); return t; }, (e: unknown) => { tl.mark("gumEnd"); return e instanceof Error ? e : new Error(String(e)); });
    void collectAll().then((data) => reportEvent("join_attempt", { meetingId: info.meeting_id, room: info.room.name, data }));
    try {
      // Первое подключение переживает кратковременные сбои сети/ICE: до MAX_CONNECT_TRIES попыток с нарастающей паузой и свежим токеном
      for (let attempt = 1; ; attempt++) {
        try {
          await connectLivekit(info, attempt === 1 ? "initial" : "retry");
          break;
        } catch (e) {
          const stage: FailStage = failStage(e, signalReachedRef.current ? "media" : "server");
          const m = describeMediaError(e, "connect", { stage: signalReachedRef.current ? "media" : "server" });
          if (attempt >= MAX_CONNECT_TRIES || !isTransientConnectError(e) || leavingRef.current) throw e;
          reportEvent("connect_retry", { meetingId: info.meeting_id, room: info.room.name, reason: m.reason, detail: String((e as Error)?.message ?? e), data: { attempt, fail_stage: stage, livekit_url: safeUrl(info.livekit_url) } });
          dlog(`подключение не удалось на этапе «${stage === "ice" ? "ICE" : "сигнал/WebSocket"}» (${m.reason}), попытка ${attempt + 1} из ${MAX_CONNECT_TRIES}`);
          setConnectTry({ attempt: attempt + 1, max: MAX_CONNECT_TRIES });
          const failed = roomRef.current;
          roomRef.current = null;
          await failed?.disconnect().catch(() => undefined);
          await sleep(1200 * attempt);
          try { info = await fetchJoin(pw); infoRef.current = info; meetingRef.current = info.meeting_id; } catch { /* прежний токен ещё может подойти */ }
        }
      }
      setConnectTry(null);
      if (wantMic && mayPublishMic) void enableMic();
      const lk = roomRef.current;
      if (lk && pre?.speakerId) void lk.switchActiveDevice("audiooutput", pre.speakerId).catch(() => undefined);
      if (lk && !answeredCall && pre?.camOn && info.room.camera_allowed && (info.client.sources ?? ALL_SOURCES).includes("camera")) void lk.localParticipant.setCameraEnabled(true, pre.camId ? { deviceId: pre.camId } : undefined).then(refresh).catch((e) => fail("camera", "cam", "camera_failed", e));
    } catch (e) {
      const reached = signalReachedRef.current;
      const m = describeMediaError(e, "connect", { stage: reached ? "media" : "server" });
      const stage: FailStage = failStage(e, reached ? "media" : "server");
      setConnectTry(null);
      reportEvent("join_failed", { meetingId: info.meeting_id, room: info.room.name, reason: m.reason, detail: String((e as Error)?.message ?? e) });
      // проверяем сигнальный сервер отдельным HTTPS-запросом: отличает «сеть режет соединение» от «сервер звонков не запущен/прокси сломан»
      const probe: SignalProbe | null = stage === "signal" ? await probeSignal(info.livekit_url) : null;
      const tm = timeline.current.metrics();
      void collectAll().then((data) => reportEvent(m.reason === "IceFailed" ? "ice_failed" : "connect_failed", {
        meetingId: info.meeting_id, room: info.room.name, reason: m.reason, detail: String((e as Error)?.message ?? e),
        // свои поля — первыми: сервер принимает не более 24 ключей, а данные клиента многочисленны
        data: { fail_stage: stage, livekit_url: safeUrl(info.livekit_url), signal_ms: tm.signaling_connect_ms ?? null, attempts: MAX_CONNECT_TRIES,
          probe_ok: probe?.ok ?? null, probe_status: probe?.status ?? null, probe_ms: probe?.ms ?? null, probe_error: probe?.error ?? null, ...data } }));
      await teardown(true);
      setJoin(null);
      setError(probe ? `${m.message} Проверка: ${describeProbe(probe)}.` : m.message);
    }
  };

  // Гость уже прошёл проверку оборудования — входим сразу. Отложенный запуск переживает двойной вызов эффектов (StrictMode).
  useEffect(() => {
    if (!guest && !answeredCall) return;
    const t = window.setTimeout(() => { void connect(); }, 0);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guest, answeredCall]);

  // Закрытие/перезагрузка вкладки во время встречи — только после подтверждения: соединение с комнатой оборвётся.
  useEffect(() => {
    if (!join || ended) return;
    const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [join, ended]);

  // ------------------------------------------------------------------- статистика (раз в 5 с)
  useEffect(() => {
    if (!join || stage !== "ready") return;
    let n = 0;
    const t = window.setInterval(async () => {
      const room = roomRef.current;
      if (!room || document.visibilityState !== "visible") return;
      // Зритель презентации ничего не публикует: статистику (getStats по всем соединениям) собирает лишь каждый двадцатый — для диагностики хватает,
      // а тысячи зрителей не шлют серверу тысячи отчётов.
      const lp = room.localParticipant;
      if (join.client.presentation && !join.client.can_manage && !(lp.isMicrophoneEnabled || lp.isCameraEnabled || lp.isScreenShareEnabled) && statBucket(join.identity) !== 0) return;
      const snap = await sampleRoom(room, meter.current, freezeRef.current);
      setSnapshot(snap);
      if (snap.screenFrozen) { dlog("показ экрана участника «завис»: framesDecoded не растёт"); reportEvent("screen_frozen", { meetingId: meetingRef.current ?? undefined, reason: "framesDecoded_stalled" }); }
      if (++n % 6 === 0 && meetingRef.current) api.clientMetrics(metricsBody(meetingRef.current, snap));
      if (n % 2 === 0 && meetingRef.current && liveRef.current) void api.liveDiagClient(meetingRef.current, publisherStats({ ...snap, ladder: qualityRef.current?.getScreenLevel() })).catch(() => undefined);      // источник эфира — для диагностики; раз в 10 с и только пока идёт эфир
    }, 5000);
    return () => window.clearInterval(t);
  }, [join, stage]);

  // ------------------------------------------------------------------------------- действия
  // занятые места показа экрана: каждый показывающий, кроме этой вкладки (свои другие устройства — тоже место); предел приходит с сервера, он же его и соблюдает
  const othersSharing = new Set(participants.filter((p) => p.screen && !p.local).map((p) => p.identity)).size;

  const toggle = async (what: "mic" | "cam" | "screen") => {
    const lp = roomRef.current?.localParticipant;
    if (!lp || !join) return;
    if (what === "mic") { lastMicToggle.current = Date.now(); setNotice(null); }
    setErr(what === "cam" ? "cam" : what, undefined);
    try {
      if (what === "mic") {
        await lp.setMicrophoneEnabled(!lp.isMicrophoneEnabled);
        micWantedRef.current = lp.isMicrophoneEnabled;
        micGuardRef.current?.stop();                                    // ручное включение/выключение главнее автоматического восстановления
        // один микрофон на человека: включили здесь — другие ваши устройства в этой встрече выключат свои (событие через сервер, без опроса)
        if (lp.isMicrophoneEnabled && [...(roomRef.current?.remoteParticipants.values() ?? [])].some((p) => sameUser(p.identity, lp.identity) && p.isMicrophoneEnabled))
          void api.micOwner(join.meeting_id, lp.identity).catch(() => undefined);
      }
      if (what === "cam") await lp.setCameraEnabled(!lp.isCameraEnabled);
      if (what === "screen") {
        if (lp.isScreenShareEnabled) {
          userStopRef.current = true;
          await lp.setScreenShareEnabled(false);
          stopScreenBookkeeping("user_button");
        } else {
          const maxSharers = join.client.max_sharers ?? (join.client.one_sharer_at_a_time ? 1 : 5);
          if (othersSharing >= maxSharers) { setErr("screen", sharesFullText(maxSharers)); return; }
          const profile = loadProfile(join.client.screen_profile);
          const o = screenShareOptions(profile, join.client.screen_share_audio && withAudio, join.client.screen_eco_kbps, join.client.screen_max_height);
          userStopRef.current = false;
          screenPhase("SCREEN_CREATE", `profile=${profile} audio=${o.capture.audio ? "yes" : "no"}`);
          screenPhase("SCREEN_PUBLISH_START");
          await lp.setScreenShareEnabled(true, o.capture, o.publish);
          // SDK для VP9 ставит подсказку «движение»: тогда при узком канале браузер уменьшает разрешение (текст «кубиками»), а не частоту кадров
          const scr = lp.getTrackPublication(Track.Source.ScreenShare)?.track?.mediaStreamTrack;
          if (scr && o.capture.contentHint) scr.contentHint = o.capture.contentHint;
          reportEvent(screenStoppedOnceRef.current ? "screen_share_restarted" : "screen_share_started", { meetingId: join.meeting_id, detail: `${profile}, audio=${o.capture.audio}` });
          if (profile === "eco") void enforceEco(join.client.screen_eco_kbps);
        }
      }
    } catch (e) {
      if (what === "screen") { screenIntendedRef.current = false; screenPhase("SCREEN_ERROR", `reason=${(e as Error)?.name ?? "error"}`); fail("screen", "screen", "screen_share_failed", e); }
      else if (what === "mic") fail("mic", "mic", "mic_failed", e);
      else fail("camera", "cam", "camera_failed", e);
    }
    refresh();
  };

  /** «Экономный 720p»: браузер мог захватить экран крупнее заказанного — прижимаем исходящий поток к 1280×720/10 к/с/потолку битрейта и честно сообщаем, что получилось (по getStats). */
  const enforceEco = useCallback(async (kbps?: number) => {
    const lp = roomRef.current?.localParticipant;
    const track = lp?.getTrackPublication(Track.Source.ScreenShare)?.track as LocalVideoTrack | undefined;
    if (!track) return;
    await applyProfileLive(track, "eco", kbps);
    await sleep(4000);
    const live = roomRef.current?.localParticipant.getTrackPublication(Track.Source.ScreenShare)?.track as LocalVideoTrack | undefined;
    if (!live) return;
    const stat = await measureScreen(live);
    const rep = ecoReport(stat, kbps);
    setNotice({ kind: rep.ok ? "info" : "warn", text: rep.text });
    reportEvent("screen_eco_measured", { meetingId: meetingRef.current ?? undefined, reason: rep.ok ? "ok" : "off_target",
      data: { width: stat?.frameWidth ?? null, height: stat?.frameHeight ?? null, fps: Math.round(stat?.framesPerSecond ?? 0), target_kbps: stat?.targetBitrate ? Math.round(stat.targetBitrate / 1000) : null, limit: stat?.qualityLimitationReason ?? null } });
  }, []);
  /** Выбор профиля показа экрана участником: запоминается; идущий показ не прерывается — применяется то, что браузер позволяет менять на лету. */
  const [profilePick, setProfilePick] = useState<ScreenProfile | null>(null);
  const chooseProfile = useCallback(async (pr: ScreenProfile) => {
    saveProfile(pr);
    setProfilePick(pr);
    const lp = roomRef.current?.localParticipant;
    const track = lp?.getTrackPublication(Track.Source.ScreenShare)?.track as LocalVideoTrack | undefined;
    const kbps = infoRef.current?.client.screen_eco_kbps;
    if (!track) { setNotice({ kind: "info", text: `Профиль показа экрана: «${PROFILE_LABELS[pr]}». Он применится при следующем показе.` }); return; }
    const r = await applyProfileLive(track, pr, kbps);
    void qualityRef.current?.onScreenProfileChanged();
    setNotice({ kind: r === "none" ? "warn" : "info", text: r === "live" ? `Профиль «${PROFILE_LABELS[pr]}» применён к идущему показу без остановки.`
      : r === "partial" ? `Профиль «${PROFILE_LABELS[pr]}»: разрешение, частота и битрейт применены сразу; кодек и число слоёв изменятся при следующем показе.`
      : (inDesktopClient() ? "Не удалось изменить параметры идущего показа: профиль применится при следующем показе." : "Браузер не позволил изменить параметры идущего показа: профиль применится при следующем показе.") });
    if (pr === "eco") void enforceEco(kbps);
  }, [enforceEco]);

  /** Применяет настройки микрофона: сохраняет в браузере и «на лету» перезапускает захват (без повторного входа в комнату). */
  const applyMicPrefs = useCallback(async (next: MicPrefs, changed: string) => {
    setMicPrefs(next);
    saveMicPrefs(next);
    reportEvent("noise_suppression_changed", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: changed, data: { ...next } });
    const pub = roomRef.current?.localParticipant.getTrackPublication(Track.Source.Microphone);
    const track = pub?.audioTrack as LocalAudioTrack | undefined;
    if (!track) return;
    try {
      const res = await applyNoiseMode(track, next.noiseMode, (ns) => track.restartTrack({ ...captureOptions(next), noiseSuppression: ns }), () => void rollbackNoise(next, "worklet_failed"));
      if (res.fellBack) { const n = { ...next, noiseMode: res.mode }; setMicPrefs(n); saveMicPrefs(n); noteNoiseFallback(res.reason); }
      setErr("mic", undefined);
    } catch (e) { fail("mic", "mic", "mic_failed", e); }
  }, [fail, setErr]);
  /** Усиленный режим не запустился или упал на ходу: остаёмся на стандартном, разговор не прерывается. */
  const noteNoiseFallback = (reason?: string) => {
    reportEvent("noise_suppression_fallback", { meetingId: meetingRef.current ?? undefined, room: infoRef.current?.room.name, reason: reason ?? "unknown" });
    setNotice({ kind: "warn", text: "Усиленное шумоподавление не удалось запустить на этом устройстве — включено стандартное." });
  };
  // сохранённый «усиленный» режим применяется к КАЖДОМУ опубликованному микрофону: при входе, после включения с освобождением устройства, при переподключении
  noiseRestoreRef.current = () => {
    const p = loadMicPrefs();
    if (p.noiseMode !== "enhanced") return;
    const t = roomRef.current?.localParticipant.getTrackPublication(Track.Source.Microphone)?.audioTrack as LocalAudioTrack | undefined;
    if (!t || t.getProcessor()) return;
    void applyMicPrefs(p, "restore_after_publish");
  };
  const rollbackNoise = (cur: MicPrefs, why: string) => { void applyMicPrefs({ ...cur, noiseMode: "standard" }, `noise_fallback_${why}`); noteNoiseFallback(why); };

  /** Руководитель: выключить микрофоны у всех или у одного участника. */
  const moderate = async (who?: PView) => {
    if (!join) return;
    try {
      const r = who ? await api.muteOne(join.meeting_id, who.identity) : await api.muteAll(join.meeting_id);
      setNotice({ kind: "ok", text: who ? (r.muted ? `Микрофон выключен: ${who.name}.` : `У участника ${who.name} микрофон уже выключен.`) : (r.muted ? `Микрофоны выключены у участников: ${r.muted}.` : "Ни у кого не было включённого микрофона.") });
    } catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось выключить микрофоны." }); }
  };

  const toggleRecording = async () => {
    if (!join) return;
    setErr("rec", undefined);
    try { setRecording((await api.setRecording(join.meeting_id, !recording)).enabled); }
    catch (e) { setErr("rec", (e as ApiError).message || "Не удалось переключить запись."); }
  };

  /** «Видеозапись: включена / выключена»: независима от аудиозаписи и транскрибации; начинается с текущего момента. */
  const toggleVideo = async () => {
    if (!join || !video) return;
    setErr("vid", undefined);
    try { await api.setVideoRecording(join.meeting_id, !video.recording); }
    catch (e) { setErr("vid", (e as ApiError).message || "Не удалось переключить видеозапись."); }
  };

  /** «Остановить / возобновить транскрибацию»: звонок и запись звука не затрагиваются. */
  const toggleTranscription = async () => {
    if (!join) return;
    setErr("tr", undefined);
    try { setTranscribing((await api.setTranscription(join.meeting_id, !transcribing)).enabled); }
    catch (e) { setErr("tr", (e as ApiError).message || "Не удалось переключить транскрибацию."); }
  };

  /** «Дать слово» / «Забрать слово». */
  const giveFloor = async (who: PView, granted: boolean) => {
    if (!join) return;
    try {
      await api.setFloor(join.meeting_id, who.identity, granted);
      setFloorIds((cur) => { const n = new Set(cur); if (granted) n.add(who.identity); else n.delete(who.identity); return n; });
      setNotice({ kind: "ok", text: granted ? `Слово дано: ${who.name}.` : `Слово забрано: ${who.name}.` });
    } catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось изменить право слова." }); }
  };
  const removeParticipant = async (who: PView) => {
    if (!join) return;
    try { await api.kick(join.meeting_id, who.identity); setNotice({ kind: "ok", text: `${who.name} удалён из встречи.` }); }
    catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось удалить участника." }); }
  };
  /** Модерация показа экрана и камеры: сервер проверяет права и то, что участник — из этой встречи; остальные показы продолжаются. */
  const stopShare = async (who: PView, block: boolean) => {
    if (!join) return;
    try {
      const r = await api.stopShare(join.meeting_id, who.identity, block);
      if (block) setShareBlocked((cur) => new Set(cur).add(who.identity));
      setNotice({ kind: "ok", text: `${r.stopped ? `Показ экрана остановлен: ${who.name}.` : `${who.name} сейчас не показывает экран.`}${block ? " Повторный показ запрещён до конца встречи." : ""}` });
    } catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось остановить показ экрана." }); }
  };
  const allowShare = async (who: PView) => {
    if (!join) return;
    try {
      await api.allowShare(join.meeting_id, who.identity);
      setShareBlocked((cur) => { const n = new Set(cur); n.delete(who.identity); return n; });
      setNotice({ kind: "ok", text: `${who.name} снова может показывать экран.` });
    } catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось вернуть право показа." }); }
  };
  const stopCamera = async (who: PView) => {
    if (!join) return;
    try { const r = await api.stopCamera(join.meeting_id, who.identity); setNotice({ kind: "ok", text: r.stopped ? `Камера выключена: ${who.name}.` : `У участника ${who.name} камера уже выключена.` }); }
    catch (e) { setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось выключить камеру." }); }
  };

  /** Слово дали или забрали у НАС: права обновляются сразу (сервер уже изменил разрешения в звонке), забранное — выключаем. */
  const onMyFloor = useCallback((granted: boolean) => {
    const info = infoRef.current;
    if (!info || info.client.can_manage) return;
    if (granted) {
      floorRevokedAt.current = 0;
      setSources(ALL_SOURCES);          // слово даёт весь набор выступающего сразу: микрофон, камеру, показ экрана и доску (сервер выдал те же права в звонке)
      setCanBoard(info.client.board_access !== "leaders" && info.client.board_access !== "private");     // доска у руководителей «только им» — явный выбор руководителя
      setNotice({ kind: "ok", text: "Вам дали слово: можно включить микрофон, камеру, показ экрана и править доску. Микрофон и камера сами не включатся." });
    } else {
      floorRevokedAt.current = Date.now();
      setSources([]);
      setCanBoard(info.client.board_access === "everyone");
      const lp = roomRef.current?.localParticipant;
      if (lp) {   // новые публикации сервер уже запретил; активные выключаем сами, не дожидаясь отзыва
        userStopRef.current = true;
        void Promise.allSettled([lp.setMicrophoneEnabled(false), lp.setCameraEnabled(false), lp.setScreenShareEnabled(false)]).then(refresh);
      }
      micWantedRef.current = false;
      setNotice({ kind: "info", text: "Руководитель забрал слово: микрофон, камера и показ экрана выключены." });
    }
  }, [refresh]);

  const enableAudio = async () => {
    try { await roomRef.current?.startAudio(); setAudioBlocked(!(roomRef.current?.canPlaybackAudio ?? true)); setErr("audio", undefined); }
    catch (e) { fail("playback", "audio", "device_error", e); }
  };

  const onSocketStatus = useCallback((st: SocketStatus) => {
    setSocket(st);
    if (st.state === "connecting") timeline.current.mark("wsStart");
    if (st.state === "online") timeline.current.mark("wsOpen");
  }, []);
  const onLive = useCallback((e: LiveEvent) => {
    if (e.type === "mic_owner") {
      const lp = roomRef.current?.localParticipant;
      if (lp && e.identity !== lp.identity && sameUser(e.identity, lp.identity) && lp.isMicrophoneEnabled) {
        micWantedRef.current = false;
        void lp.setMicrophoneEnabled(false).then(() => { refresh(); setNotice({ kind: "info", text: "Вы включили микрофон на другом своём устройстве — здесь он выключен, чтобы не было эха и двойной стенограммы." }); });
      }
    } else if (e.type === "recording_changed") setRecording(e.enabled);
    else if (e.type === "live_question" && !e.status && tCollapsedRef.current) {
      setNotice({ kind: "info", text: "Новый вопрос от зрителя эфира — откройте панель справа, вкладка «Вопросы»." });       // при открытой панели вопрос виден сам, со счётчиком
    }
    else if (e.type === "live_changed") {
      liveRefresh.current(); setLiveFlag(e.live);
      setNotice({ kind: e.live ? "warn" : "info", text: e.live ? "Началась прямая трансляция: изображение и звук комнаты видят зрители, в том числе на внешних площадках." : "Прямая трансляция остановлена." });
    }
    else if (e.type === "video_recording_changed") {
      setVideo((v) => (v ? { ...v, recording: e.enabled } : v));
      setNotice({ kind: e.enabled ? "warn" : "info", text: e.enabled ? "Началась видеозапись встречи: записываются изображение и звук всех участников." : "Видеозапись встречи остановлена. Файл появится в «Истории» после обработки." });
    }
    else if (e.type === "transcription_changed") setTranscribing(e.enabled);
    else if (e.type === "participant_joined") { if (meetingRef.current) floorSoon(meetingRef.current); }
    else if (e.type === "hand_changed") {
      // небольшая очередь приходит целиком; большая — одним изменением (сервер не рассылает сотни имён каждому зрителю)
      if (e.queue) setHands(e.queue);
      else setHands((cur) => {
        const rest = cur.filter((h) => h.identity !== e.identity);
        return e.raised ? [...rest, { identity: e.identity, name: e.name, at: e.at ?? Date.now() / 1000 }].sort((a, b) => a.at - b.at) : rest;
      });
      if (e.raised && e.identity !== infoRef.current?.identity && !soundOffRef.current) playHandSound();          // один тихий сигнал на событие; своя рука и выключенный звук встречи — без сигнала
    }
    else if (e.type === "floor_changed") {
      setFloorIds((cur) => { const n = new Set(cur); if (e.granted) n.add(e.identity); else n.delete(e.identity); return n; });
      if (e.identity === infoRef.current?.identity) onMyFloor(e.granted);
    }
    else if (e.type === "stage_changed") st.applyServer(e);
    else if (e.type === "share_stopped" || e.type === "share_permission") {
      const blocked = e.type === "share_stopped" ? e.blocked : !e.allowed;
      if (e.type === "share_permission" || e.blocked) setShareBlocked((cur) => { const n = new Set(cur); if (blocked) n.add(e.identity); else n.delete(e.identity); return n; });
      if (e.identity !== infoRef.current?.identity) return;
      if (e.type === "share_stopped") {
        // сервер звонков уже выключил дорожку; прекращаем захват у себя, чтобы браузер перестал показывать «идёт трансляция»
        const lp = roomRef.current?.localParticipant;
        if (lp?.getTrackPublication(Track.Source.ScreenShare)) { userStopRef.current = true; void lp.setScreenShareEnabled(false).catch(() => undefined).then(() => { stopScreenBookkeeping("user_button"); refresh(); }); }
        if (e.blocked) setSources((s) => s.filter((x) => x !== "screen_share" && x !== "screen_share_audio"));
        if (e.reason === "limit") { setErr("screen", sharesFullText(e.limit ?? 5)); reportEvent("screen_share_stopped", { meetingId: meetingRef.current ?? undefined, reason: "limit" }); return; }
        setNotice({ kind: "warn", text: `${e.by || "Руководитель"} остановил ваш показ экрана.${e.blocked ? " Повторный показ в этой встрече запрещён — его может разрешить руководитель." : " Его можно начать снова."}` });
        reportEvent("screen_share_stopped", { meetingId: meetingRef.current ?? undefined, reason: e.blocked ? "moderator_block" : "moderator" });
      } else {
        const info = infoRef.current;
        if (info && info.room.screen_share_allowed && !guestRef.current) setSources((s) => (s.includes("microphone") || !info.client.presentation ? [...new Set([...s, "screen_share", "screen_share_audio"])] : s));
        setNotice({ kind: "ok", text: "Руководитель снова разрешил вам показывать экран." });
      }
    }
    else if (e.type === "camera_stopped" && e.identity === infoRef.current?.identity) {
      void roomRef.current?.localParticipant.setCameraEnabled(false).catch(() => undefined).then(refresh);
      setNotice({ kind: "warn", text: `${e.by || "Руководитель"} выключил вашу камеру. Её можно включить снова кнопкой «Камера».` });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [floorSoon, onMyFloor, st.applyServer, refresh, stopScreenBookkeeping]);

  // после переподключения канала событий состояние слова могло измениться — читаем заново
  useEffect(() => {
    if (!join) return;
    return bus.onResync(() => {
      const mid = meetingRef.current;
      if (!mid) return;
      loadFloor(mid);
      if (!guestRef.current) api.videoState(mid).then(setVideo).catch(() => undefined);
      liveRefresh.current();
      api.getStage(mid).then(st.applyServer).catch(() => undefined);       // общую сцену могли сменить, пока канал событий был разорван
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bus, join, loadFloor, st.applyServer]);
  const leave = async () => { await teardown(true); if (guest) guest.onLeft("left"); else navigate("/"); };
  // приложение Windows: показ экрана и микрофон — для индикатора поверх окон; «Покинуть встречу» и «Остановить показ» с индикатора и при закрытии окна
  const meLocal = participants.find((p) => p.local);
  useEffect(() => { desktopState({ sharing: !!meLocal?.screen, mic: !!meLocal?.mic }); }, [meLocal?.screen, meLocal?.mic]);
  useEffect(() => () => desktopState({ sharing: false, mic: false }), []);
  // плавающее окно встречи при уходе со вкладки (где браузер это разрешает): изображение главного собеседника и кнопки «Микрофон», «Выйти»
  const pipPortal = useAutoPip({
    active: !!join && stage === "ready" && state === ConnectionState.Connected && !ended, title: join?.room.name ?? "Встреча",
    people: participants, micOn: !!meLocal?.mic, canMic: sources.includes("microphone") && (!join?.client.presentation || pubAllowed),
    onMic: () => void toggle("mic"), onLeave: () => void leave(),
    camOn: !!meLocal?.cam, canCam: sources.includes("camera") && (!join?.client.presentation || pubAllowed), onCam: () => void toggle("cam"), recording: recording || !!video?.recording,
  });
  const desktopRef = useRef({ leave, toggle });
  desktopRef.current = { leave, toggle };
  useEffect(() => {
    const a = onDesktopCommand("leave-meeting", () => void desktopRef.current.leave());
    const b = onDesktopCommand("stop-share", () => { if (roomRef.current?.localParticipant.isScreenShareEnabled) void desktopRef.current.toggle("screen"); });
    return () => { a(); b(); };
  }, []);
  const endForAll = async () => {
    if (meetingRef.current) await api.endMeeting(meetingRef.current).catch((e) => setErr("general", (e as ApiError).message));
    const mid = meetingRef.current;
    endedRef.current = true;
    await teardown(false);
    if (mid) navigate(`/history/${mid}`); else navigate("/");
  };
  // забытая встреча: человек один и ничего не делает — предупреждение, затем завершение (сервер проверяет, что других людей нет); эфир живёт по своим правилам
  const selfId = join?.identity ?? "";
  const alone = participants.length > 0 && !participants.some((p) => !p.local && !sameUser(p.identity, selfId) && !/^(EG_|asr-)/.test(p.identity));
  const idleEnd = async (quietS?: number) => {
    const mid = meetingRef.current;
    if (!mid || endedRef.current) return;
    if (guest) { await leave(); return; }
    try { await api.idleEnd(mid, quietS); } catch (e) { setErr("general", (e as ApiError).message); return; }      // пришёл кто-то ещё или эфир — встреча продолжается
    endedRef.current = true;
    await teardown(false);
    navigate(`/history/${mid}`);
  };
  const liveLeftMin = lv.state?.live && lv.state.ends_at && join?.client.can_control ? Math.ceil((new Date(lv.state.ends_at).getTime() - Date.now()) / 60_000) : null;
  // действие на любом своём устройстве (говорит с телефона, показывает экран с другого подключения) — тоже действие: иначе вкладка на компьютере
  // завершала «забытую» встречу, пока человек говорил с телефона, и приложение на телефоне выбрасывало из встречи
  const ownActive = participants.some((p) => (p.local || sameUser(p.identity, selfId)) && (p.speaking || p.screen));
  const idle = useIdleEnd(idleMinutes(join?.client), alone, ended || stage !== "ready" || state !== ConnectionState.Connected || !!lv.state?.live, ownActive, (q) => void idleEnd(q));
  const onMeetingEnded = useCallback(() => {
    endedRef.current = true;
    setEnded(true);
    if (!guestRef.current) setRedirectIn(6);
    void teardown(false);
  }, [teardown]);

  // после завершения — к странице встречи (там формируется протокол, пока участник на ней)
  useEffect(() => {
    if (redirectIn === null) return;
    if (redirectIn <= 0) { const mid = infoRef.current?.meeting_id; if (mid) navigate(`/history/${mid}`); return; }
    const t = window.setTimeout(() => setRedirectIn((n) => (n === null ? n : n - 1)), 1000);
    return () => window.clearTimeout(t);
  }, [redirectIn, navigate]);

  // --------------------------------------------------------------------- размер панели
  const persistTw = (w: number) => lsSet("room.tw", String(w));
  const onSplitDown = (e: ReactPointerEvent) => {
    e.preventDefault();
    const startX = e.clientX, startW = tw;
    let last = startW;
    const move = (ev: PointerEvent) => { last = clamp(startW + (startX - ev.clientX), TW_MIN, TW_MAX); setTw(last); };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); persistTw(last); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const onSplitKey = (e: ReactKeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const w = clamp(tw + (e.key === "ArrowLeft" ? 24 : -24), TW_MIN, TW_MAX);
    setTw(w); persistTw(w);
  };
  const toggleCollapsed = () => setTCollapsed((c) => { if (window.innerWidth > 1000) lsSet("room.tcollapsed", c ? "0" : "1"); return !c; });

  // ---------------------------------------------------------------------- вид «до входа»
  const onHw = (p: PreJoinHw & { micOk: boolean }) => setPreJoin({ micId: p.micId, speakerId: p.speakerId, camId: p.camId, camOn: p.camOn, micOn: p.micOn });
  const tl = timeline.current;
  const done = { prepare: tl.metrics().join_api_ms, server: tl.metrics().signaling_connect_ms, media: tl.metrics().ice_connect_ms };
  if (!join && answeredCall) {
    return <section className="prejoin card">
      <h1>{roomInfo?.name || "Вход по вызову"}</h1>
      {error && <p className="alert error" role="alert">{error}</p>}
      {needPassword ? <form onSubmit={(e) => { e.preventDefault(); if (!busy) void connect(password); }}>
        <label>Пароль переговорки<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button className="btn primary" disabled={busy}>Войти во встречу</button>
      </form> : busy || !error ? <p role="status">Подключаемся к встрече…</p> : <button className="btn primary" onClick={() => void connect()}>Повторить вход</button>}
      <p className="muted small">Микрофон и камера при входе выключены.</p>
      {!busy && <button className="btn ghost" onClick={() => navigate("/")}>К списку переговорок</button>}
    </section>;
  }
  if (!join && guest) {
    return (
      <section className="prejoin card">
        <h1>Подключаемся к комнате…</h1>
        {error && <div className="alert error" role="alert">{error}</div>}
        {error && <div className="row"><button className="btn primary" onClick={() => { firstJoinRef.current = true; void connect(); }}>Повторить</button>
          <button className="btn ghost" onClick={() => guest.onLeft("left")}>Выйти</button></div>}
        {busy && <ConnectProgress stage="prepare" elapsedMs={tl.stageMs("prepare")} done={done} />}
      </section>
    );
  }
  // руководителя трансляционной комнаты сервер пускает без пароля выступающих (MeetingService.join)
  const askPassword = !!roomInfo?.has_password && !(roomInfo.room_type === "broadcast" && roomInfo.can_manage);
  if (!join) {
    return (
      <PreJoin mode={joinMode(roomInfo)} onHw={joinMode(roomInfo) === "viewer" ? undefined : onHw} room={roomInfo} needPassword={needPassword || askPassword} password={password} onPassword={setPassword} error={error} busy={busy}
               onJoin={() => void connect(needPassword || askPassword ? password : undefined)} onBack={() => navigate("/")}
               progress={busy ? <ConnectProgress stage="prepare" elapsedMs={tl.stageMs("prepare")} done={done} /> : null} />
    );
  }

  const room = join.room;
  const serverTranscript = room.transcription_enabled && join.e2ee?.mode !== "full";          // полное E2EE: у сервера нет ключа, распознавание невозможно
  const isLeader = !!join.client.can_manage && !guest;
  const presentation = !!join.client.presentation;
  const pubOk = !presentation || pubAllowed;          // в презентации кнопки открываются, когда сервер звонков действительно выдал право (а не только по настройке)
  const canMic = sources.includes("microphone") && pubOk;
  const canCam = sources.includes("camera") && pubOk;
  const canScreen = sources.includes("screen_share") && !guest && pubOk;
  const showCam = room.camera_allowed || canCam;
  const curProfile = profilePick ?? loadProfile(join.client.screen_profile);
  const showScreen = !guest && (room.screen_share_allowed || canScreen) && !!navigator.mediaDevices?.getDisplayMedia;       // на телефонах показа экрана из браузера нет — кнопка не занимает место
  const myFloor = floorIds.has(join.identity);
  const listenerHint = "В презентационной комнате вы слушаете. Когда руководитель даст слово, кнопка станет доступна";
  const handOrder = new Map(hands.map((h, i) => [h.identity, i + 1] as const));
  const viewParticipants: PView[] = split.stage.map((p) => ({ ...p, hand: handOrder.has(p.identity), handOrder: handOrder.get(p.identity) }));       // плитки — только у выступающих; зрители презентации — в списке
  const myHand = handOrder.has(join.identity);
  const toggleHand = () => { void api.hand(join.meeting_id, !myHand).then((r) => setHands(r.queue)).catch((e) => setErr("general", (e as ApiError).message)); };
  const lowerHand = (identity: string) => { void api.hand(join.meeting_id, false, identity).then((r) => setHands(r.queue)).catch((e) => setErr("general", (e as ApiError).message)); };
  const tileActions: TileActions | undefined = join.client.can_moderate || isLeader
    ? { presentation, onMute: moderate, onFloor: isLeader ? giveFloor : undefined, onKick: isLeader ? removeParticipant : undefined, onLowerHand: isLeader ? (v) => lowerHand(v.identity) : undefined,
        onStopCamera: (v) => void stopCamera(v), onStopShare: (v, block) => void stopShare(v, block), onAllowShare: (v) => void allowShare(v), shareBlocked } : undefined;
  const me = participants.find((p) => p.local);

  // ------------------------------------------------------------------ сцена: меню, отметки, общая сцена ведущего
  const pv = new Map(viewParticipants.map((p) => [p.identity, p] as const));
  const canSpot = !!join.client.can_moderate && !guest;
  const pinSet = new Set(st.personal.pins);
  const spotSet = new Set(st.spotIgnored ? [] : st.spot);
  const mainSet = new Set(st.choice.main);
  const titleOf = (k: string) => st.items.find((i) => i.key === k)?.title;
  const spotTitles = st.spot.map(titleOf).filter(Boolean) as string[];
  const cellOf = (k: string) => document.querySelector<HTMLElement>(`.st-cell[data-key="${CSS.escape(k)}"]`);
  const spotlight = (keys: string[]) => {
    void st.setSpot(keys).then(() => setNotice({ kind: "ok", text: keys.length ? `Показано всем: ${keys.map(titleOf).filter(Boolean).join(", ")}.` : "Общая сцена очищена: каждый видит свою раскладку." }))
      .catch((e) => setNotice({ kind: "warn", text: (e as ApiError).message || "Не удалось изменить общую сцену." }));
  };
  const onlyMine = (k: string) => st.choice.reason === "pins" && st.choice.main.length === 1 && mainSet.has(k);
  const openOrBack = (k: string) => (onlyMine(k) ? st.resetPins() : st.openLarge(k));
  const closeBoard = () => { setBoardFocus(false); setBoardOpen(false); st.unpin("board"); if (st.spot.includes("board") && !st.spotIgnored) st.ignoreSpot(); };
  /** Пункты сцены для любой плитки: локальные (видно только мне) — сверху, «для всех» (руководитель) — ниже. */
  const stageMenu = (it: StageItem): MenuItem[] => {
    const k = it.key, pinned = pinSet.has(k), spotted = st.spot.includes(k);
    return [
      { id: "large", label: onlyMine(k) ? "Вернуть общую раскладку" : "Открыть крупно", icon: "expand", onSelect: () => openOrBack(k) },
      { id: "pin", label: pinned ? "Открепить у себя" : "Закрепить у себя", icon: pinned ? "unpin" : "pin", hint: pinned ? "Вернуться к автоматическому выбору" : `Остаётся на вашей основной сцене; видно только вам; до ${MAX_PINS} элементов`, onSelect: () => st.togglePin(k) },
      { id: "fs", label: "Во весь экран", icon: "expand", hidden: it.type === "board", onSelect: () => toggleFullscreen(cellOf(k)?.firstElementChild) },
      { id: "pip", label: "Картинка в картинке", icon: "pip", hidden: it.type === "board" || !pipSupported(), onSelect: () => togglePip(cellOf(k)?.querySelector("video")) },
      { id: "spot", label: "Показать всем", hint: "Ведущий выводит это крупно у всех участников", icon: "spot", hidden: !canSpot || (spotted && st.spot.length === 1), onSelect: () => spotlight([k]) },
      { id: "spotadd", label: "Добавить на общую сцену", icon: "spot", hidden: !canSpot || spotted || !st.spot.length || st.spot.length >= MAX_PINS, onSelect: () => spotlight([...st.spot, k]) },
      { id: "spotdel", label: "Убрать с общей сцены", icon: "eyeOff", hidden: !canSpot || !spotted, onSelect: () => spotlight(st.spot.filter((x) => x !== k)) },
    ];
  };
  const boardItems = (): MenuItem[] => [...stageMenu({ key: "board", type: "board", title: "Доска", since: 0 }), { id: "closeboard", label: "Скрыть доску", icon: "close", onSelect: closeBoard }];
  const renderItem = (it: StageItem, s: { big: boolean }) => {
    if (it.type === "board") {
      return s.big ? null : (
        <div className="board-tile" role="button" tabIndex={0} aria-label="Доска. Enter — открыть крупно" onClick={() => st.openLarge("board")} onContextMenu={menu.onContextMenu(boardItems)}
             onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); st.openLarge("board"); } }}>
          <Icon name="board" size={28} /><span>Доска{boardNews ? " · обновлена" : ""}</span>
        </div>
      );
    }
    const p = pv.get(it.identity ?? "");
    if (!p) return null;
    if (it.type === "screen") {
      const own: MenuItem[] = p.local ? [{ id: "ownstop", label: "Остановить мой показ", icon: "screenStop", onSelect: () => void toggle("screen") }] : [];
      return <ScreenStage p={p} big={s.big} items={() => [...stageMenu(it), ...own, ...moderationItems(p, tileActions, "screen")]} onOpen={() => st.openLarge(it.key)} />;
    }
    return <ParticipantTile p={p} compact={!s.big && st.choice.mode !== "grid"} actions={tileActions} meetingId={guest ? undefined : join.meeting_id} avatarUrl={avatars[p.identity]} own={p.local ? quality : null}
                            localMuted={localMuted.has(p.identity)} onLocalMute={toggleLocalMuted} stageItems={() => stageMenu(it)} onOpen={() => openOrBack(it.key)}
                            onCard={p.local ? undefined : (v) => setCardOf({ identity: v.identity, name: v.name, role: v.leader ? "Руководитель" : v.floor ? "Есть слово" : undefined })} />;
  };
  const badges = (it: StageItem) => (
    <>
      {pinSet.has(it.key) && <span className="st-badge pin" title="Закреплено у вас (видно только вам)" role="img" aria-label="Закреплено у вас"><Icon name="pin" size={13} /></span>}
      {spotSet.has(it.key) && <span className="st-badge spot" title={`Ведущий показывает всем${st.spotBy ? `: ${st.spotBy}` : ""}`}><Icon name="spot" size={13} /> Всем</span>}
    </>
  );
  const layoutItems = (): MenuItem[] => [
    ...LAYOUTS.map((l) => ({ id: `l-${l.id}`, label: `${st.personal.layout === l.id ? "✓ " : "  "}${l.label}`, hint: l.hint, onSelect: () => st.setLayout(l.id) })),
    { id: "reset", label: "Сбросить мои закрепления", icon: "unpin" as const, hidden: !st.personal.pins.length, onSelect: st.resetPins },
    { id: "follow", label: "Смотреть общую сцену (как у ведущего)", icon: "spot" as const, hidden: !(spotTitles.length && st.choice.reason !== "spotlight"), onSelect: st.follow },
    { id: "clearspot", label: "Очистить общую сцену", icon: "eyeOff" as const, hidden: !canSpot || !st.spot.length, onSelect: () => spotlight([]) },
  ];
  const swipe = (dir: 1 | -1) => {
    const keys = st.items.map((i) => i.key);
    if (!keys.length) return;
    const at = Math.max(0, keys.indexOf(st.choice.main[0] ?? keys[0]));
    st.openLarge(keys[(at + dir + keys.length) % keys.length]);
  };
  const focus = focusOn;       // личный режим: правая панель скрыта, доска на всю площадь, участники — узкой лентой
  const boardVisible = focus || (st.choice.main.includes("board") && st.choice.mode !== "grid");
  const stageChoice = focus ? { main: ["board"], reason: "pins" as const, mode: "stage" as const } : st.choice;
  const stageRest = focus ? stripOrder(st.items, ["board"]) : st.rest;
  const leaveFocus = () => setBoardFocus(false);
  const openDevices = (e: React.MouseEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setDevPop((cur) => (cur ? null : { left: Math.max(8, Math.min(r.left - 120, window.innerWidth - 376)), bottom: window.innerHeight - r.top + 8 }));
  };
  /** «Ещё»: то, что нужно реже основных кнопок. Права проверяет сервер; недоступное этому пользователю не показывается. */
  const toggleBoard = () => { setBoardMounted(true); setBoardNews(null); if (boardVisible) closeBoard(); else { setBoardOpen(true); st.openLarge("board"); } };
  const moreItems = (): MenuItem[] => [
    // на телефоне «Доска» и «Вид» — здесь, а не в панели: так у оставшихся кнопок хватает места и «Выйти» не стоит вплотную к соседней
    { id: "board", label: boardVisible ? "Скрыть доску" : boardNews ? "Доска · обновлена" : "Доска", icon: "board", hidden: !(mobile && canViewBoard), onSelect: toggleBoard },
    { id: "sound", label: soundOff ? "Включить звук встречи" : "Выключить звук встречи", icon: soundOff ? "volumeOff" : "volume", hint: "Только у вас: вы никого не слышите и сигнал руки молчит; остальные слышат друг друга и вас", hidden: !mobile, disabled: stage !== "ready", onSelect: toggleSound },
    { id: "layout", label: "Вид сцены", icon: "layout", hidden: !mobile, onSelect: () => undefined, submenu: layoutItems() },
    { id: "devices", label: "Устройства…", icon: "sliders", hint: "Микрофон, динамики и камера", hidden: !roomRef.current, onSelect: () => setDevPop({ left: Math.max(8, window.innerWidth - 392), bottom: 96 }) },
    { id: "noise", label: "Шумоподавление", icon: micPrefs.noiseMode === "off" ? "noiseOff" : "noise", hint: "Обработка вашего микрофона (нейросеть работает на вашем устройстве)", hidden: !canMic, disabled: stage !== "ready", onSelect: () => undefined,
      submenu: NOISE_MODES.map((m) => ({ id: `noise-${m}`, label: NOISE_LABEL[m], hint: NOISE_HINT[m], checked: micPrefs.noiseMode === m, onSelect: () => { if (micPrefs.noiseMode !== m) void applyMicPrefs({ ...micPrefs, noiseMode: m }, `noise_${m}`); } })) },
    { id: "vq", label: "Качество видео", icon: "video", hint: "Звук всегда в приоритете. «Автоматически» подстраивает видео под канал: при плохой связи страдает картинка, а не голос", hidden: !canMic || !quality, onSelect: () => undefined,
      submenu: [
        { id: "vq-auto", label: "Автоматически", checked: !!quality && !quality.manual, onSelect: () => void qualityRef.current?.setManual(null) },
        ...LEVELS.map((lv) => ({ id: `vq-${lv}`, label: LEVEL_LABEL[lv], checked: !!quality?.manual && quality.level === lv, onSelect: () => void qualityRef.current?.setManual(lv) })),
      ] },
    { id: "sauto", label: `${quality?.screenAuto !== false ? "✓ " : ""}Автоподстройка показа экрана`, icon: "screen", hint: "Если канал не тянет, качество показа снижается по ступеням (звук и зрители не страдают) и возвращается, когда связь стабильна", hidden: !(showScreen && canScreen) || !quality, onSelect: () => void qualityRef.current?.setScreenAuto(quality?.screenAuto === false) },
    { id: "saudio", label: `${withAudio ? "✓ " : ""}Показ экрана со звуком`, icon: "screen", hint: "Звук вкладки или системы при следующем показе экрана", hidden: !(showScreen && join.client.screen_share_audio) || !!me?.screen, onSelect: () => setWithAudio((v) => !v) },
    { id: "sp", label: "Профиль показа экрана", icon: "screen", hint: "Запоминается в этом браузере; во время показа применяется без остановки то, что позволяет браузер", hidden: !(showScreen && canScreen), onSelect: () => undefined,
      submenu: PROFILE_ORDER.map((pr) => ({ id: `sp-${pr}`, label: PROFILE_LABELS[pr], checked: curProfile === pr,
        hint: pr === "eco" ? "1280×720, 10 к/с, до 800 кбит/с: слайды читаются, трафик минимальный. Меняется и во время показа" : undefined, onSelect: () => void chooseProfile(pr) })) },
    { id: "rec", label: `Аудиозапись: ${recording ? "включена" : "выключена"}`, icon: recording ? "recordStop" : "record", hint: recording ? "Нажмите, чтобы остановить запись звука встречи (транскрибация не меняется)" : "Нажмите, чтобы начать запись звука встречи", hidden: !(join.client.recording_allowed && join.client.can_control && !guest), onSelect: () => void toggleRecording() },
    { id: "live", label: lv.state?.live ? "Трансляция: идёт эфир" : "Трансляция…", icon: "broadcast", hint: lv.state?.live ? "Остановить эфир, скопировать ссылки, посмотреть состояние" : "Начать прямой эфир для зрителей и внешних площадок, скопировать ссылки", hidden: !lv.state?.enabled, onSelect: () => setLiveOpen(true) },
    { id: "livediag", label: "Диагностика эфира", icon: "gauge", hint: "Нагрузка сервера, состояние потока, зрители и журнал эфира", hidden: !lv.state?.can_control || (lv.state.status === "idle" && !lv.state.live), onSelect: () => setDiagOpen(true) },
    { id: "vid", label: `Видеозапись: ${video?.recording ? "включена" : "выключена"}`, icon: video?.recording ? "recordStop" : "video", hint: video?.recording ? "Нажмите, чтобы остановить видеозапись всей встречи (аудиозапись и транскрибация не меняются)" : "Нажмите, чтобы начать видеозапись всей встречи с текущего момента: картинка и звук всех участников, при показе экрана он занимает основное место", hidden: !(video?.can_control && !guest), onSelect: () => void toggleVideo() },
    { id: "tr", label: transcribing ? "Остановить транскрибацию" : "Возобновить транскрибацию", icon: transcribing ? "transcriptOff" : "transcript", hint: transcribing ? `Звонок продолжается${recording ? ", аудиозапись — тоже" : ""}` : "Реплики снова будут попадать в стенограмму", hidden: !(serverTranscript && join.client.can_control && !guest), onSelect: () => void toggleTranscription() },
    { id: "endall", label: "Завершить для всех…", icon: "power", danger: true, hidden: !(mobile && join.client.can_control && !guest), onSelect: () => setConfirmEnd(true) },
    { id: "muteall", label: "Выключить у всех микрофоны", icon: "micOff", hint: "У вас — нет. Каждый сможет включить свой снова", hidden: !join.client.can_moderate, disabled: stage !== "ready", onSelect: () => void moderate() },
  ];
  const connLabel = rejoin ? `Переподключение (попытка ${rejoin.attempt} из ${MAX_REJOIN})…`
    : stage !== "ready" ? "Подключение…"
    : state === ConnectionState.Connected ? "Подключено" : state === ConnectionState.Reconnecting ? "Переподключение…" : "Нет соединения";
  const connOk = stage === "ready" && !rejoin && state === ConnectionState.Connected;
  const style = { "--tw": `${tCollapsed ? 0 : tw}px` } as CSSProperties;

  return (
    <div className={`room-wrap ${tCollapsed ? "tcollapsed" : ""} ${focus ? "board-focus" : ""}`} style={style}>
      <section className={`stage ${recording && !ended ? "is-recording" : ""}`}>
        <div className="room-head row">
          {!guest && !ended && <InviteEmployee key={join.meeting_id} meetingId={join.meeting_id} />}
          <RoomIcon name={room.name} icon={room.icon} size={28} className="room-head-icon" />
          <h1>{room.name}</h1>
          {room.lifetime === "temporary" && <span className="badge" title="Комната существует, пока идёт встреча, и закрывается сама через несколько минут после выхода всех. Материалы остаются в «Истории»">Временная переговорка</span>}
          <ProtectionBadge input={{ https: window.location.protocol === "https:", storage: !!room.encrypt_storage, e2ee: e2eeActive, e2eeRecorder: join.e2ee?.mode === "trusted" }} e2eeExpected={!!join.e2ee} />
          {quality && connOk && <SignalBars signal={signalOf(quality.level, quality.conn)} title={qualityTitle(quality)} />}
          {guest && <span className="badge guest" title="Вы вошли по гостевой ссылке: функции управления встречей недоступны">Гость: {guest.info.display_name}</span>}
          {presentation && <span className="badge" title="Участники слушают; говорят руководители и те, кому дали слово">Презентация</span>}
          {presentation && <span className="badge" title="Сколько зрителей сейчас в комнате (без выступающих)">{audienceLabel(audienceView.length)}</span>}
          {presentation && myFloor && !isLeader && <span className="badge ok">У вас слово</span>}
          {recording && <span className="rec-badge on" title="Идёт запись звука встречи"><span className="rec-dot" aria-hidden /> АУДИОЗАПИСЬ</span>}
          {(lv.state ? lv.state.live : liveFlag) && <span className="rec-badge on live" title="Идёт прямая трансляция комнаты: её видят зрители по ссылке и на внешних площадках"><span className="rec-dot" aria-hidden /> ПРЯМОЙ ЭФИР{lv.state?.viewers ? ` · ${lv.state.viewers}` : ""}</span>}
          {join.client.broadcast && !guest && lv.state && !lv.state.live && !ended && (
            <span className="rec-badge off prep" title="Подготовка: участники говорят между собой, зрители видят заставку «Эфир скоро начнётся». Запись и транскрибация не идут">ПОДГОТОВКА</span>)}
          {join.client.broadcast && lv.state?.can_control && !ended && (lv.state.live
            ? <button type="button" className="btn mini onair-stop" onClick={() => setConfirmOffAir(true)} title="Закончить эфир для зрителей: запись сохранится, комната останется открытой">Завершить эфир</button>
            : <button type="button" className="btn onair-go" disabled={airBusy || !lv.state.can_start || lv.state.status === "starting"}
                      title="Начать эфир: зрители увидят изображение и звук, начнутся запись и транскрибация, откроется приём вопросов"
                      onClick={() => { setAirBusy(true); lv.start().catch((e) => setNotice({ kind: "warn", text: `Эфир не начат: ${(e as ApiError).message}` })).finally(() => setAirBusy(false)); }}>
                <span className="rec-dot" aria-hidden /> {airBusy || lv.state.status === "starting" ? "Запуск…" : "Выйти в эфир"}</button>)}
          {join.client.broadcast && lv.state?.can_control && !ended && <button type="button" className="btn mini" onClick={() => setLiveOpen(true)} title="Качество, площадки, ключи, ссылки и пароли этого эфира">Настройки эфира</button>}
          {video?.recording && <span className="rec-badge on video" title="Идёт видеозапись встречи: изображение и звук всех участников"><span className="rec-dot" aria-hidden /> ВИДЕОЗАПИСЬ</span>}
          {serverTranscript && !transcribing && !(join.client.broadcast && lv.state && !lv.state.live) && (
            <span className="rec-badge off" title={`${transcriptionStoppedText(recording, false)}. Звонок продолжается`}>Транскрибация остановлена</span>
          )}
          <div className="spacer" />
          <MeetingClock startedAt={ended ? null : join.started_at} />
          {room.lifetime === "temporary" && !guest && (
            <button className="btn mini" onClick={() => void copyText(`${window.location.origin}/rooms/${room.slug}`).then((ok) => setNotice(ok ? { kind: "info", text: `Ссылка скопирована. ${TEMP_LINK_HINT}` } : { kind: "warn", text: "Не удалось скопировать ссылку." }))}
                    title={`Адрес комнаты. ${TEMP_LINK_HINT}`}>Скопировать ссылку</button>
          )}
          {isLeader && <button className="btn mini" onClick={() => setPhoneOpen(true)} aria-label="Позвонить на телефон" title="Позвонить на телефон через SIP: абонент подключится к встрече"><Icon name="phone" size={15} /></button>}
          {isLeader && (
            <button className="btn mini" aria-label="Настройки" aria-haspopup="menu" title="Эта встреча и настройки комнаты — для руководителя"
                    onClick={(e) => { const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); menu.openAt(r.right - 220, r.bottom + 6, [
                      { id: "mset", label: "Эта встреча…", icon: "sliders", hint: "Языковая модель только для этой встречи", onSelect: () => setMeetingSettingsOpen(true) },
                      { id: "rset", label: "Настройки комнаты…", icon: "gear", hint: "Постоянные настройки комнаты: доступ, режим, запись, материалы, телефония", onSelect: () => setManageOpen(true) },
                    ]); }}><Icon name="gear" size={15} /></button>
          )}
        </div>

        {ended && (
          <div className="alert ok ended" role="status">
            Встреча завершена.{!guest && redirectIn !== null && redirectIn > 0 ? ` Переход к протоколу через ${redirectIn} с…` : ""}
            {guest
              ? <button className="btn primary mini" onClick={() => guest.onLeft("ended")}>Закрыть</button>
              : <button className="btn primary mini" onClick={() => navigate(`/history/${join.meeting_id}`)}>Перейти к протоколу</button>}
            {!guest && redirectIn !== null && redirectIn > 0 && <button className="btn mini" onClick={() => setRedirectIn(null)}>Остаться здесь</button>}
          </div>
        )}
        {ctlErr.general && (
          <div className="alert error" role="alert">
            {ctlErr.general}
            {!rejoin && !ended && <button className="btn mini" onClick={() => { setErr("general", undefined); scheduleRejoin(0); }}>Войти снова</button>}
          </div>
        )}
        {audioBlocked && !ended && (
          <div className="alert" role="status">Браузер заблокировал звук собеседников. <button className="btn mini primary" onClick={enableAudio}>Включить звук</button>
            {ctlErr.audio && <span className="small"> {ctlErr.audio}</span>}</div>
        )}

        {!connOk && !ended && (
          <ConnectProgress stage={stage} elapsedMs={tl.stageMs(stage)} done={done}
                           note={rejoin ? `Связь потеряна, восстанавливаем (попытка ${rejoin.attempt} из ${MAX_REJOIN}). Комната и встреча сохранены.` : connectTry ? `Соединение не установилось с первого раза — повторная попытка ${connectTry.attempt} из ${connectTry.max}…` : undefined}
                           lost={stage !== "ready" ? undefined : {
                             label: connLabel,
                             text: rejoin ? `Связь потеряна. Восстанавливаем подключение (попытка ${rejoin.attempt} из ${MAX_REJOIN}). Комната и встреча сохранены.`
                               : state === ConnectionState.Reconnecting ? "Соединение нестабильно. Восстанавливаем его автоматически, встреча продолжается."
                               : "Соединение с комнатой потеряно.",
                           }}
                           onRetry={stage === "ready" && !rejoin && state !== ConnectionState.Reconnecting ? () => { setErr("general", undefined); scheduleRejoin(0); } : undefined} />
        )}

        {/* Сцена: высота постоянна, всё всплывающее (руки, уведомления, баннер общей сцены) — поверх неё, поэтому панель управления не прыгает */}
        <StageView items={st.items} choice={stageChoice} rest={stageRest} mobile={mobile} dense={focus} render={renderItem} badges={badges} label="Сцена встречи"
                   onSwipe={swipe} onEscape={focus ? leaveFocus : st.personal.pins.length ? st.resetPins : undefined}
                   board={boardMounted && !ended && canViewBoard ? () => (
                     <Whiteboard meetingId={join.meeting_id} bus={bus} open={boardVisible} readOnly={!canBoard} fileBase={fileBaseName(room.name, new Date().toISOString())}
                                 onClose={closeBoard} onRemoteChange={(by) => setBoardNews(by || "участник")}
                                 headExtra={<>
                                   <button className="btn mini" onClick={() => st.togglePin("board")} title="Закрепить доску на своей основной сцене (видно только вам)">{pinSet.has("board") ? "Открепить у себя" : "Закрепить у себя"}</button>
                                   {canSpot && <button className="btn mini" onClick={() => spotlight(st.spot.includes("board") ? st.spot.filter((k) => k !== "board") : ["board"])}
                                                       title="Показать доску крупно всем участникам">{st.spot.includes("board") ? "Убрать с общей сцены" : "Показать всем"}</button>}
                                   <button className="btn mini primary" onClick={() => setBoardFocus((f) => !f)} aria-pressed={focus}
                                           title={focus ? "Вернуться к встрече: снова показать участников и правую панель" : "Развернуть доску на всё окно: только у вас, остальные не затронуты"}>{focus ? "Вернуться к встрече" : "Развернуть"}</button>
                                 </>} />
                   ) : undefined}
                   overlay={<>
                     {hands.length > 0 && (
                       <div className="hands-bar" role="status" aria-live="polite">
                         <span className="hands-title"><Icon name="hand" size={15} /> Подняли руку</span>
                         <ol>
                           {hands.map((h) => (
                             <li key={h.identity}><b>{h.name || participants.find((p) => p.identity === h.identity)?.name || "Участник"}</b>
                               {(isLeader || join.client.can_moderate) && !guest && <button type="button" className="hands-x" onClick={() => lowerHand(h.identity)} aria-label="Опустить руку" title="Опустить руку">✕</button>}</li>
                           ))}
                         </ol>
                         <button type="button" className="btn mini ghost" onClick={() => { setHandSoundEnabled(!handSound); setHandSound(!handSound); }}
                                 title="Звуковое уведомление, когда кто-то поднимает руку" aria-pressed={handSound}>{handSound ? "🔔 Звук включён" : "🔕 Звук выключен"}</button>
                       </div>
                     )}
                     {spotTitles.length > 0 && (
                       <div className={`st-spotbar ${st.choice.reason === "spotlight" ? "following" : "own"}`} role="status">
                         <Icon name="spot" size={14} /> <span>{st.spotBy || "Ведущий"} показывает всем: <b>{spotTitles.join(", ")}</b></span>
                         {st.choice.reason === "spotlight"
                           ? (canSpot ? <button className="btn mini ghost" onClick={() => spotlight([])}>Очистить</button>
                                      : <button className="btn mini ghost" onClick={st.ignoreSpot} title="Смотреть свою раскладку; к общей сцене можно вернуться через кнопку «Вид»">Вернуться к своему виду</button>)
                           : <button className="btn mini" onClick={st.follow} title="Сбросить свои закрепления и смотреть то же, что все">Смотреть общую сцену</button>}
                       </div>
                     )}
                     {participants.length === 0 && stage === "ready" && <div className="st-empty muted">Участники появятся здесь.</div>}
                     {presentation && stage === "ready" && participants.length > 0 && split.stage.length === 0 && !ended && <div className="st-wait muted">Ожидаем выступающего: руководитель ещё не в комнате.</div>}
                     {audOpen && presentation && !ended && (
                       <AudiencePanel people={audienceView} canManage={isLeader} onClose={() => setAudOpen(false)}
                                      onGrant={(p) => void giveFloor(p, true)} onLowerHand={(p) => lowerHand(p.identity)}
                                      onCard={(p) => { if (!p.local) setCardOf({ identity: p.identity, name: p.name, role: p.leader ? "Руководитель" : p.floor ? "Есть слово" : undefined }); }} />
                     )}
                     <div className="st-toasts">
                       {liveLeftMin !== null && liveLeftMin <= 15 && !ended && (
                         <div className="alert warn idle-warn" role="alert">
                           <span>Эфир завершится через {Math.max(1, liveLeftMin)} мин.: достигнут предел длительности трансляции. Запись сохранится.</span>
                           <button className="btn mini primary" onClick={() => { const mid = meetingRef.current; if (mid) api.liveExtend(mid).then(lv.refresh, (e) => setErr("general", (e as ApiError).message)); }}>Продлить на час</button>
                         </div>
                       )}
                       {idle.left !== null && !ended && (
                         <div className="alert warn idle-warn" role="alert">
                           <span>Похоже, встреча больше не используется. Она завершится через {idle.left > 60 ? `${Math.ceil(idle.left / 60)} минуты` : `${idle.left} с`}.</span>
                           <span className="row"><button className="btn mini primary" onClick={idle.keep}>Продолжить встречу</button><button className="btn mini ghost" onClick={() => void idleEnd(idle.quietS())}>Завершить сейчас</button></span>
                         </div>
                       )}
                       {welcome && !ended && <div className="alert info welcome" role="status">{welcome} <button className="btn mini ghost" onClick={() => setWelcome(null)}>Скрыть</button></div>}
                       {notice && !ended && <div className={`alert ${notice.kind === "ok" ? "ok" : notice.kind === "warn" ? "error" : "info"}`} role="status">{notice.text} <button className="btn mini ghost" onClick={() => setNotice(null)}>Закрыть</button></div>}
                     </div>
                   </>} />
        {menu.node}
        <div className="controls rbar" role="toolbar" aria-label="Управление встречей">
         <div className="rbar-main">
          <Ctl error={ctlErr.mic} onClose={() => setErr("mic")} extra={micFail && !ended ? (
            <div className="row tight small">
              <button className="btn mini primary" onClick={() => { setErr("mic", undefined); setMicFail(null); void enableMic(); }}>Повторить</button>
              {micFail === "busy" && <span className="muted">Устройство занято — закройте другую программу или выберите другой микрофон через стрелку у кнопки.</span>}
            </div>) : undefined}>
            <RoundButton icon={me?.mic ? "mic" : "micOff"} label={!canMic ? "Слушаете" : me?.mic ? "Микрофон" : "Микрофон выкл."} short={!canMic ? "Слушаете" : "Микрофон"} tone={me?.mic ? "on" : "off"} pressed={!!me?.mic} pulse={!!me?.mic && !!me?.speaking}
                         title={!canMic ? listenerHint : me?.mic ? "Выключить микрофон" : "Включить микрофон"} disabled={ended || stage !== "ready" || !canMic} onClick={() => { setMicFail(null); void toggle("mic"); }}
                         onMore={roomRef.current ? openDevices : undefined} moreLabel="Выбор микрофона, динамиков и камеры" />
          </Ctl>
          {!mobile && <Ctl onClose={() => undefined}>
            <RoundButton icon={soundOff ? "volumeOff" : "volume"} label={soundOff ? "Звук выкл." : "Звук"} short="Звук" tone={soundOff ? "off" : "neutral"} pressed={!soundOff}
                         title={soundOff ? "Включить звук встречи (только у вас)" : "Выключить звук встречи у себя: вы никого не слышите и сигнал руки молчит; остальные слышат друг друга и вас"} disabled={ended || stage !== "ready"} onClick={toggleSound} />
          </Ctl>}
          {showCam && (
            <Ctl error={ctlErr.cam} onClose={() => setErr("cam")}>
              <RoundButton icon={me?.cam ? "video" : "videoOff"} label={me?.cam ? "Камера" : "Камера выкл."} short="Камера" tone={me?.cam ? "on" : "off"} pressed={!!me?.cam}
                           title={!canCam ? listenerHint : me?.cam ? "Выключить камеру" : "Включить камеру"} disabled={ended || stage !== "ready" || !canCam} onClick={() => toggle("cam")}
                           onMore={roomRef.current ? openDevices : undefined} moreLabel="Выбор микрофона, динамиков и камеры" />
            </Ctl>
          )}
          {showScreen && (
            <Ctl error={ctlErr.screen} onClose={() => setErr("screen")}>
              <RoundButton icon={me?.screen ? "screenStop" : "screen"} label={me?.screen ? "Остановить показ" : "Показать экран"} short={me?.screen ? "Стоп" : "Экран"} tone={me?.screen ? "live" : "neutral"} pressed={!!me?.screen}
                           title={!canScreen ? listenerHint : me?.screen ? "Остановить показ экрана" : `Выберите экран, окно или вкладку — трансляция начнётся сразу${join.client.screen_share_audio && withAudio ? " (со звуком)" : ""}`} disabled={ended || stage !== "ready" || !canScreen} onClick={() => toggle("screen")} />
            </Ctl>
          )}
          {canViewBoard && !mobile && <Ctl onClose={() => undefined}>
            <RoundButton icon="board" label={boardNews && !boardVisible ? "Доска · обновлена" : "Доска"} short={boardNews && !boardVisible ? "Доска ●" : "Доска"} tone={boardVisible ? "on" : "neutral"} pressed={boardVisible} disabled={ended}
                         title={canBoard ? "Общая доска для схем: рисуют участники, схема сохраняется со встречей" : "Общая доска: вы можете смотреть. Править — руководитель или тот, кому дали слово"}
                         onClick={toggleBoard} />
          </Ctl>}
          {!mobile && <Ctl onClose={() => undefined}>
            <RoundButton icon="layout" label="Вид" tone={st.personal.layout !== "auto" || st.personal.pins.length ? "on" : "neutral"} disabled={ended}
                         title="Вид сцены: авто, сетка, сцена, рядом; сбросить закрепления. Меняет раскладку только у вас"
                         onClick={(e) => { const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); menu.openAt(r.left, r.top - 8, layoutItems(), { above: true, anchor: e.currentTarget }); }} />
          </Ctl>}
          <Ctl onClose={() => undefined}>
            <RoundButton icon="hand" label={myHand ? "Опустить руку" : "Поднять руку"} short="Рука" tone={myHand ? "on" : "neutral"} pressed={myHand} disabled={ended}
                         title={myHand ? "Опустить руку" : "Поднять руку: все увидят отметку, а вы встанете в очередь"} onClick={toggleHand} />
          </Ctl>
          {presentation && (
            <Ctl onClose={() => undefined}>
              <RoundButton icon="users" label={`Зрители: ${audienceView.length}`} short="Зрители" tone={audOpen ? "on" : "neutral"} pressed={audOpen} disabled={ended}
                           title="Список зрителей: число, поиск по имени, поднятые руки. Руководитель даёт слово отсюда" onClick={() => setAudOpen((o) => !o)} />
            </Ctl>
          )}
          <Ctl onClose={() => undefined}>
            <RoundButton icon="chat" label="Чат" tone="neutral" title="Открыть чат встречи" disabled={ended} onClick={() => { setTCollapsed(false); if (window.innerWidth > 1000) lsSet("room.tcollapsed", "0"); setChatSignal((n) => n + 1); setBoardFocus(false); }} />
          </Ctl>
          <Ctl error={ctlErr.rec ?? ctlErr.vid ?? ctlErr.tr} onClose={() => { setErr("rec"); setErr("vid"); setErr("tr"); }}>
            <RoundButton icon="more" label="Ещё" tone={recording || video?.recording || lv.state?.live ? "rec" : "neutral"} badge={recording || !!video?.recording || !!lv.state?.live || (mobile && !!boardNews && !boardVisible) || (mobile && soundOff)} disabled={ended}
                         title="Шумоподавление, устройства, запись, транскрибация и другие действия"
                         onClick={(e) => { const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); menu.openAt(r.left, r.top - 8, moreItems(), { above: true, anchor: e.currentTarget }); }} />
          </Ctl>
         </div>
         <div className="rbar-end">{/* завершающие действия — отдельная подгруппа; подтверждение — окном, а не вставкой в панель, чтобы раскладка не прыгала */}
          {guest || !join.client.can_control || mobile
            ? (mobile ? null : <div className="rbar-slot" aria-hidden />)
            : <RoundButton icon="power" label="Завершить для всех" short="Завершить" tone="neutral" title="Завершить встречу для всех участников" disabled={ended} onClick={() => setConfirmEnd(true)} />}
          <RoundButton icon="hangup" label="Выйти" tone="danger" title="Выйти из комнаты (встреча продолжится у остальных)" onClick={leave} />
         </div>
        </div>
        {devPop && roomRef.current && (
          <div className="dev-pop" role="dialog" aria-label="Устройства" style={{ left: devPop.left, bottom: devPop.bottom, maxHeight: `min(560px, calc(100dvh - ${devPop.bottom}px - var(--hdr, 57px) - 8px))` }}>
            <div className="dev-head"><span>Устройства</span><button type="button" className="icon-btn" onClick={() => setDevPop(null)} aria-label="Закрыть"><Icon name="close" size={16} /></button></div>
            <DevicePanel room={roomRef.current} prefs={micPrefs} onPrefs={applyMicPrefs} inline />
          </div>
        )}
        {confirmOffAir && <ConfirmDialog title="Завершить эфир?" confirmLabel="Да, завершить эфир" onClose={() => setConfirmOffAir(false)}
                                         body={<p>Зрители увидят «Эфир завершён». Запись эфира сохранится; участники останутся в комнате и могут продолжить разговор без трансляции.</p>}
                                         onConfirm={() => { setConfirmOffAir(false); api.setLive(join.meeting_id, false).then(lv.refresh, (e) => setNotice({ kind: "warn", text: `Эфир не остановлен: ${(e as ApiError).message}` })); }} />}
        {confirmEnd && <ConfirmDialog title="Завершить встречу для всех?" confirmLabel="Да, завершить" onClose={() => setConfirmEnd(false)}
                                      body={<p>Встреча закончится у всех участников. Стенограмма и материалы сохранятся.</p>} onConfirm={endForAll} />}
        {ctlErr.device && <div className="alert error" role="alert">Устройство: {ctlErr.device} <button className="btn mini" onClick={() => setErr("device")}>Закрыть</button></div>}
        <div ref={audioBox} className="hidden-audio" aria-hidden />
      </section>
      <div className="splitter" role="separator" aria-orientation="vertical" aria-label="Изменить ширину транскрипции (стрелки влево/вправо)" tabIndex={0}
           onPointerDown={tCollapsed ? undefined : onSplitDown} onKeyDown={tCollapsed ? undefined : onSplitKey} hidden={tCollapsed} />
      {cardOf && <ParticipantCardDialog meetingId={join.meeting_id} identity={cardOf.identity} name={cardOf.name} role={cardOf.role} localMuted={localMuted.has(cardOf.identity)} onToggleLocalMute={() => toggleLocalMuted(cardOf.identity)} onClose={() => setCardOf(null)} />}
      {liveOpen && lv.state && join && <LiveDialog meetingId={join.meeting_id} room={room} state={lv.state} startOpts={lv.startOpts} onStartOpts={lv.setStartOpts} onStart={lv.start} onChanged={lv.refresh} onClose={() => setLiveOpen(false)} onSpeakerPassword={async (pw) => { await api.manage.patch(room.id, { password: pw }); }}
        onDiag={lv.state.can_control ? () => { setLiveOpen(false); setDiagOpen(true); } : undefined} />}
      {diagOpen && join && <Suspense fallback={null}><LiveDiagPanel meetingId={join.meeting_id} roomId={room.id} onClose={() => setDiagOpen(false)} /></Suspense>}
      {manageOpen && <Suspense fallback={null}><RoomManageDialog roomId={room.id} onClose={() => setManageOpen(false)} /></Suspense>}
      {meetingSettingsOpen && <Suspense fallback={null}><MeetingSettingsDialog meetingId={join.meeting_id} roomId={room.id} onClose={() => setMeetingSettingsOpen(false)} /></Suspense>}
      {phoneOpen && <Suspense fallback={null}><PhoneDialog roomId={room.id} onClose={() => setPhoneOpen(false)} /></Suspense>}
      <TranscriptPanel meetingId={join.meeting_id} enabled={serverTranscript} paused={!transcribing} recording={recording} canAttach={join.client.attachments !== false} asrReady={asrReady} asrLost={asrLost} collapsed={tCollapsed}
                       onToggleCollapsed={toggleCollapsed} onMeetingEnded={onMeetingEnded} onEvent={onLive} onStatus={onSocketStatus}
                       bus={bus} guestToken={guest ? guest.info.guest_token : null} selfName={guest ? `${guest.info.display_name} (гость)` : selfName} openChatSignal={chatSignal}
                       questions={showLiveQuestions({ broadcastRoom: !!join.client.broadcast, canControl: !!lv.state?.can_control, wasLive: wasLive.current })} prep={!!join.client.broadcast && !!lv.state && !lv.state.live} />
      {pipPortal}
    </div>
  );
}
