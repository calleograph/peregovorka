import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError, type PeerPolicy, type Room, type RoomGroup, type TempRoomPolicy, type UpcomingMeeting } from "../api";
import { useSite } from "../site";
import { Icon } from "../components/Icons";
import { useContextMenu, type MenuItem } from "../components/ContextMenu";
import { useToast } from "../components/Toast";
import { copyText, TEMP_LINK_HINT } from "../util";
import { ConfirmDialog, Modal } from "../components/Dialogs";
import RoomManageDialog from "../components/RoomManageDialog";
import { GroupCard, GroupHeader, GroupRoomDialog, GroupSettingsDialog } from "../components/RoomGroups";
import { PeerCreateDialog, PeerManageDialog } from "../components/PeerRooms";
import { readPins, roomDirectory, type RoomFilter as Filter } from "../roomDirectory";
import RoomIcon from "../components/RoomIcon";
import UpcomingSection from "../components/UpcomingMeetings";
import { useCalendarAvailable } from "../useCalendarAvailable";
import { LinkCopy } from "../components/LinkCopy";
import { isActual, meetingState, tickMs } from "../upcomingStatus";
import "../live.css";

/** «Временная переговорка»: только название; остальное — значения по умолчанию. Создатель становится руководителем. */
function TempRoomDialog({ policy, onClose }: { policy: TempRoomPolicy; onClose: () => void }) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const create = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr("");
    try { const r = await api.createTemporaryRoom(name.trim()); onClose(); navigate(`/rooms/${r.slug}`); }
    catch (x) { setErr((x as ApiError).message); setBusy(false); }
  };
  return (
    <Modal title="Временная переговорка" onClose={onClose}>
      <form className="form" onSubmit={(e) => void create(e)}>
        <label>Название встречи<input autoFocus value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="Например: Разбор инцидента" />
          <span className="help">Комната существует, пока идёт встреча, и закрывается сама через {policy.grace_minutes} мин после выхода всех. Запись, стенограмма, чат и протоколы остаются в «Истории». Вы станете руководителем комнаты и сможете пригласить коллег.</span></label>
        {err && <div className="alert error" role="alert">{err}</div>}
        <div className="row"><button className="btn primary" disabled={busy || !name.trim()}>{busy ? "Создание…" : "Создать"}</button>
          <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Отмена</button></div>
      </form>
    </Modal>
  );
}

const FILTERS: [Filter, string][] = [["all", "Все"], ["upcoming", "Предстоящие"], ["permanent", "Постоянные"], ["live", "Идёт встреча"], ["onair", "В эфире"], ["free", "Свободные"]];
const UPCOMING_POLL_MS = 30_000;        // сверка с сервером; отсчёт между сверками считает браузер

type View = "tiles" | "list";
const VIEW_KEY = "pg:roomsView";
const roomUrl = (r: Room) => r.room_type === "peer" ? `${window.location.origin}/p/${r.slug.replace(/^p-/, "")}` : `${window.location.origin}/rooms/${r.slug}${r.room_type === "broadcast" ? "?as=speaker" : ""}`;          // ссылка трансляционной комнаты для выступающих сразу ведёт ко входу выступающего
const guestUrl = (r: Room) => `${window.location.origin}/guest/${r.guest_token}`;

type Toast = (text: string, tone?: "ok" | "error") => void;

/** Пункты меню правой кнопки у комнаты (все они есть и обычным путём: карточка, кнопки копирования). «Настройки комнаты» — руководителю комнаты, людям её группы и администратору;
 * «Удалить комнату» — только в открытой группе её владельцу и администратору. */
