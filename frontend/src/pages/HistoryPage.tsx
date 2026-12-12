import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Icon } from "../components/Icons";
import { api, ApiError, type ExportFormat, type Meeting } from "../api";
import Menu from "../components/Menu";
import MeetingAdminActions from "../components/MeetingAdminActions";
import { ListFooter, useInfinite } from "../useInfinite";
import { moreLabel, summarizeParticipants } from "../meetingPeople";
import { duration, fmt } from "../util";
import RoomIcon from "../components/RoomIcon";

export { fmt } from "../util";
const FORMATS: [ExportFormat, string][] = [["docx", "Word (.docx)"], ["pdf", "PDF (.pdf)"], ["md", "Markdown (.md)"], ["txt", "Обычный текст (.txt)"]];

/** Участники встречи в таблице: только ФИО, по одному в строке, первые несколько; остальные — «+ N». Должность и подразделение — в карточке участника (не здесь). */
function People({ m }: { m: Meeting }) {
  const s = summarizeParticipants(m.participants);
  if (!s.total) return <span className="muted">—</span>;
  const all = m.participants.map((p) => p.display_name).join(", ");
  return (
    <div className="people" title={s.more ? all : undefined}>
      {s.shown.map((p) => (
        <div key={p.user_id ?? p.guest_id ?? p.display_name} className={`pn${p.role ? ` ${p.role}` : ""}`} title={p.role === "organizer" ? `${p.display_name} — организатор` : p.role === "leader" ? `${p.display_name} — руководитель` : p.display_name}>{p.display_name}</div>
      ))}
      {s.more > 0 && <div className="pn more">{moreLabel(s.more)}</div>}
    </div>
  );
}

/** Материалы встречи: значки со счётчиками вместо длинной строки; полное название — в подсказке. */
function Materials({ m, isAdmin }: { m: Meeting; isAdmin: boolean }) {
  const items: [Parameters<typeof Icon>[0]["name"], number, string][] = [
    ["transcript", m.segments, "реплик стенограммы"], ["file", m.protocols, "документов (протоколов и резюме)"],
    ...(isAdmin ? [["record", m.recordings, "записей аудио"] as [Parameters<typeof Icon>[0]["name"], number, string]] : []),
    ["chat", m.chat_messages ?? 0, "сообщений чата"],
  ];
  const shown = items.filter(([, n]) => n > 0);
  if (!shown.length && !m.whiteboard_shapes) return <span className="muted small">—</span>;
  return (
    <span className="mat" role="img" aria-label={[...shown.map(([, n, t]) => `${n} ${t}`), m.whiteboard_shapes && "есть схема на доске"].filter(Boolean).join(", ")}>
      {shown.map(([icon, n, t]) => <span key={t} className="mat-i" title={`${n} ${t}`}><Icon name={icon} size={14} />{n}</span>)}
      {m.whiteboard_shapes ? <span className="mat-i" title="есть схема на доске"><Icon name="board" size={14} /></span> : null}
    </span>
  );
}

export default function HistoryPage({ isAdmin = false }: { isAdmin?: boolean }) {
  const [q, setQ] = useState("");
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [legacy, setLegacy] = useState(false);
  useEffect(() => {
    const t = window.setTimeout(() => setQuery(q.trim()), 250);
    return () => window.clearTimeout(t);
  }, [q]);
  const list = useInfinite<Meeting>(async (offset) => {
    if (query && !legacy) {
      try {
        const rows = await api.searchMeetings(query, offset);
        return { rows, more: rows.length >= 30 };
      } catch (e) {
        // При поэтапном обновлении старый сервер ещё не знает /meetings/search.
        if (offset !== 0 || !(e instanceof ApiError) || ![404, 405, 422].includes(e.status)) throw e;
        setLegacy(true);
      }
    }
    const rows = await api.meetings(undefined, offset);
    return { rows, more: rows.length >= 30 };
  }, [query]);
  // При новой встрече между запросами граница страницы сдвигается. Смещение считаем по ответам сервера.
  const items = useMemo(() => Array.from(new Map(list.items.map((m) => [m.id, m])).values()), [list.items]);

  const shown = useMemo(() => {
    if (!query || !legacy) return items;
    const s = query.toLowerCase();
    return items.filter((m) => m.room_name.toLowerCase().includes(s) || m.participants.some((p) => p.display_name.toLowerCase().includes(s)));
  }, [items, query, legacy]);

  const rooms = useMemo(() => [...new Map(items.map((m) => [m.room_id, m.room_name])).entries()].sort((a, b) => a[1].localeCompare(b[1], "ru")), [items]);

  return (
    <section>
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}><h1 style={{ margin: 0 }}>История встреч</h1><div className="spacer" />
        <select disabled={!rooms.length} value="" onChange={(e) => e.target.value && navigate(`/history/rooms/${e.target.value}`)} style={{ maxWidth: 260 }}
                aria-label="Эволюция обсуждений комнаты" title="Как темы комнаты развивались от встречи к встрече">
          <option value="">Эволюция обсуждений…</option>
          {rooms.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
        <input type="search" maxLength={256} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск по комнате или участнику" style={{ maxWidth: 320 }} aria-label="Поиск по истории" /></div>
      {isAdmin
        ? <p className="muted">Как администратор вы видите все встречи.</p>
        : <p className="muted">Организаторы и руководители комнаты могут вернуться к материалам и после закрытия страницы. Для остальных участников срок доступа зависит от настроек комнаты и выданных разрешений.</p>}
      <div className="table-scroll"><table className="table hist-table">
        <thead><tr><th>Комната</th><th>Начало</th><th>Длительность</th><th>Участники</th><th className="num">Кол-во</th><th>Материалы</th><th scope="col"><span className="sr-only">Действия со встречей</span></th></tr></thead>
        <tbody>
          {shown.map((m) => (
            <tr key={m.id}>
              <td className="h-room"><Link to={`/history/${m.id}`} className="h-room-link"><RoomIcon name={m.room_name} icon={m.room_icon} size={26} />{m.room_name}</Link></td>
              <td data-label="Начало">{fmt(m.started_at)}</td>
              <td data-label="Длительность">{m.ended_at ? duration(m.started_at, m.ended_at) : <span className="badge rec">идёт</span>}</td>
              <td data-label="Участники" className="h-people"><People m={m} /></td>
              <td data-label="Участников" className="num h-count">{m.participants.length}</td>
              <td data-label="Материалы"><Materials m={m} isAdmin={isAdmin} /></td>
              <td className="actions">
                <Link className="btn mini primary" to={`/history/${m.id}`}>Открыть</Link>{" "}
                <Menu label="Ещё" className="btn mini" title="Скачать стенограмму">
                  {FORMATS.map(([f, l]) => <a key={f} href={api.transcriptExportUrl(m.id, f)} download>Стенограмма: {l}</a>)}
                </Menu>{" "}
                {isAdmin && <MeetingAdminActions meeting={m} onChanged={list.reload} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>
      <ListFooter list={list} count={shown.length} empty={query ? "Ничего не найдено." : "Пока нет доступных встреч."} />
    </section>
  );
}
