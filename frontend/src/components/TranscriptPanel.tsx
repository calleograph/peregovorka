import { memo, type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import { transcriptionStoppedText } from "../recordingNotice";
import { api, type Segment } from "../api";
import { LiveBus, LiveSocket, type LiveEvent, type SocketStatus } from "../liveSocket";
import { fetchTranscript, formatTime, mergeSegment, mergeSegments, transcriptCopyText } from "../transcript";
import { copyText } from "../util";
import { useContextMenu, type MenuItem } from "./ContextMenu";
import { chatSoundEnabled, playChatSound, setChatSoundEnabled } from "../chatSound";
import { type Collapsed, flexFor, loadRatio, ratioFromPointer, saveRatio, clampRatio } from "../panelSplit";
import ChatPanel from "./ChatPanel";
import LiveQuestionsPanel from "./LiveQuestionsPanel";
import { Icon } from "./Icons";

interface Props {
  meetingId: string;
  enabled: boolean;
  /** Транскрибация приостановлена руководителем. */
  paused?: boolean;
  /** Фактически идёт аудиозапись встречи (для честного текста об остановке транскрибации). */
  recording?: boolean;
  /** Вложения в чат разрешены. */
  canAttach?: boolean;
  /** Транскрибация (ASR) готова к работе. Вход в комнату от неё не зависит. */
  asrReady?: boolean;
  /** Транскрибация была готова и пропала (ASR перегружен/перезапускается). Звонок продолжается. */
  asrLost?: boolean;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
  onMeetingEnded?: () => void;
  onEvent?: (e: LiveEvent) => void;
  onStatus?: (s: SocketStatus) => void;
  /** Общий поток событий комнаты (чат, доска): сокет у панели один. */
  bus?: LiveBus;
  /** Гость: стенограммы не получает (только чат), сокет подтверждается токеном гостя. */
  guestToken?: string | null;
  selfName?: string;
  /** Просьба открыть вкладку чата (например, из кнопки управления). Меняется — вкладка переключается. */
  openChatSignal?: number;
  /** Комната трансляции: вверху панели — переключатель «Вопросы» (зрителей эфира, по умолчанию) / «Транскрибация». */
  questions?: boolean;
  /** Комната трансляции до «Выйти в эфир»: транскрибация ещё не началась (а не «остановлена»). */
  prep?: boolean;
}

type Tab = "questions" | "transcript" | "chat";

/** Широкий экран: транскрипция и чат видны одновременно (верх/низ). Узкий — прежние вкладки. */
function useWide(): boolean {
  const q = "(min-width: 861px)";
  const [w, setW] = useState(() => (typeof window !== "undefined" && window.matchMedia ? window.matchMedia(q).matches : true));
  useEffect(() => {
    if (!window.matchMedia) return;
    const m = window.matchMedia(q);
    const on = () => setW(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return w;
}

function statusText(s: SocketStatus, now: number): { text: string; cls: "ok" | "off" | "bad" } {
  switch (s.state) {
    case "online": return { text: "Подключено", cls: "ok" };
    case "connecting": return { text: "Подключение…", cls: "off" };
    case "denied": return { text: s.message ?? "Нет доступа", cls: "bad" };
    default: {
      const left = s.retryAt ? Math.max(0, Math.ceil((s.retryAt - now) / 1000)) : 0;
      return { text: `Нет связи — переподключение${s.attempt ? ` (попытка ${s.attempt}${left ? `, через ${left} с` : ""})` : ""}…`, cls: "bad" };
    }
  }
}

const uttMenu = (s: Segment): MenuItem[] => [
  { id: "text", label: "Копировать реплику", icon: "copy", onSelect: () => void copyText(s.text) },
  { id: "full", label: "Копировать с именем и временем", icon: "copy", onSelect: () => void copyText(`[${formatTime(s.started_at)}] ${s.display_name}: ${s.text}`) },
];

/** Реплики отдельно от панели: комната перерисовывается при каждой смене говорящего, а за два часа реплик набираются тысячи. */
const Utterances = memo(function Utterances({ segments, onContextMenu }: { segments: Segment[]; onContextMenu: ReturnType<typeof useContextMenu>["onContextMenu"] }) {
  return <>{segments.map((s) => (
    <p key={s.uid} className="utt" onContextMenu={onContextMenu(() => uttMenu(s))}>
      <span className="time">{formatTime(s.started_at)}</span>
      <strong>{s.display_name}</strong>
      <span>{s.text}</span>
    </p>
  ))}</>;
});

/** Живая транскрибация: история встречи + новые реплики по WebSocket (без перезагрузки страницы). */
export default function TranscriptPanel({ meetingId, enabled, paused = false, recording = false, canAttach = true, asrReady = true, asrLost = false, collapsed = false, onToggleCollapsed, onMeetingEnded, onEvent: forward, onStatus, bus: busProp, guestToken = null, selfName, openChatSignal, questions: qProp = false, prep = false }: Props) {
  const guest = !!guestToken;
  const questions = qProp && !guest;
  const [tab, setTab] = useState<Tab>(guest ? "chat" : questions ? "questions" : "transcript");
  const [top, setTop] = useState<"questions" | "transcript">("questions");       // верхняя часть широкой панели в комнате трансляции
  const [qNew, setQNew] = useState(0);
  const [unread, setUnread] = useState(0);
  const ownBus = useRef(new LiveBus());
  const bus = busProp ?? ownBus.current;
  const [segments, setSegments] = useState<Segment[]>([]);
  const [status, setStatus] = useState<SocketStatus>({ state: "connecting", attempt: 0 });
  const [now, setNow] = useState(Date.now());
  const boxRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const wide = useWide();
  const split = wide && !guest;
  const [ratio, setRatio] = useState(loadRatio);
  const [part, setPart] = useState<Collapsed>(null);
  const [soundOn, setSoundOn] = useState(chatSoundEnabled);
  const bodyRef = useRef<HTMLDivElement>(null);
  const { onContextMenu, node: menuNode } = useContextMenu();
  const [copied, setCopied] = useState("");
  const copyAll = async () => {          // вся накопленная транскрипция (из состояния панели), а не только то, что сейчас видно на экране
    const ok = await copyText(transcriptCopyText(segments));
    setCopied(ok ? "Транскрипция скопирована" : "Не удалось скопировать — выделите текст вручную");
    window.setTimeout(() => setCopied(""), 2200);
  };
  const cb = useRef({ onMeetingEnded, forward, onStatus });
  cb.current = { onMeetingEnded, forward, onStatus };

  useEffect(() => {
    let cancelled = false;
    let lastId = 0;     // последний id, полученный по REST: после переподключения догружается только новое, а длинная встреча не обрывается на первых 2000 репликах
    setSegments([]);
    let queue = Promise.resolve();
    const load = () => {
      if (guest) return; // стенограмма гостю не отдаётся
      queue = queue.then(() => cancelled ? undefined : fetchTranscript((after) => api.transcript(meetingId, after), lastId)      // по очереди: подписка на события догоняет первую загрузку и берёт только новое
        .then((t) => { if (cancelled) return; lastId = t.lastId; setSegments((cur) => mergeSegments(cur, t.segments)); })).catch(() => undefined);
    };
    const sock = new LiveSocket(meetingId, (e) => {
      if (e.type === "segment") setSegments((cur) => mergeSegment(cur, e.segment));
      else if (e.type === "meeting_ended") cb.current.onMeetingEnded?.();
      bus.emit(e);
      cb.current.forward?.(e);
    }, (s) => { setStatus(s); cb.current.onStatus?.(s); }, () => { bus.resync(); load(); }, guestToken); // после (пере)подключения — догрузка пропущенного: здесь, в чате и на доске
    sock.start();
    load();
    return () => { cancelled = true; sock.stop(); };
  }, [meetingId, bus, guest, guestToken]);

  const showChat = useRef(() => undefined as void);
  showChat.current = () => { setTab("chat"); setPart((p) => (p === "bottom" ? null : p)); if (collapsed) onToggleCollapsed?.(); };
  useEffect(() => { if (openChatSignal) showChat.current(); }, [openChatSignal]);
  useEffect(() => {                       // «Упомянуть в чате»: имя вписывает ChatPanel, а чат при этом должен быть на виду
    const on = () => showChat.current();
    window.addEventListener("pg:mention", on);
    return () => window.removeEventListener("pg:mention", on);
  }, []);

  useEffect(() => {
    if (status.state !== "reconnecting") return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [status.state]);

  useEffect(() => {
    const el = boxRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [segments, collapsed, tab]);

  const onScroll = () => {
    const el = boxRef.current;
    if (el) stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  };

  const st = statusText(status, now);
  // Свёрнутая панель остаётся на странице (содержимое скрыто стилями): черновик, вложения и счётчик непрочитанного живут в чате, а не в кнопке
  const rail = collapsed && (
    <button type="button" className="rail-btn" onClick={onToggleCollapsed} title={guest ? "Развернуть чат" : "Развернуть транскрипцию и чат"} aria-label={guest ? "Развернуть чат" : "Развернуть транскрипцию и чат"}>
      <span className="rail-chevron" aria-hidden><Icon name="chevronL" size={20} /></span>
      {unread > 0 && <span className="unread-dot" aria-label={`Непрочитанных сообщений: ${unread}`}>{unread}</span>}
      {questions && qNew > 0 && <span className="unread-dot q" aria-label={`Новых вопросов зрителей: ${qNew}`}>?{qNew}</span>}
      <span className="rail-label">{guest ? "Чат" : "Транскрипция и чат"}{!guest && segments.length ? ` · ${segments.length}` : ""}</span>
      <span className={`dot ${st.cls}`} title={st.text} />
    </button>
  );
  const asideLabel = `${guest ? "Чат" : "Транскрипция и чат"}${collapsed ? " (панель свёрнута)" : ""}`;
  const head = (
    <div className="row side-head">
      {split ? <b className="side-title">{questions ? "Эфир и чат" : "Транскрипция и чат"}</b> : (
        <div className="tabs side-tabs" role="tablist">
          {questions && <button role="tab" aria-selected={tab === "questions"} className={`tab ${tab === "questions" ? "active" : ""}`} onClick={() => setTab("questions")}>
            Вопросы{qNew > 0 && <span className="unread-dot" aria-label={`Новых вопросов: ${qNew}`}>{qNew}</span>}</button>}
          {!guest && <button role="tab" aria-selected={tab === "transcript"} className={`tab ${tab === "transcript" ? "active" : ""}`} onClick={() => setTab("transcript")}>{questions ? "Транскрибация" : "Транскрипция"}</button>}
          <button role="tab" aria-selected={tab === "chat"} className={`tab ${tab === "chat" ? "active" : ""}`} onClick={() => setTab("chat")}>
            Чат{unread > 0 && <span className="unread-dot" aria-label={`Непрочитанных сообщений: ${unread}`}>{unread}</span>}
          </button>
        </div>
      )}
      <span className={`dot ${st.cls}`} title={st.text} />
      <div className="spacer" />
      {onToggleCollapsed && <button type="button" className="icon-btn" onClick={onToggleCollapsed} title="Свернуть панель" aria-label="Свернуть панель"><Icon name="chevronR" size={18} /></button>}
    </div>
  );
  const copyBtn = (
    <button type="button" className="icon-btn" onClick={() => void copyAll()} disabled={!segments.length} title="Скопировать всю транскрипцию" aria-label="Скопировать всю транскрипцию"><Icon name="copy" size={15} /></button>
  );
  const transcriptBody = (
    <>
      {menuNode}
      <span className="sr-only" role="status" aria-live="polite">{copied}</span>
      {copied && <div className="tp-note small" aria-hidden>{copied}</div>}
      {(!split || questions) && <div className="row" style={{ justifyContent: "flex-end" }}>{copyBtn}</div>}
      {!enabled && <p className="muted">В этой комнате транскрибация отключена.</p>}
      {enabled && paused && <div className="alert info" role="status">{prep ? "Подготовка к эфиру: транскрибация начнётся, когда руководитель нажмёт «Выйти в эфир»." : `${transcriptionStoppedText(recording, false)}. Звонок продолжается; реплики за это время в стенограмму не попадут.`}</div>}
      {enabled && !paused && !asrReady && <div className="alert info" role="status">{asrLost ? "Транскрибация временно недоступна — звонок продолжается. Реплики вернутся, когда сервис распознавания восстановится." : "Транскрибация запускается — звонок уже работает. Реплики появятся, как только сервис распознавания будет готов."}</div>}
      <div className="transcript-list" ref={boxRef} onScroll={onScroll} role="log" aria-live="off">
        {!collapsed && <Utterances segments={segments} onContextMenu={onContextMenu} />}
        {enabled && asrReady && !paused && segments.length === 0 && <p className="muted">Реплики появятся здесь по мере разговора.</p>}
      </div>
    </>
  );

  if (!split) {
    return (
      <aside className={`transcript card ${collapsed ? "collapsed" : ""}`} aria-label={asideLabel}>
        {rail}
        {head}
        {st.cls !== "ok" && <div className="muted small">{st.text}</div>}
        <ChatPanel meetingId={meetingId} bus={bus} visible={!collapsed && tab === "chat"} selfName={selfName} onUnread={setUnread} canAttach={canAttach} />
        {questions && <div hidden={tab !== "questions"} className="tp-q"><LiveQuestionsPanel meetingId={meetingId} bus={bus} onCount={setQNew} /></div>}
        {tab === "transcript" && !guest && transcriptBody}
      </aside>
    );
  }

  const onDividerDown = (e: PointerEvent<HTMLDivElement>) => {
    const box = bodyRef.current;
    if (!box) return;
    e.preventDefault();
    (e.currentTarget as HTMLDivElement).setPointerCapture(e.pointerId);
    const move = (ev: globalThis.PointerEvent) => { const r = box.getBoundingClientRect(); setRatio(ratioFromPointer(ev.clientY, r.top, r.height)); };
    const up = (ev: globalThis.PointerEvent) => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
      const r = box.getBoundingClientRect(); saveRatio(ratioFromPointer(ev.clientY, r.top, r.height));
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  };
  const onDividerKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const d = e.key === "ArrowUp" ? -0.05 : e.key === "ArrowDown" ? 0.05 : 0;
    if (!d) return;
    e.preventDefault();
    const r = clampRatio(ratio + d); setRatio(r); saveRatio(r);
  };
  const toggle = (which: "top" | "bottom") => setPart((cur) => (cur === which ? null : which));
  const paneBtns = (which: "top" | "bottom", what: string, compact = false) => (
    <span className="pane-btns">
      <button type="button" className="icon-btn" onClick={() => toggle(which)} aria-pressed={part === which}
              title={part === which ? `Развернуть: ${what}` : `Свернуть: ${what}`} aria-label={part === which ? `Развернуть: ${what}` : `Свернуть: ${what}`}>
        <span style={{ display: "inline-flex", transform: part === which ? "rotate(-90deg)" : "none", transition: "transform .2s" }}><Icon name="chevronD" size={16} /></span></button>
      {!compact && <button type="button" className="icon-btn" onClick={() => toggle(which === "top" ? "bottom" : "top")} aria-pressed={part === (which === "top" ? "bottom" : "top")}
              title={`На всю панель: ${what}`} aria-label={`На всю панель: ${what}`}><Icon name="expandAll" size={15} /></button>}
    </span>
  );
  return (
    <aside className={`transcript card ${collapsed ? "collapsed" : "split"}`} aria-label={asideLabel}>
      {rail}
      {head}
      {st.cls !== "ok" && <div className="muted small">{st.text}</div>}
      <div className="tp-body" ref={bodyRef}>
        <section className={`tp-pane tp-top ${part === "top" ? "min" : ""}`} style={{ flex: flexFor("top", ratio, part) }} aria-label={questions ? "Вопросы и транскрибация" : "Транскрипция"}>
          <div className="tp-head">
            {questions ? (
              <div className="seg tp-seg" role="tablist" aria-label="Верх панели">
                <button type="button" role="tab" aria-selected={top === "questions"} className={top === "questions" ? "on" : ""} onClick={() => setTop("questions")}>
                  Вопросы{qNew > 0 && <span className="unread-dot" aria-label={`Новых вопросов: ${qNew}`}>{qNew}</span>}</button>
                <button type="button" role="tab" aria-selected={top === "transcript"} className={top === "transcript" ? "on" : ""} onClick={() => setTop("transcript")}>Транскрибация</button>
              </div>
            ) : <><b>Транскрипция</b>{segments.length ? <span className="muted small">{segments.length}</span> : null}</>}
            {!questions && <><span className="spacer" />{copyBtn}</>}{paneBtns("top", questions ? "вопросы и транскрибацию" : "транскрипцию", questions)}</div>
          {part !== "top" && questions && <div className="tp-content tp-q" hidden={top !== "questions"}><LiveQuestionsPanel meetingId={meetingId} bus={bus} onCount={setQNew} /></div>}
          {part !== "top" && <div className="tp-content" hidden={questions && top !== "transcript"}>{transcriptBody}</div>}
        </section>
        {part === null && <div className="tp-divider" role="separator" aria-orientation="horizontal" aria-label="Изменить высоту транскрипции и чата (стрелки вверх/вниз)"
                               aria-valuenow={Math.round(ratio * 100)} aria-valuemin={15} aria-valuemax={85} tabIndex={0} onPointerDown={onDividerDown} onKeyDown={onDividerKey}
                               onDoubleClick={() => { setRatio(0.65); saveRatio(0.65); }} title="Потяните, чтобы изменить высоту; двойной щелчок — по умолчанию" />}
        <section className={`tp-pane tp-bottom ${part === "bottom" ? "min" : ""}`} style={{ flex: flexFor("bottom", ratio, part) }} aria-label="Чат">
          <div className="tp-head"><b>Чат</b>{unread > 0 && part === "bottom" && <span className="unread-dot" aria-label={`Непрочитанных сообщений: ${unread}`}>{unread}</span>}<span className="spacer" />
            <button type="button" className="icon-btn" aria-pressed={soundOn} onClick={() => { setChatSoundEnabled(!soundOn); setSoundOn(!soundOn); if (!soundOn) playChatSound(true); }}
                    title={soundOn ? "Звук новых сообщений включён (нажмите, чтобы выключить)" : "Звук новых сообщений выключен"} aria-label="Звук новых сообщений">{soundOn ? "🔔" : "🔕"}</button>
            {paneBtns("bottom", "чат")}</div>
          <div className="tp-content" hidden={part === "bottom"}>
            <ChatPanel meetingId={meetingId} bus={bus} visible={!collapsed && part !== "bottom"} selfName={selfName} onUnread={setUnread} canAttach={canAttach} />
          </div>
        </section>
      </div>
    </aside>
  );
}