type RoomProps = { r: Room; onCopy: Toast; onManagePeer: (id: string) => void; pinned: boolean; onPin: () => void; onSettings: (id: string) => void; onDelete?: () => void };
function useRoomMenu({ r, onCopy, onManagePeer, pinned, onPin, onSettings, onDelete }: RoomProps) {
  const navigate = useNavigate();
  const { onContextMenu, node, openAt } = useContextMenu();
  const copy = async (url: string, what: string, note = "") => { const ok = await copyText(url); onCopy(ok ? `${what} скопирована.${note}` : "Не удалось скопировать — выделите ссылку вручную", ok ? "ok" : "error"); };
  const items = (): MenuItem[] => [
    { id: "enter", label: "Войти", icon: "arrowR", onSelect: () => navigate(`/rooms/${r.slug}`) },
    { id: "pin", label: pinned ? "Открепить комнату" : "Закрепить в начале списка", icon: pinned ? "unpin" : "pin", onSelect: onPin },
    { id: "link", label: "Скопировать ссылку", icon: "copy", onSelect: () => void copy(roomUrl(r), "Ссылка", r.lifetime === "temporary" ? ` ${TEMP_LINK_HINT}` : "") },
    { id: "guest", label: "Скопировать гостевую ссылку", icon: "copy", hidden: !r.guest_token, onSelect: () => void copy(guestUrl(r), "Гостевая ссылка") },
    { id: "peer", label: "Управление ссылкой…", icon: "gear", hidden: r.room_type !== "peer", onSelect: () => onManagePeer(r.id) },
    { id: "tab", label: "Открыть в новой вкладке", icon: "arrowR", onSelect: () => { window.open(roomUrl(r), "_blank", "noopener"); } },
    { id: "settings", label: "Настройки комнаты", icon: "gear", hidden: !r.can_manage || r.room_type === "peer", onSelect: () => onSettings(r.id) },
    { id: "delete", label: "Удалить комнату…", icon: "trash", hidden: !onDelete, onSelect: () => onDelete?.() },
  ];
  /** Кнопка «⋯»: то же меню, что и по правой кнопке, у самой кнопки (доступно с клавиатуры и на сенсорных экранах). */
  const openFrom = (el: HTMLElement) => { const b = el.getBoundingClientRect(); openAt(Math.round(b.right), Math.round(b.bottom + 4), items()); };
  return { handler: onContextMenu(items), node, openFrom, pinned, onPin };
}

/** Действия карточки: две кнопки быстрого копирования (для сотрудников — всегда, гостевая — только если сервер отдал вам гостевую ссылку) и меню «⋯» с остальным (управление, настройки). */
function RoomActions({ r, onCopy, menu }: { r: Room; onCopy: Toast; menu: ReturnType<typeof useRoomMenu> }) {
  return (
    <span className="rc-actions">
      <button type="button" className="iconbtn room-pin" aria-label={`Закрепить комнату «${r.name}»`} aria-pressed={menu.pinned}
              title={menu.pinned ? "Открепить комнату" : "Закрепить в начале списка"} onClick={menu.onPin}><Icon name="pin" size={17} /></button>
      <LinkCopy name={r.name} staffUrl={roomUrl(r)} guest={r.guest_token ? { url: guestUrl(r) } : null} onCopy={onCopy} />
      <button type="button" className="iconbtn rm-more" aria-label={`Действия: ${r.name}`} title="Другие действия (или правая кнопка мыши)" aria-haspopup="menu" onClick={(e) => menu.openFrom(e.currentTarget)}><Icon name="more" size={16} /></button>
    </span>
  );
}

/** Возможности и особенности комнаты — одним набором для плитки и списка. */
function RoomTags({ r }: { r: Room }) {
  return (
    <>
      {r.lifetime === "temporary" && <span className="tag" title={r.lifecycle === "grace_period" ? "Все вышли: комната закроется, если никто не вернётся" : "Комната на одну встречу"}>{r.lifecycle === "grace_period" ? "Временная · ждёт возврата" : "Временная"}</span>}
      {r.room_type === "peer" && <span className="tag" title="Равноправная комната: ведущего нет, у всех участников равные права">Равноправная</span>}
      {r.room_type === "broadcast" && <span className="tag" title="Выступающие общаются в конференции, зрители смотрят эфир по ссылке"><Icon name="broadcast" size={13} /> Трансляция</span>}
      {r.room_type !== "broadcast" && r.live_enabled && <span className="tag" title="В этой комнате можно вести прямой эфир"><Icon name="broadcast" size={13} /> Эфир возможен</span>}
      {r.room_type === "presentation" && <span className="tag" title="Участники слушают; говорят руководители и те, кому дали слово"><Icon name="screen" size={13} /> Презентация</span>}
      {r.transcription_enabled && <span className="tag" title="Реплики записываются в стенограмму"><Icon name="transcript" size={13} /> Стенограмма</span>}
      {r.auto_record ? <span className="tag warn" title="Запись звука начинается вместе со встречей"><Icon name="record" size={13} /> Запись сразу</span>
        : r.record_audio && <span className="tag warn" title="Руководитель может включить запись звука"><Icon name="record" size={13} /> Запись</span>}
    </>
  );
}

