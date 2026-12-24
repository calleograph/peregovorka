import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, releaseOnUnload, type ApiError, type ExportFormat, type Meeting, type MeetingRecording, type ProtocolItem, type ProtocolKind, type Segment } from "../api";
import BoardViewer from "../board/BoardViewer";
import ChatPanel from "../components/ChatPanel";
import { Icon } from "../components/Icons";
import Menu from "../components/Menu";
import RecordingsBlock from "../components/RecordingsBlock";
import MapTab from "../components/MapTab";
import { useMeetingAdmin } from "../components/MeetingAdminActions";
import RoomIcon from "../components/RoomIcon";
import AccessDialog from "../components/AccessDialog";
import RoomJournal from "../components/RoomJournal";
import DeliveryLog from "../components/DeliveryLog";
import SendMaterialsDialog from "../components/SendMaterialsDialog";
import ProtocolDialog from "../components/ProtocolDialog";
import { docState, generationLine } from "../components/GenerationInfo";
import ProtocolViewer from "../components/ProtocolViewer";
import { fetchTranscript, formatTime, mergeSegments, renderProtocol, transcriptText } from "../transcript";
import { findSegment } from "../mapExport";
import LiveQuestionsPanel from "../components/LiveQuestionsPanel";
import { useToast } from "../components/Toast";
import { bytes, copyText, downloadText, duration, fileBase, fmt } from "../util";

const FORMATS: [ExportFormat, string][] = [["docx", "Word (.docx)"], ["pdf", "PDF (.pdf)"], ["md", "Markdown (.md)"], ["txt", "Обычный текст (.txt)"]];
const KIND_TITLE: Record<string, string> = { protocol: "Протокол", summary: "Резюме", transcript: "Стенограмма" };

// Доступ участника к завершённой встрече действует, пока открыта её страница. Уход со страницы освобождает доступ;
// «задержка» нужна, чтобы повторная инициализация эффекта (StrictMode, быстрый возврат) не сняла доступ ошибочно.
const pendingRelease = new Map<string, number>();
function useReleaseOnLeave(meetingId: string) {
  useEffect(() => {
    window.clearTimeout(pendingRelease.get(meetingId));
    pendingRelease.delete(meetingId);
    const onHide = () => releaseOnUnload(meetingId, true);
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      pendingRelease.set(meetingId, window.setTimeout(() => { pendingRelease.delete(meetingId); releaseOnUnload(meetingId); }, 400));
    };
  }, [meetingId]);
}

const FORMING = "Документ формируется. Он появится в списке ниже и откроется автоматически.";

