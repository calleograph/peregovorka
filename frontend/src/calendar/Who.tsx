import { useId, useRef, useState, type KeyboardEvent } from "react";
import { calendarApi } from "../calendarApi";
import { usePeopleSearch } from "../chat/usePeopleSearch";
import { isEmail } from "../emails";
import { includeTypedEmail, personKey, type AttendeeRow } from "../calendarView";
import { Icon } from "../components/Icons";

const termWithinLimit = (s: string) => s.trim().length <= 100;  // предел запроса каталога; внешняя почта может быть длиннее
export const unfinishedAttendee = "Выберите сотрудника из списка или укажите полный адрес почты участника.";

type Option = { key: string; name: string; hint?: string; person?: AttendeeRow; group?: string; email?: string };

export function Who({ list, onChange, query, onQuery, onError }: {
  list: AttendeeRow[]; onChange: (l: AttendeeRow[]) => void; query: string; onQuery: (q: string) => void; onError: (m: string) => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const [active, setActive] = useState(-1);
  const [adding, setAdding] = useState(false);
  const { res, busy, error } = usePeopleSearch(focused && termWithinLimit(query) ? query : "", calendarApi.people);
  const term = query.trim();
  const open = focused && term.length >= 2 && !adding;
  const chosen = new Set(list.map(personKey));
  const options: Option[] = [];
  for (const p of res?.users ?? []) {
    if (!chosen.has(personKey(p))) options.push({ key: personKey(p), name: p.name, hint: [p.title, p.department, p.login].filter(Boolean).join(" · "), person: p });
  }
  for (const g of res?.groups ?? []) options.push({ key: `group:${g.ref}`, name: g.name, hint: g.description || "Группа каталога", group: g.ref });
  if (isEmail(term)) options.push({ key: "email", name: term, hint: "Добавить по адресу почты", email: term });

  const reset = () => { onQuery(""); setActive(-1); onError(""); input.current?.focus(); };
  const pick = async (option: Option) => {
    if (option.group) {
      setAdding(true);
      try {
        const { users } = await calendarApi.groupMembers(option.group);
        const next = new Map(list.map((a) => [personKey(a), a]));
        for (const p of users) if (!next.has(personKey(p))) next.set(personKey(p), p);
        onChange([...next.values()]); reset();
      } catch (e) { onError((e as Error).message); }
      finally { setAdding(false); }
    } else {
      if (option.person) onChange([...list, option.person]);
      if (option.email) onChange(includeTypedEmail(list, option.email) ?? list);
      reset();
    }
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape" && open) {
      e.preventDefault(); e.stopPropagation(); setFocused(false); return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); setFocused(true);
      const i = e.key === "ArrowDown" ? Math.min(options.length - 1, active + 1) : Math.max(0, active - 1);
      setActive(i); document.getElementById(id + "-" + i)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const opt = (open && options[active]) || options.find((o) => o.email) || options[0];
      if (opt) void pick(opt); else if (term) onError(unfinishedAttendee);
    }
  };
  return <fieldset className="cal-who">
    <legend>Участники</legend>
    <div className="cal-lookup">
      <Icon name="search" size={16} />
      <input ref={input} role="combobox" aria-label="Участники" aria-expanded={open} aria-controls={open ? id : undefined} aria-autocomplete="list"
        aria-activedescendant={open && options[active] ? id + "-" + active : undefined} autoComplete="off" placeholder="Имя, логин или электронная почта"
        value={query} readOnly={adding} onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
        onChange={(e) => { onQuery(e.target.value); setActive(-1); setFocused(true); onError(""); }} onKeyDown={onKey} />
      {open && <div className="cal-suggestions">
        <ul id={id} role="listbox" aria-label="Подходящие участники">
          {options.map((o, i) => <li key={o.key} id={id + "-" + i} role="option" aria-selected={i === active}
            onMouseDown={(e) => e.preventDefault()} onClick={() => void pick(o)}>
            <b>{o.name}</b>{o.hint && <small>{o.hint}</small>}
          </li>)}
        </ul>
        {busy && <p role="status">Поиск сотрудников…</p>}
        {!busy && !options.length && !error && <p role="status">Совпадений нет. Можно ввести адрес почты.</p>}
        {error && <p role="status">{error}</p>}
        {res?.directory === "unavailable" && <p role="status">Каталог недоступен. В списке только сотрудники, которые уже входили.</p>}
        {res?.directory === "not_configured" && <p>Поиск среди сотрудников, которые уже входили в Peregovorka.</p>}
      </div>}
    </div>
    {adding && <span className="muted small" role="status">Добавляем участников группы…</span>}
    {list.length > 0 && <ul className="cal-people" aria-label="Выбранные участники">{list.map((a) =>
      <li key={personKey(a)} title={a.email || a.name}><span>{a.name}</span><button type="button" disabled={adding} aria-label={`Убрать: ${a.name}`}
        onClick={() => onChange(list.filter((y) => personKey(y) !== personKey(a)))}><Icon name="close" size={12} /></button></li>)}</ul>}
  </fieldset>;
}