/** Строка списка: те же данные, что в плитке, в одну плотную строку. Вся строка открывает комнату; кнопки справа — отдельно, без перекрытий. */
function RoomMini(props: RoomProps) {
  const { r, onCopy } = props;
  const menu = useRoomMenu(props);
  const live = r.active_meeting;
  const full = !!live && live.participants >= r.max_participants;
  const navigate = useNavigate();
  const open = () => navigate(`/rooms/${r.slug}`);
  return (
    <div className={`rm ${live ? "is-live" : ""}`} role="listitem" onContextMenu={menu.handler} tabIndex={0} onClick={open}
         onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); open(); } }}>
      <RoomIcon name={r.name} icon={r.icon} size={38} className="rm-mark" />
      <div className="rm-main">
        <span className="rm-name" title={r.description ? `${r.name} — ${r.description}` : r.name}>{r.name}{r.has_password && <span role="img" aria-label="Для входа нужен пароль"><Icon name="lock" size={13} /></span>}</span>
        {r.description && <span className="rm-desc">{r.description}</span>}
      </div>
      <div className="rm-tags"><RoomTags r={r} /></div>
      <div className="rm-status">
        {r.live && <span className="pill onair" title={`Идёт прямой эфир${r.live_viewers ? `, зрителей: ${r.live_viewers}` : ""}`}><i className="pulse" aria-hidden />ЭФИР{r.live_viewers ? ` · ${r.live_viewers}` : ""}</span>}
        <span className={`pill ${live ? "live" : "free"}`} title={live ? `Идёт встреча, участников: ${live.participants}` : "Свободна"}><i className="pulse" aria-hidden />{live ? `Идёт встреча · ${live.participants}` : "Свободна"}</span>
      </div>
      <span className="rm-cap" title="Предел участников"><Icon name="users" size={14} /> {full ? "мест нет" : `до ${r.max_participants}`}</span>
      {menu.node}
      <div className="rm-act" onClick={(e) => e.stopPropagation()}>
        <RoomActions r={r} onCopy={onCopy} menu={menu} />
        <Link to={`/rooms/${r.slug}`} className="btn mini go">{full ? "Мест нет" : live ? "Присоединиться" : "Войти"} <Icon name="arrowR" size={14} /></Link>
      </div>
    </div>
  );
}

function RoomCard(props: RoomProps) {
  const { r, onCopy } = props;
  const menu = useRoomMenu(props);
  const live = r.active_meeting;
  const full = live && live.participants >= r.max_participants;
  return (
    <div className={`rc-cell${r.guest_token ? " has-guest" : ""}`} onContextMenu={menu.handler}>
    {menu.node}
    <RoomActions r={r} onCopy={onCopy} menu={menu} />
    <Link to={`/rooms/${r.slug}`} className={`room-card rc ${live ? "is-live" : ""}`}>
      <div className="rc-top">
        <RoomIcon name={r.name} icon={r.icon} size={40} className="rc-mark" />
        <div className="rc-title">
          <h2 title={r.name}>{r.name}</h2>
          <div className="rc-state">
            {r.live && <span className="pill onair" title={`Идёт прямой эфир${r.live_viewers ? `, зрителей: ${r.live_viewers}` : ""}`}><i className="pulse" aria-hidden />ЭФИР{r.live_viewers ? ` · ${r.live_viewers}` : ""}</span>}
            <span className={`pill ${live ? "live" : "free"}`}>
              <i className="pulse" aria-hidden />{live ? `Идёт встреча · ${live.participants} уч.` : "Свободна"}
            </span>
            {r.has_password && <span className="tag" title="Для входа нужен пароль"><Icon name="lock" size={12} /> Пароль</span>}
          </div>
        </div>
      </div>
      {r.description && <p className="rc-desc">{r.description}</p>}
      <div className="rc-tags"><RoomTags r={r} /></div>
      <div className="rc-foot">
        <span className="rc-cap"><Icon name="users" size={14} /> {live ? `${live.participants} из ${r.max_participants}` : `до ${r.max_participants}`}</span>
        <span className="rc-go btn mini go">{full ? "Мест нет" : live ? "Присоединиться" : "Войти"} <Icon name="arrowR" size={15} /></span>
      </div>
    </Link>
    </div>
  );
}