export default function MeetingPage({ isAdmin }: { isAdmin: boolean }) {
  const { meetingId = "" } = useParams();
  const navigate = useNavigate();
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [protocols, setProtocols] = useState<ProtocolItem[]>([]);
  const [recordings, setRecordings] = useState<MeetingRecording[]>([]);
  const [xfer, setXfer] = useState("");
  const [sendOpen, setSendOpen] = useState(false);
  const [accessOpen, setAccessOpen] = useState(false);
  const [logKey, setLogKey] = useState(0);
  const [boardWarm, setBoardWarm] = useState(false);          // редактор схемы подгружается за кадром после открытия карточки (не мешая стенограмме и протоколам)
  const [openId, setOpenId] = useState<string | null>(null);
  const [opened, setOpened] = useState<ProtocolItem | null>(null);
  const [dialog, setDialog] = useState<{ kind: ProtocolKind; instruction?: string } | null>(null);
  const [tab, setTab] = useState<"docs" | "transcript" | "map" | "chat" | "board" | "audio" | "journal" | "questions">("docs");
  const [qCount, setQCount] = useState(0);
  useEffect(() => { api.liveQuestions(meetingId).then((f) => setQCount(f.items.length)).catch(() => undefined); }, [meetingId]);     // вопросы зрителей эфира — если эфир был
  const [focusSeg, setFocusSeg] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const prevPending = useRef<Set<string>>(new Set());
  const shown = useRef("");                       // встреча на экране: ответ, пришедший после ухода, опрос не продолжает
  useReleaseOnLeave(meetingId);

  const loadProtocols = useCallback(async () => {
    const list = await api.protocols(meetingId).catch(() => null);
    if (shown.current !== meetingId) return [];
    if (!list) {                                  // разовый сбой не прекращает ожидание документа
      window.clearTimeout(timer.current);
      if (prevPending.current.size) timer.current = window.setTimeout(loadProtocols, 5000);
      return [];
    }
    setProtocols(list);
    const pending = new Set(list.filter((p) => p.status === "pending" || p.status === "running").map((p) => p.id));
    for (const p of list) if (p.status === "ready" && prevPending.current.has(p.id)) { setOpenId(p.id); setNotice((n) => (n === FORMING ? "" : n)); } // только что готовый — сразу показываем
    prevPending.current = pending;
    window.clearTimeout(timer.current);
    if (pending.size) timer.current = window.setTimeout(loadProtocols, 3000); // ждём LLM
    return list;
  }, [meetingId]);

  const loadMeeting = useCallback(() => api.meeting(meetingId).then(setMeeting).catch((e) => setError((e as ApiError).message)), [meetingId]);
  const moveRecordings = async (direction: "to_external" | "to_local") => {
    const q = direction === "to_external" ? "Перенести записи этой встречи во внешнее хранилище? Файлы проверяются и только затем удаляются с локального диска." : "Вернуть записи этой встречи на локальный диск? Файлы проверяются и только затем удаляются из внешнего хранилища.";
    if (!window.confirm(q)) return;
    try { await api.admin.startTransfer({ direction, meeting_id: meetingId }); setXfer("Перенос запущен в фоне; ход — «Администрирование → Файловые хранилища → Перенос данных»."); }
    catch (e) { setXfer((e as ApiError).message); }
  };
  const loadRecordings = useCallback(() => { if (isAdmin) void api.meetingRecordings(meetingId).then(setRecordings).catch(() => setRecordings([])); }, [meetingId, isAdmin]);

  useEffect(() => {
    shown.current = meetingId;
    void loadMeeting();
    void loadProtocols().then((l) => { const first = l.find((p) => p.status === "ready"); if (first) setOpenId((cur) => cur ?? first.id); });
    loadRecordings();
    fetchTranscript((after) => api.transcript(meetingId, after))
      .then(({ segments: all }) => setSegments(mergeSegments([], all)))
      .catch((e) => setError((e as ApiError).message));
    return () => { shown.current = ""; window.clearTimeout(timer.current); };
  }, [meetingId, loadMeeting, loadProtocols, loadRecordings]);

  useEffect(() => {
    if (!openId) { setOpened(null); return; }
    let cancelled = false;
    const list = protocols.find((p) => p.id === openId);
    if (list?.status !== "ready") { setOpened(list ?? null); return; }
    api.protocol(meetingId, openId).then((p) => { if (!cancelled) setOpened(p); }).catch((e) => { if (!cancelled) setError((e as ApiError).message); });
    return () => { cancelled = true; };
  }, [openId, meetingId, protocols]);

  const [toastNode, toast] = useToast();
  // Переход от темы карты к первоисточнику: открываем стенограмму и прокручиваем к реплике (если стенограмма уже удалена по сроку хранения — честно говорим об этом)
  const gotoSource = useCallback((sec: number, segmentId: number | null) => {
    if (!meeting) return;
    const hit = findSegment(segments, meeting.started_at, sec, segmentId);
    if (!hit) { toast("Исходная стенограмма недоступна: возможно, удалена согласно сроку хранения", "error"); return; }
    setTab("transcript"); setFocusSeg(hit.id);
  }, [meeting, segments, toast]);
  useEffect(() => {
    if (tab !== "transcript" || focusSeg == null) return;
    const node = document.getElementById(`seg-${focusSeg}`);
    node?.scrollIntoView({ block: "center", behavior: "smooth" });
    const t = window.setTimeout(() => setFocusSeg(null), 4000);
    return () => window.clearTimeout(t);
  }, [tab, focusSeg]);
  const text = useMemo(() => meeting
    ? renderProtocol(meeting.room_name, meeting.started_at, meeting.participants.map((p) => p.display_name), segments) : "", [meeting, segments]);

  const onStarted = async (id: string) => {
    setNotice(FORMING);
    await loadProtocols();
    setOpenId(id); setTab("docs");
  };
  const afterDelete = (id: string) => { setOpenId((cur) => (cur === id ? null : cur)); void loadProtocols(); void loadMeeting(); };

  const boardUsedEarly = (meeting?.whiteboard_shapes ?? 0) > 0 && !!meeting?.ended_at;
  useEffect(() => {
    if (!boardUsedEarly) return;
    const t = window.setTimeout(() => setBoardWarm(true), 2500);      // сначала карточка и метаданные, тяжёлое — потом
    return () => window.clearTimeout(t);
  }, [boardUsedEarly]);

  const adminActs = useMeetingAdmin(meeting ?? { id: meetingId, room_name: "", recordings: 0, ended_at: null }, () => { void loadMeeting(); loadRecordings(); void loadProtocols(); }, () => navigate("/history"));
  if (error && !meeting) return <div className="alert error">{error}</div>;
  if (!meeting) return <div className="muted">Загрузка…</div>;
  const finished = !!meeting.ended_at;
  const chatCount = meeting.chat_messages ?? 0;
  const boardUsed = (meeting.whiteboard_shapes ?? 0) > 0;
  const canGen = isAdmin || !!meeting?.can_generate;      // формировать документы: администратор, руководитель комнаты, организатор (сервер проверяет так же)
  const canMake = finished && (segments.length > 0 || chatCount > 0 || boardUsed); // протокол строится по речи, чату и схеме вместе

  return (
    <section>
      <p className="row" style={{ gap: 16, flexWrap: "wrap" }}><Link to="/history">← К истории</Link>
        {meeting.room_id && <Link to={`/history/rooms/${meeting.room_id}`} title="Как темы этой комнаты развивались от встречи к встрече">Эволюция обсуждений комнаты →</Link>}</p>
      <div className="row"><RoomIcon name={meeting.room_name} icon={meeting.room_icon} size={34} /><h1 style={{ margin: 0 }}>{meeting.room_name}</h1>{!finished && <span className="badge rec">идёт</span>}</div>
      <p className="muted">{fmt(meeting.started_at)} — {meeting.ended_at ? `${fmt(meeting.ended_at)} (${duration(meeting.started_at, meeting.ended_at)})` : "идёт"} · Участвовали: {meeting.participants.map((p) => p.display_name).join(", ") || "—"}
        {(chatCount > 0 || boardUsed) && <> · Материалы: {chatCount > 0 && `чат (${chatCount})`}{chatCount > 0 && boardUsed && ", "}{boardUsed && "общая доска (схема)"}</>}</p>
      {meeting.participants.some((p) => p.email) && (
        <p className="small muted guest-mails">Почта гостей (видна только организаторам): {meeting.participants.filter((p) => p.email).map((p, i) => (
          <span key={p.guest_id ?? i}>{i ? "; " : ""}{p.display_name} — <span className="sel">{p.email}</span>{p.materials_consent ? " (согласен получать материалы)" : ""}</span>))}</p>
      )}
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}
      {finished && meeting.access_temporary && <div className="alert warn" role="note"><b>Не закрывайте эту страницу, пока не сохранили нужное.</b> После выхода доступ к материалам встречи закрывается (если администратор не разрешил иначе).</div>}
      {finished && isAdmin && <div className="alert info small">Участники видят материалы, пока открыта эта страница; после выхода доступ закрывается (если не разрешено иначе). Вы как администратор видите всё всегда.</div>}

      <div className="row" style={{ margin: "10px 0" }}>
        {canGen && <><button className="btn primary" disabled={!canMake} onClick={() => setDialog({ kind: "protocol" })}
                title={!finished ? "Протокол формируется после завершения встречи" : !canMake ? "Нет ни реплик, ни чата, ни схемы" : "Окно с инструкцией для модели. Материалы: стенограмма, чат и схема с доски"}>Сформировать протокол</button>
        <button className="btn" disabled={!canMake} onClick={() => setDialog({ kind: "summary" })}>Сформировать резюме</button></>}
        {finished && (isAdmin || meeting.can_send_materials) && <button className="btn" onClick={() => setSendOpen(true)} title="Протокол, резюме, стенограмма и карта разговора — выбранным получателям по электронной почте">Отправить материалы</button>}
        {(isAdmin || meeting.can_manage_access) && <button className="btn" onClick={() => setAccessOpen(true)} title="Кому, кроме участников, открыты материалы этой встречи: выдать или отозвать доступ">Управление доступом</button>}
        <Menu label="Ещё" title="Скачать стенограмму, действия администратора">
          <span className="menu-h">Скачать стенограмму</span>
          {FORMATS.map(([f, l]) => <a key={f} href={api.transcriptExportUrl(meetingId, f)} download>{l}</a>)}
          {FORMATS.map(([f, l]) => <a key={`m${f}`} href={api.transcriptExportUrl(meetingId, f, true)} download>{l}, обезличенная</a>)}
          <button onClick={() => downloadText(text, `${fileBase(meeting.room_name, meeting.started_at)}.txt`)} disabled={!segments.length}>Как на этой странице (.txt)</button>
          {isAdmin && <><span className="menu-h">Администратор</span>{adminActs.items}</>}
        </Menu>
        {adminActs.dialogs}
      </div>

      {finished && <RecordingsBlock meetingId={meetingId} />}

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "docs"} className={`tab ${tab === "docs" ? "active" : ""}`} onClick={() => setTab("docs")}>Материалы встречи{protocols.length ? ` (${protocols.length})` : ""}</button>
        <button role="tab" aria-selected={tab === "transcript"} className={`tab ${tab === "transcript" ? "active" : ""}`} onClick={() => setTab("transcript")}>Стенограмма ({segments.length})</button>
        {finished && <button role="tab" aria-selected={tab === "map"} className={`tab ${tab === "map" ? "active" : ""}`} onClick={() => setTab("map")}>Карта разговора</button>}
        {chatCount > 0 && <button role="tab" aria-selected={tab === "chat"} className={`tab ${tab === "chat" ? "active" : ""}`} onClick={() => setTab("chat")}>Чат ({chatCount})</button>}
        {qCount > 0 && <button role="tab" aria-selected={tab === "questions"} className={`tab ${tab === "questions" ? "active" : ""}`} onClick={() => setTab("questions")}>Вопросы зрителей ({qCount})</button>}
        {boardUsed && <button role="tab" aria-selected={tab === "board"} className={`tab ${tab === "board" ? "active" : ""}`} onClick={() => setTab("board")}>Доска</button>}
        {(isAdmin || meeting.can_manage_access) && <button role="tab" aria-selected={tab === "journal"} className={`tab ${tab === "journal" ? "active" : ""}`} onClick={() => setTab("journal")}>История действий</button>}
        {isAdmin && <button role="tab" aria-selected={tab === "audio"} className={`tab ${tab === "audio" ? "active" : ""}`} onClick={() => setTab("audio")}>Файлы участников ({recordings.length})</button>}
      </div>

      {tab === "docs" && (
        <div className="docs-layout">
          <div className="card docs-list">
            {protocols.length === 0 && <p className="muted">Документов пока нет. Нажмите «Сформировать протокол» — перед отправкой вы увидите и сможете изменить инструкцию.</p>}
            {protocols.map((p) => (
              <button key={p.id} className={`doc-item ${openId === p.id ? "active" : ""}`} onClick={() => setOpenId(p.id)}>
                <span><b>{p.title || KIND_TITLE[p.kind] || p.kind}</b> <span className="badge">{KIND_TITLE[p.kind] ?? p.kind}</span></span>
                <span className="muted small">{fmt(p.created_at)} · {docState(p).label}</span>
                {generationLine(p) && <span className="muted small">{generationLine(p)}</span>}
              </button>
            ))}
          </div>
          <div style={{ minWidth: 0 }}>
            {opened ? <ProtocolViewer key={opened.id} meetingId={meetingId} item={opened} isAdmin={isAdmin}
                onChanged={(p) => { setOpened(p); void loadProtocols(); }} onDeleted={afterDelete}
                canGenerate={canGen && opened.kind !== "transcript"} onGoto={gotoSource} onRegenerate={(p) => setDialog({ kind: (p.kind === "summary" ? "summary" : "protocol"), instruction: p.instruction ?? undefined })} />
              : <div className="card muted">Выберите документ слева.</div>}
          </div>
        </div>
      )}

      {tab === "transcript" && (
        <div className="card transcript-full" style={{ maxWidth: 1000 }}>
          <div className="row" style={{ marginBottom: 8 }}>
            <button className="btn mini" disabled={!segments.length} title="Скопировать всю стенограмму обычным текстом: время, имя, реплика"
                    onClick={async () => { if (await copyText(transcriptText(segments))) toast("Стенограмма скопирована"); else toast("Не удалось скопировать — выделите текст вручную", "error"); }}>
              <Icon name="copy" size={14} /> Копировать</button>
            <span className="muted small">{segments.length ? `${segments.length} реплик` : ""}</span>
          </div>
          {segments.length === 0 && <p className="muted">Реплик нет.</p>}
          {segments.map((s) => <p key={s.uid} id={`seg-${s.id}`} className={`utt${focusSeg === s.id ? " focus" : ""}`}><span className="time">{formatTime(s.started_at)}</span><strong>{s.display_name}</strong><span>{s.text}</span></p>)}
        </div>
      )}

      {tab === "journal" && (isAdmin || meeting.can_manage_access) && <RoomJournal roomId={meeting.room_id} meetingId={meetingId} />}

      {tab === "map" && finished && (
        <MapTab meetingId={meetingId} roomName={meeting.room_name} startedAt={meeting.started_at} hasMaterials={segments.length > 0} isAdmin={isAdmin} onGoto={gotoSource} onToast={toast} />
      )}

      {tab === "chat" && (
        <div className="card chat-history" style={{ maxWidth: 1000 }}>
          <div className="row"><a className="btn mini" href={api.chatTextUrl(meetingId)} download>Скачать чат (.txt)</a>
            <span className="muted small">Чат — отдельный источник для протокола: ссылки, адреса, имена серверов и номера задач передаются модели дословно.</span></div>
          <ChatPanel meetingId={meetingId} readOnly visible />
        </div>
      )}

      {tab === "questions" && <div className="card"><LiveQuestionsPanel meetingId={meetingId} /></div>}
      {boardUsed && (tab === "board" || boardWarm) && (
        <div className={tab === "board" ? undefined : "board-warm"} aria-hidden={tab !== "board"}>
          <BoardViewer meetingId={meetingId} fileBase={fileBase(meeting.room_name, meeting.started_at) + "_схема"} warm={tab !== "board"} />
        </div>
      )}

      {tab === "audio" && isAdmin && (
        <div className="card">
          <p className="muted">Аудиозаписи участников. Скачивание доступно только администраторам и записывается в аудит. Статус выгрузки показывает, сохранена ли копия во внешнем хранилище записей.</p>
          <div className="row" style={{ marginBottom: 8 }}>
            <button className="btn mini" onClick={() => void moveRecordings("to_external")} title="Копирование с проверкой контрольной суммы; ссылки и права не меняются">Перенести во внешнее хранилище</button>
            <button className="btn mini" onClick={() => void moveRecordings("to_local")}>Вернуть на локальный диск</button>
            {xfer && <span className="muted small" role="status">{xfer}</span>}
          </div>
          <table className="table"><thead><tr><th>Участник</th><th>Файл</th><th>Длительность</th><th>Размер</th><th>Выгрузка</th><th /></tr></thead><tbody>
            {recordings.length === 0 && <tr><td colSpan={6} className="muted">Записей нет.</td></tr>}
            {recordings.map((r) => (
              <tr key={r.id}><td>{r.identity ?? "Общая запись"}</td><td>{r.name}</td><td>{r.duration_s ? `${Math.floor(r.duration_s / 60)}:${String(r.duration_s % 60).padStart(2, "0")}` : "—"}</td><td>{bytes(r.size_bytes)}</td>
                <td>{r.export_status}{r.export_error && <span className="small" style={{ color: "var(--danger-text)" }}> {r.export_error}</span>}</td>
                <td>{r.file_state === "archived" ? <span className="badge" title="Хранилище с файлом выведено из работы, ссылка отсоединена («После переезда» в сверке хранилищ). Её можно вернуть там же.">в архиве</span> : r.file_state === "missing" ? <span className="badge warn" title="Файл удалён из хранилища (обнаружено при сверке)">файл удалён</span> : <a href={api.recordingUrl(meetingId, r.id)} download>Скачать</a>}</td></tr>))}
          </tbody></table>
        </div>
      )}

      {accessOpen && <AccessDialog meetingId={meetingId} onClose={() => setAccessOpen(false)} />}
      {sendOpen && <SendMaterialsDialog meetingId={meetingId} onClose={() => { setSendOpen(false); setLogKey((k) => k + 1); }} />}
      {finished && (isAdmin || meeting.can_send_materials) && tab === "docs" && <DeliveryLog meetingId={meetingId} refreshKey={logKey} />}
      {dialog && <ProtocolDialog meetingId={meetingId} kind={dialog.kind} isAdmin={isAdmin} initialInstruction={dialog.instruction} onClose={() => setDialog(null)} onStarted={onStarted} />}
      {toastNode}
    </section>
  );
}
