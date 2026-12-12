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
import "./historyPage.css";

export { fmt } from "../util";
const FORMATS: [ExportFormat, string][] = [["docx", "Word (.docx)"], ["pdf", "PDF (.pdf)"], ["md", "Markdown (.md)"], ["txt", "Обычный текст (.txt)"]];

/** Участники встречи в таблице: только ФИО, по одному в строке, первые несколько; остальные — «+ N». Должность и подразделение — в карточке участника (не здесь). */
function People({ m }: { m: Meeting }) {
  const [expanded, setExpanded] = useState(false);
  const s = summarizeParticipants(m.participants, expanded ? m.participants.length : undefined);
  if (!s.total) return <span className="muted">—</span>;
  return (
    <div className="people" title={s.more ? m.participants.map((p) => p.display_name).join(", ") : undefined}>
      {s.shown.map((p) => (
        <div key={p.user_id ?? p.guest_id ?? p.display_name} className={`pn${p.role ? ` ${p.role}` : ""}`} title={p.role === "organizer" ? `${p.display_name} — организатор` : p.role === "leader" ? `${p.display_name} — руководитель` : p.display_name}>{p.display_name}</div>
      ))}
      {(s.more > 0 || expanded) && <button type="button" className="h-expand" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? "Свернуть список" : moreLabel(s.more)}
      </button>}
    </div>
  );
}

/** Материалы встречи: значки со счётчиками вместо длинной строки; полное название — в подсказке. */
function Materials({ m, isAdmin }: { m: Meeting; isAdmin: boolean }) {
  const items: [Parameters<typeof Icon>[0]["name"], number, string][] = [
    ["transcript", m.segments, "Реплики стенограммы"], ["file", m.protocols, "Протоколы и резюме"],
    ...(isAdmin ? [["record", m.recordings, "Аудиозаписи"] as [Parameters<typeof Icon>[0]["name"], number, string]] : []),
    ["chat", m.chat_messages ?? 0, "Сообщения чата"],
  ];
  const shown = items.filter(([, n]) => n > 0);
  if (!shown.length && !m.whiteboard_shapes) return <span className="muted small">—</span>;
  return (
    <span className="mat" role="img" aria-label={[...shown.map(([, n, t]) => `${t} — ${n}`), m.whiteboard_shapes && "есть схема на доске"].filter(Boolean).join(", ")}>
      {shown.map(([icon, n, t]) => <span key={t} className="mat-i" title={`${t} — ${n}`}><Icon name={icon} size={14} />{n}</span>)}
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
    <section className="history-page">
      <div className="h-tools">
        <h1>История встреч</h1>
        <label className="search">
          <Icon name="search" size={18} />
          <input type="search" maxLength={256} value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Комната или участник" aria-label="Поиск по истории" />
        </label>
        <select disabled={!rooms.length} value="" onChange={(e) => e.target.value && navigate(`/history/rooms/${e.target.value}`)}
                aria-label="Эволюция обсуждений комнаты" title="Как темы комнаты развивались от встречи к встрече">
          <option value="">Эволюция обсуждений…</option>
          {rooms.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </div>
      <p className="h-access muted">{isAdmin
        ? "Вам доступны все встречи организации."
        : "Организаторы и руководители комнаты сохраняют доступ к материалам после закрытия страницы. Для остальных участников срок доступа зависит от настроек комнаты и выданных разрешений."}</p>
      {query && legacy && <p className="h-access muted">На этой версии сервера поиск идёт по мере загрузки встреч.</p>}
      {shown.length > 0 && <div className="table-scroll"><table className="table hist-table" aria-label="История встреч">
        <thead><tr><th>Комната</th><th>Начало и длительность</th><th>Участники</th><th className="num">Кол-во</th><th>Материалы</th><th scope="col"><span className="sr-only">Действия со встречей</span></th></tr></thead>
        <tbody>
          {shown.map((m) => (
            <tr key={m.id}>
              <td className="h-room"><Link to={`/history/${m.id}`} className="h-room-link"><RoomIcon name={m.room_name} icon={m.room_icon} size={32} /><span>{m.room_name}</span></Link></td>
              <td className="h-time">
                <time dateTime={m.started_at}>{fmt(m.started_at)}</time>
                {m.ended_at ? <span className="muted">{duration(m.started_at, m.ended_at)}</span> : <span className="badge rec">идёт</span>}
              </td>
              <td data-label={`Участники · ${m.participants.length}`} className="h-people"><People m={m} /></td>
              <td className="num h-count">{m.participants.length}</td>
              <td data-label="Материалы" className="h-materials"><Materials m={m} isAdmin={isAdmin} /></td>
              <td className="actions">
                <Link className="btn mini" aria-label={`Открыть встречу «${m.room_name}»`} to={`/history/${m.id}`}>Открыть</Link>{" "}
                <Menu label="Скачать" className="btn mini" title="Скачать стенограмму">
                  {FORMATS.map(([f, l]) => <a key={f} href={api.transcriptExportUrl(m.id, f)} download>Стенограмма: {l}</a>)}
                </Menu>{" "}
                {isAdmin && <MeetingAdminActions meeting={m} onChanged={list.reload} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>}
      <ListFooter list={list} count={shown.length} empty={query ? "Ничего не найдено. Проверьте название комнаты или имя участника." : "Пока нет доступных встреч."} />
      {query && list.done && !shown.length && <button className="btn h-reset" type="button" onClick={() => setQ("")}>Показать все встречи</button>}
    </section>
  );
}