// Пауза между завершением запроса и следующим опросом. Медленные ответы успевают отобразиться.
function useRefresh(load: () => Promise<void>, delay: number) {
  useEffect(() => {
    let timer: number;
    let active = true;
    const poll = async () => {
      await load();
      if (active) timer = window.setTimeout(poll, delay);
    };
    void poll();
    const visible = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", visible);
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [load, delay]);
}

export default function RoomsPage({ isAdmin, userId }: { isAdmin: boolean; userId: string }) {
  const calendarOn = useCalendarAvailable();
  const site = useSite();
  const [rooms, setRooms] = useState<Room[] | null>(null);
  const [error, setError] = useState(false);
  const [agendaError, setAgendaError] = useState(false);
  const pinsKey = `pg:roomPins:${userId}`;
  const [pins, setPins] = useState(() => readPins(pinsKey));
  const [policy, setPolicy] = useState<TempRoomPolicy | null>(null);
  const [tempOpen, setTempOpen] = useState(false);
  const [peerPolicy, setPeerPolicy] = useState<PeerPolicy | null>(null);
  const [peerOpen, setPeerOpen] = useState(false);
  const [peerManage, setPeerManage] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [view, setView] = useState<View>(() => { try { return localStorage.getItem(VIEW_KEY) === "list" ? "list" : "tiles"; } catch { return "tiles"; } });
  const [toast, showToast] = useToast();
  const [received, setUpcoming] = useState<UpcomingMeeting[] | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const skew = useRef(0);                                   // часы сервера минус часы браузера: отсчёт не зависит от неточных часов компьютера
  const [now, setNow] = useState(() => Date.now());
  const [mineOnly, setMineOnly] = useState(true);           // администратор: по умолчанию только свои встречи
  const [groups, setGroups] = useState<RoomGroup[] | null>(null);
  const [params, setParams] = useSearchParams();
  const openId = params.get("g");                            // открытая группа — в адресе: «назад» в браузере возвращает к списку
  const openGroup = (id: string | null) => setParams(id ? { g: id } : {});
  const [groupEdit, setGroupEdit] = useState<string | null | undefined>(undefined);
  const [newRoomIn, setNewRoomIn] = useState<RoomGroup | null>(null);
  const [manageRoom, setManageRoom] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Room | null>(null);
  const pickView = (v: View) => { setView(v); try { localStorage.setItem(VIEW_KEY, v); } catch { /* хранилище недоступно — выбор не запомнится */ } };

  useEffect(() => { void api.temporaryPolicy().then(setPolicy).catch(() => undefined); }, [tempOpen]);
  useEffect(() => { void api.peer.policy().then(setPeerPolicy).catch(() => undefined); }, [peerOpen]);
  // Новый запрос отменяет применение старого ответа, включая ошибку. При временном сбое сохраняем список.
  const roomSeq = useRef(0);
  const agendaSeq = useRef(0);
  const loadRooms = useCallback(async () => {
    const seq = ++roomSeq.current;
    try {
      const result = await api.rooms();
      if (seq !== roomSeq.current) return;
      setRooms(result); setError(false);
    } catch (e) {
      if (seq !== roomSeq.current) return;
      if (e instanceof ApiError && [401, 403].includes(e.status)) setRooms(null);
      setError(true);
    }
  }, []);
  // группы меняются редко: раз в минуту и после своих правок, чтобы не удваивать самый частый запрос главной
  const loadGroups = useCallback(async () => { try { setGroups(await api.groups.list()); } catch { /* сбой групп не прячет комнаты */ } }, []);
  const reload = () => { void loadRooms(); void loadGroups(); };
  const loadAgenda = useCallback(async () => {
    const seq = ++agendaSeq.current;
    try {
      const r = await api.upcoming();
      if (seq !== agendaSeq.current) return;
      skew.current = new Date(r.server_time).getTime() - Date.now();
      setUpcoming(r.items); setNow(Date.now() + skew.current); setAgendaError(false);
    } catch (e) {
      if (seq !== agendaSeq.current) return;
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) setUpcoming([]);
      setAgendaError(!(e instanceof ApiError && e.status === 404));
    }
  }, []);
  useRefresh(loadRooms, 10_000);
  useRefresh(loadGroups, 60_000);
  useRefresh(loadAgenda, UPCOMING_POLL_MS);
  const upcoming = useMemo(() => (received ?? []).filter((m) => isActual(m, now)), [received, now]);       // завершённые и отменённые на главной не показываются: ни карточками, ни в счётчиках и поиске
  useEffect(() => {                                                // отсчёт: раз в секунду у самой границы начала, иначе раз в 15 с
    const t = window.setTimeout(() => setNow(Date.now() + skew.current), tickMs(upcoming, now));
    return () => window.clearTimeout(t);
  }, [upcoming, now]);

  const groupList = useMemo(() => groups ?? [], [groups]);
  const current = openId ? groupList.find((g) => g.id === openId) ?? null : null;
  useEffect(() => {                         // ссылка на группу, которой нет в вашем списке: закрытая для вас или удалённая — спокойно, без причины
    if (openId && groups && !current) { openGroup(null); showToast("Группа комнат недоступна или удалена."); }
  }, [openId, groups, current]);  // eslint-disable-line react-hooks/exhaustive-deps
  const adminView = isAdmin && upcoming.some(m => !m.mine) && !current;
  const { shown: found, meetings, counts, withAgenda } = useMemo(
    () => roomDirectory(current ? (rooms ?? []).filter((r) => r.group_id === current.id) : rooms ?? [], current ? [] : upcoming, adminView && mineOnly, q, filter, pins),
    [rooms, upcoming, adminView, mineOnly, q, filter, pins, current],
  );
  // Главная без поиска: комнаты групп собраны в плитки групп (закреплённые остаются и снаружи). С поиском или фильтром — все подходящие комнаты сразу.
  const browsing = !current && !q.trim() && (filter === "all" || filter === "permanent");
  const known = useMemo(() => new Set(groupList.map((g) => g.id)), [groupList]);
  const shown = browsing ? found.filter((r) => !r.group_id || !known.has(r.group_id) || pins.has(r.id)) : found;
  const words = q.toLowerCase().replace(/ё/g, "е").split(/\s+/).filter(Boolean);
  const groupsShown = current || !(filter === "all" || filter === "permanent") ? [] : groupList.filter((g) => words.every((w) => `${g.name} ${g.description ?? ""}`.toLowerCase().replace(/ё/g, "е").includes(w)));
  const roomsOf = (g: RoomGroup) => (rooms ?? []).filter((r) => r.group_id === g.id);
  const togglePin = (id: string) => {
    const updated = new Set(pins);
    if (updated.has(id)) updated.delete(id); else updated.add(id);
    setPins(updated);
    try { localStorage.setItem(pinsKey, JSON.stringify([...updated])); }
    catch { showToast("Не удалось сохранить порядок комнат в этом браузере.", "error"); return; }
    showToast(updated.has(id) ? "Комната закреплена в начале списка." : "Комната откреплена.");
  };
  useEffect(() => {                                                // Ctrl+K (⌘K) — в строку поиска
    const k = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && (e.code === "KeyK" || e.key.toLowerCase() === "k") && !document.querySelector('[role="dialog"]')) { e.preventDefault(); searchRef.current?.focus(); searchRef.current?.select(); } };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  const next = upcoming.find(m => m.mine && !m.live && m.kind === "scheduled" && m.end && Date.parse(m.start) > now);
  const canTemp = !!policy?.enabled;
  const anything = !!rooms?.length || upcoming.length > 0 || groupList.length > 0;
  const showUpcoming = meetings.length > 0 || (adminView && withAgenda);
  const RoomItem = view === "tiles" ? RoomCard : RoomMini;
  const clearSearch = () => { setQ(""); searchRef.current?.focus(); };
  return (
    <section className="rooms-page">
      <header className="rooms-hero">
        <div className="directory-heading">
          <div className="directory-title">
            {(site.org.short || site.customized) && <p className="eyebrow">{site.org.short || site.name}</p>}
            <h1>Переговорки</h1>
          </div>
          {next && <Link className="next-meeting" to={next.url} title={next.name}>
            <Icon name="clock" size={15} /> <span>{meetingState(next, now).text} · {next.name}</span>
          </Link>}
        </div>
        <div className="hero-actions">
          {calendarOn && (   /* выключенный календарь на главной не показываем: включают его в администрировании */
            <Link className="btn cta hero-calendar" to="/calendar" title="Ваш календарь Outlook: неделя, месяц, список; создание встреч с конференцией">
              <Icon name="calendar" size={17} /> Календарь
            </Link>
          )}
          {peerPolicy?.enabled && (
            <button className="btn cta" onClick={() => setPeerOpen(true)} disabled={!peerPolicy.can_create}
                    title={peerPolicy.can_create ? "Комната без ведущего: у всех участников равные права; открывается по ссылке" : `Уже ${peerPolicy.active_mine} активных равноправных комнат — закройте одну из них`}>
              <Icon name="users" size={17} /> <span>Равноправная комната</span>
            </button>
          )}
          {canTemp && (
            <button className="btn primary cta" onClick={() => setTempOpen(true)} disabled={!policy?.can_create}
                    title={policy?.can_create ? "Комната на одну встречу: закрывается сама, материалы остаются в «Истории»" : `Уже ${policy?.active_mine} активных временных переговорок (предел ${policy?.max_per_user})`}>
              <Icon name="plus" size={18} /> <span>Временная переговорка</span>
            </button>
          )}
        </div>
      </header>

      {(error || agendaError) && (
        <div className="alert warn directory-error" role="status">
          <span>Не удалось обновить {error && agendaError ? "встречи и комнаты" : error ? "список комнат" : "список встреч"}.{((error && rooms?.length) || (agendaError && received?.length)) ? " Показаны последние доступные данные." : ""}</span>
          <button type="button" className="btn sm" onClick={() => { if (error) void loadRooms(); if (agendaError) void loadAgenda(); }}>
            <Icon name="retry" size={16} /> Повторить
          </button>
        </div>
      )}
      {(anything || q || filter !== "all") && (
        <div className="rooms-toolbar">
          <div className="search"><Icon name="search" size={18} />
            <input ref={searchRef} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape" && q) clearSearch(); }}
                   placeholder="Поиск встреч и комнат" aria-label="Найти встречу или комнату" aria-keyshortcuts="Control+k Meta+k" />
            {q ? <button className="search-clear" type="button" aria-label="Очистить поиск" onClick={clearSearch}><Icon name="close" size={18} /></button>
               : <kbd aria-hidden>{/Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K"}</kbd>}
          </div>
          <div className="seg viewseg" role="group" aria-label="Вид списка">
            <button type="button" aria-pressed={view === "tiles"} onClick={() => pickView("tiles")} aria-label="Плитка" title="Плитки"><Icon name="grid" size={17} /> <span>Плитка</span></button>
            <button type="button" aria-pressed={view === "list"} onClick={() => pickView("list")} aria-label="Список" title="Список: те же данные в одну строку"><Icon name="list" size={17} /> <span>Список</span></button>
          </div>
          <div className="chips" role="group" aria-label="Фильтр встреч и комнат">
            {FILTERS.map(([id, label]) => <button key={id} type="button" className={`chip ${filter === id ? "on" : ""}`} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}<span className="n">{counts[id]}</span></button>)}
          </div>
        </div>
      )}

      {current && <GroupHeader g={current} rooms={roomsOf(current)} onBack={() => openGroup(null)} onSettings={() => setGroupEdit(current.id)} onNewRoom={() => setNewRoomIn(current)} />}
      {!current && showUpcoming && <UpcomingSection items={meetings} now={now} view={view} mineOnly={adminView ? mineOnly : null} onMineOnly={setMineOnly}
                                         othersCount={adminView ? upcoming.filter((m) => !m.mine).length : 0} actions={{ onCopy: showToast, onManagePeer: setPeerManage, onIssued: loadAgenda }} />}
      {!current && showUpcoming && shown.length + groupsShown.length > 0 && <div className="rooms-section-h"><h2>Постоянные переговорки <span className="muted">{shown.length + groupsShown.length}</span></h2></div>}
      {!rooms && !error && <div className="grid rooms-grid" aria-busy="true" aria-label="Загрузка комнат">{[0, 1, 2].map(i => <div key={i} className="room-card rc skeleton" />)}</div>}
      {rooms && received && !error && !agendaError && !anything && (
        <div className="empty">
          <div className="empty-art" aria-hidden><Icon name="users" size={34} /></div>
          <h2>Доступных комнат нет</h2>
          <p className="muted">Обратитесь к администратору, чтобы вам открыли доступ{canTemp ? ", либо создайте временную переговорку для быстрой встречи" : ""}.</p>
        </div>
      )}
      {current && !roomsOf(current).length && rooms && <div className="directory-empty" role="status">
        <span>В группе пока нет комнат{current.can_create ? "." : ", доступных вам."}</span>
        {current.can_create && <button className="btn sm primary" type="button" onClick={() => setNewRoomIn(current)}><Icon name="plus" size={16} /> Новая комната</button>}
      </div>}
      {anything && !counts[filter] && !groupsShown.length && !(current && !roomsOf(current).length) && !error && !agendaError && rooms && received && <div className="directory-empty" role="status">
        <span>{q.trim() ? "По вашему запросу ничего не найдено." : "В этой группе пока ничего нет."}</span>
        <button className="btn sm" type="button" onClick={() => { setFilter("all"); clearSearch(); }}>Сбросить поиск и фильтр</button>
      </div>}
      {shown.length + groupsShown.length > 0 && <div className={view === "tiles" ? "grid rooms-grid" : "rooms-rows"} role={view === "list" ? "list" : undefined}>
        {groupsShown.map((g) => <GroupCard key={g.id} g={g} rooms={roomsOf(g)} list={view === "list"} onOpen={() => setQ("")} />)}
        {shown.map(r => <RoomItem key={r.id} r={r} onCopy={showToast} onManagePeer={setPeerManage} onSettings={setManageRoom}
                                 onDelete={current?.can_edit && r.group_id === current.id ? () => setDeleting(r) : undefined}
                                 pinned={pins.has(r.id)} onPin={() => togglePin(r.id)} />)}
      </div>}
      {toast}
      {tempOpen && policy && <TempRoomDialog policy={policy} onClose={() => setTempOpen(false)} />}
      {peerOpen && peerPolicy && <PeerCreateDialog policy={peerPolicy} onClose={() => setPeerOpen(false)} />}
      {groupEdit !== undefined && <GroupSettingsDialog id={groupEdit} onClose={() => setGroupEdit(undefined)} onChanged={reload} />}
      {newRoomIn && <GroupRoomDialog g={newRoomIn} onClose={() => setNewRoomIn(null)}
                                     onCreated={(r) => { setNewRoomIn(null); setManageRoom(r.id); reload(); showToast(`Комната «${r.name}» создана. Укажите, кто может заходить.`); }} />}
      {manageRoom && <RoomManageDialog roomId={manageRoom} onClose={() => { setManageRoom(null); reload(); }} />}
      {deleting && current && <ConfirmDialog title="Удалить комнату?" confirmLabel="Удалить комнату" typed={deleting.name} onClose={() => setDeleting(null)}
                                             body={<p>Комната «{deleting.name}» будет удалена вместе со всеми встречами, записями, стенограммами и чатами. Это действие нельзя отменить.</p>}
                                             onConfirm={async () => { await api.groups.deleteRoom(current.id, deleting.id); showToast(`Комната «${deleting.name}» удалена.`); reload(); }} />}
      {peerManage && <PeerManageDialog roomId={peerManage} onClose={() => setPeerManage(null)} onChanged={loadAgenda} />}
    </section>
  );
}
