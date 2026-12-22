import { useState } from "react";
import type { AclEntry, ApiError, DirHit } from "../api";

export const entryLabel = (e: AclEntry) => e.display_name || (e.subject_type === "group" ? e.subject_ref.split(",")[0].replace(/^cn=/i, "") : e.subject_ref);

/** Список «групп и людей» с кнопкой удаления у каждого. */
export function Chips({ items, onRemove, empty }: { items: AclEntry[]; onRemove?: (i: number) => void; empty: string }) {
  if (!items.length) return <div className="muted small">{empty}</div>;
  return (
    <ul className="chips-list">
      {items.map((e, i) => (
        <li key={`${e.subject_type}:${e.subject_ref}`} title={e.subject_ref}>
          <span className="chip-kind">{e.subject_type === "group" ? "группа" : "человек"}</span> {entryLabel(e)}
          {onRemove && <button type="button" className="chip-x" onClick={() => onRemove(i)} aria-label={`Убрать ${entryLabel(e)}`}>✕</button>}
        </li>
      ))}
    </ul>
  );
}

const sameEntry = (a: AclEntry, b: AclEntry) => a.subject_type === b.subject_type && a.subject_ref.toLowerCase() === b.subject_ref.toLowerCase();

/** Один список: заголовок, пояснение, текст пустого списка, кнопка добавления; `locked` — только просмотр (например, владельцев группы назначает администратор). */
export type PickList = { key: string; title: string; help: string; empty: string; add: string; items: AclEntry[]; locked?: boolean };

interface Props {
  lists: PickList[];
  onChange: (key: string, items: AclEntry[]) => void;
  /** Поиск в каталоге AD (для администратора, руководителя комнаты и владельца группы разные адреса API). */
  search: (kind: "group" | "user", q: string) => Promise<DirHit[]>;
}

export const DENY_HELP = "Сильнее разрешения: человек из этого списка не войдёт, даже если его группа в доступе. Не действует на администраторов сервера и руководителей. Гостевые ссылки живут по своим правилам.";

/** Доступ к комнате: кто может заходить, кому вход закрыт, руководители. */
export const roomLists = (acl: AclEntry[], deny: AclEntry[], moderators: AclEntry[], leaderEmpty?: string): PickList[] => [
  { key: "acl", title: "Кто может заходить", help: "Группы и люди из каталога. Если список пуст — заходят только администраторы сервера и руководители; у комнаты в группе со своим списком входа — все, кого пускает группа.",
    empty: "Пока никого — вход только у администраторов.", add: "＋ В доступ", items: acl },
  { key: "deny", title: "Кому вход закрыт", help: DENY_HELP, empty: "Никому.", add: "＋ Закрыть вход", items: deny },
  { key: "moderators", title: "Руководители комнаты", help: "Полностью управляют своей комнатой: настройки, доступ, гости, слово, запись и транскрибация, доска. Руководителей может быть несколько; вход в комнату им разрешён всегда. Администраторы сервера — руководители всех комнат автоматически.",
    empty: leaderEmpty ?? "Руководители не назначены — комнатой управляют только администраторы сервера.", add: "＋ Руководителем", items: moderators },
];

/** Несколько списков «группы и люди каталога» и один поиск: у каждой находки — кнопка добавления в каждый список. */
export default function AclPicker({ lists, onChange, search }: Props) {
  const [hits, setHits] = useState<DirHit[]>([]);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<"group" | "user">("group");
  const [msg, setMsg] = useState("");
  const [manual, setManual] = useState("");
  const open = lists.filter((l) => !l.locked);

  const run = async () => {
    setMsg("");
    try { const r = await search(kind, q); setHits(r); if (!r.length) setMsg("Ничего не найдено"); }
    catch (e) { setHits([]); setMsg((e as ApiError).message); }
  };
  const addTo = (l: PickList, entry: AclEntry) => {
    const e = { ...entry, subject_ref: entry.subject_ref.trim() };
    if (!l.items.some((x) => sameEntry(x, e))) onChange(l.key, [...l.items, e]);
  };
  const hitEntry = (h: DirHit): AclEntry => ({ subject_type: h.kind, subject_ref: h.ref, display_name: h.name });
  const addManual = (l: PickList) => {
    const ref = manual.trim();
    if (!ref) return;
    addTo(l, { subject_type: /^cn=/i.test(ref) ? "group" : kind, subject_ref: ref });
    setManual("");
  };

  return (
    <>
      <div className={`cols ${lists.length === 3 ? "three" : "two"}`}>
        {lists.map((l) => (
          <div key={l.key}>
            <h4>{l.title}</h4>
            <p className="help">{l.help}</p>
            <Chips items={l.items} empty={l.empty} onRemove={l.locked ? undefined : (i) => onChange(l.key, l.items.filter((_, k) => k !== i))} />
          </div>))}
      </div>
      <div className="picker">
        <div className="row">
          <select value={kind} onChange={(e) => setKind(e.target.value as "group" | "user")} aria-label="Что искать"><option value="group">Группа AD</option><option value="user">Пользователь AD</option></select>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск в каталоге (от 2 символов), например: Отдел кадров" onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void run(); } }} />
          <button type="button" className="btn" onClick={() => void run()} disabled={q.trim().length < 2}>Найти</button>
        </div>
        {msg && <div className="muted small">{msg}</div>}
        {hits.map((h) => (
          <div key={h.ref} className="hit"><span>{h.name}{h.sam ? ` (${h.sam})` : ""} <span className="muted small">{h.kind === "group" ? h.ref : h.email}</span></span>
            <span className="row tight">{open.map((l, i) => <button key={l.key} type="button" className={`btn mini${i === open.length - 1 ? " primary" : ""}`} onClick={() => addTo(l, hitEntry(h))}>{l.add}</button>)}</span></div>
        ))}
        <div className="row">
          <input value={manual} onChange={(e) => setManual(e.target.value)} placeholder="Или вручную: DN группы (CN=…) либо objectGUID пользователя" aria-label="Добавить вручную" />
          {open.map((l) => <button key={l.key} type="button" className="btn mini" disabled={!manual.trim()} onClick={() => addManual(l)}>{l.add}</button>)}
        </div>
        <span className="example">Пример группы: <code>CN=Отдел кадров,OU=Группы,DC=corp,DC=local</code></span>
      </div>
    </>
  );
}
