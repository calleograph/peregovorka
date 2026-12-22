import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type AclEntry, type ApiError, type Room, type RoomGroup } from "../api";
import AclPicker, { DENY_HELP, type PickList } from "./AclPicker";
import { ConfirmDialog, Modal } from "./Dialogs";
import { Icon } from "./Icons";
import RoomIcon from "./RoomIcon";
import RoomIconPicker from "./RoomIconPicker";

/** Группы комнат на главной: плитка группы, шапка открытой группы, окна «Настройки группы» и «Новая комната в группе». Права проверяет сервер (api/room_groups.py). */

const ROLE_LABEL = { owner: "Вы владелец", operator: "Вы оператор" } as const;
const roomsWord = (n: number) => (n % 10 === 1 && n % 100 !== 11 ? "комната" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "комнаты" : "комнат");

/** Сводка группы по видимым вам комнатам: сколько всего, где идёт встреча, где эфир. */
function groupStats(rooms: Room[]) {
  return { total: rooms.length, busy: rooms.filter((r) => r.active_meeting).length, onair: rooms.filter((r) => r.live).length };
}

/** Значки первых комнат группы «стопкой»: сразу видно, что внутри не одна комната. */
function GroupFaces({ rooms, size }: { rooms: Room[]; size: number }) {
  const shown = rooms.slice(0, 4);
  return (
    <span className="rg-faces" aria-hidden>
      {shown.map((r) => <RoomIcon key={r.id} name={r.name} icon={r.icon} size={size} />)}
      {rooms.length > shown.length && <span className="rg-more">+{rooms.length - shown.length}</span>}
    </span>
  );
}

/** Плитка группы (вид «Плитка») или строка (вид «Список»): та же разметка, что у комнаты; ссылка `?g=` открывает группу. */
export function GroupCard({ g, rooms, list, onOpen }: { g: RoomGroup; rooms: Room[]; list: boolean; onOpen: () => void }) {
  const s = groupStats(rooms);
  const to = `?g=${g.id}`;
  // «Встреч нет» не показываем: состояние группы интересно, только когда в ней что-то идёт
  const state = (s.onair > 0 || s.busy > 0) && (
    <>
      {s.onair > 0 && <span className="pill onair" title="Идёт прямой эфир"><i className="pulse" aria-hidden />ЭФИР{s.onair > 1 ? ` · ${s.onair}` : ""}</span>}
      {s.busy > 0 && <span className="pill live" title="Комнат, где сейчас идёт встреча"><i className="pulse" aria-hidden />Идёт встреча{s.busy > 1 ? ` · ${s.busy}` : ""}</span>}
    </>
  );
  const count = `${s.total} ${roomsWord(s.total)}`;
  const label = `Группа «${g.name}»: ${count}${s.busy ? `, идёт встреча в ${s.busy}` : ""}`;
  if (list) {
    return (
      <Link to={to} onClick={onOpen} className={`rm rg-row ${s.busy ? "is-live" : ""}`} role="listitem" aria-label={label}>
        <RoomIcon name={g.name} icon={g.icon} size={38} className="rm-mark" />
        <div className="rm-main">
          <span className="rm-name" title={g.name}>{g.name}</span>
          {g.description && <span className="rm-desc">{g.description}</span>}
        </div>
        <div className="rm-tags"><GroupFaces rooms={rooms} size={22} />{g.role && <span className="tag">{ROLE_LABEL[g.role]}</span>}</div>
        <div className="rm-status">{state}</div>
        <span className="rm-cap"><Icon name="grid" size={14} /> {count}</span>
        <div className="rm-act"><span className="btn mini go">Открыть <Icon name="arrowR" size={14} /></span></div>
      </Link>
    );
  }
  return (
    <div className="rc-cell rg-cell">
      <Link to={to} onClick={onOpen} className={`room-card rc rg ${s.busy ? "is-live" : ""}`} aria-label={label}>
        <div className="rc-top">
          <RoomIcon name={g.name} icon={g.icon} size={40} className="rc-mark" />
          <div className="rc-title">
            <h2 title={g.name}>{g.name}</h2>
            {state && <div className="rc-state">{state}</div>}
          </div>
        </div>
        {g.description && <p className="rc-desc">{g.description}</p>}
        <div className="rc-tags"><GroupFaces rooms={rooms} size={24} />{g.role && <span className="tag">{ROLE_LABEL[g.role]}</span>}</div>
        <div className="rc-foot">
          <span className="rc-cap"><Icon name="grid" size={14} /> {count}</span>
          <span className="rc-go btn mini go">Открыть <Icon name="arrowR" size={15} /></span>
        </div>
      </Link>
    </div>
  );
}

/** Шапка открытой группы: назад к списку, значок и название, действия владельца и оператора. */
export function GroupHeader({ g, rooms, onBack, onSettings, onNewRoom }: { g: RoomGroup; rooms: Room[]; onBack: () => void; onSettings: () => void; onNewRoom: () => void }) {
  const s = groupStats(rooms);
  return (
    <div className="rg-head">
      <button type="button" className="btn ghost sm rg-back" onClick={onBack}><Icon name="chevronL" size={16} /> Все переговорки</button>
      <div className="rg-title">
        <RoomIcon name={g.name} icon={g.icon} size={56} />
        <div>
          <h2>{g.name}</h2>
          <p className="muted">{g.description ? `${g.description} · ` : ""}{s.total} {roomsWord(s.total)}{s.busy ? ` · идёт встреча в ${s.busy}` : ""}{g.role ? ` · ${ROLE_LABEL[g.role].toLowerCase()}` : ""}</p>
        </div>
        <div className="rg-actions">
          {g.can_create && <button type="button" className="btn primary" onClick={onNewRoom}><Icon name="plus" size={17} /> Новая комната</button>}
          {g.can_edit && <button type="button" className="btn" onClick={onSettings}><Icon name="gear" size={17} /> Настройки группы</button>}
        </div>
      </div>
    </div>
  );
}

const TYPES: [string, string][] = [["regular", "Обычная — все говорят и показывают"], ["presentation", "Презентация — говорят руководители и те, кому дали слово"], ["broadcast", "Трансляция — выступающие в комнате, зрители смотрят эфир по ссылке"]];

/** «Новая комната» в группе: название, описание, тип. Остальное — значения по умолчанию; после создания открываются настройки комнаты (доступ, руководители). */
export function GroupRoomDialog({ g, onClose, onCreated }: { g: RoomGroup; onClose: () => void; onCreated: (r: { id: string; slug: string; name: string }) => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [type, setType] = useState("regular");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const create = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr("");
    try { onCreated(await api.groups.createRoom(g.id, { name: name.trim(), description: description.trim() || null, room_type: type })); }
    catch (x) { setErr((x as ApiError).message); setBusy(false); }
  };
  return (
    <Modal title={`Новая комната в группе «${g.name}»`} onClose={onClose}>
      <form className="form" onSubmit={(e) => void create(e)}>
        <label>Название<input autoFocus value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="Например: Планёрка отдела" /></label>
        <label>Описание<input value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} placeholder="Необязательно: для чего комната" /></label>
        <label>Тип комнаты<select value={type} onChange={(e) => setType(e.target.value)}>{TYPES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>
          <span className="help">После создания откроются настройки комнаты: укажите, кто может заходить. Пока список пуст, в комнату входят люди группы и администраторы, а если у группы задан список «Кто может входить» — все из него.</span></label>
        {err && <div className="alert error" role="alert">{err}</div>}
        <div className="row"><button className="btn primary" disabled={busy || !name.trim()}>{busy ? "Создание…" : "Создать"}</button>
          <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Отмена</button></div>
      </form>
    </Modal>
  );
}

type Lists = { owners: AclEntry[]; operators: AclEntry[]; allow: AclEntry[]; deny: AclEntry[] };
const NO_LISTS: Lists = { owners: [], operators: [], allow: [], deny: [] };
const peopleLists = (l: Lists, canOwners: boolean): PickList[] => [
  { key: "owners", title: "Владельцы", help: "Меняют название, описание и значок группы, назначают операторов и вход в группу, создают и удаляют комнаты группы. Назначает администратор.",
    empty: "Владельцев нет — группой управляют администраторы.", add: "＋ Владельцем", items: l.owners, locked: !canOwners },
  { key: "operators", title: "Операторы", help: "Создают комнаты в группе и управляют всеми её комнатами: настройки, доступ, руководители, встречи и их история. Группу не меняют и комнаты не удаляют.",
    empty: "Операторов нет.", add: "＋ Оператором", items: l.operators },
];
const accessLists = (l: Lists): PickList[] => [
  { key: "allow", title: "Кто может входить", help: "Пустой список вход не ограничивает — решают списки комнат. Заполненный: в комнаты группы входят только эти люди, а комната без своего списка открыта им всем.",
    empty: "Не ограничено — решают комнаты.", add: "＋ В доступ", items: l.allow },
  { key: "deny", title: "Кому вход закрыт", help: DENY_HELP + " Закрывает все комнаты группы.", empty: "Никому.", add: "＋ Закрыть вход", items: l.deny },
];

/** «Настройки группы» (владелец и администратор) и создание группы (администратор, `id` = null): сначала название, затем значок и люди. */
export function GroupSettingsDialog({ id, onClose, onChanged }: { id: string | null; onClose: () => void; onChanged: () => void }) {
  const [g, setG] = useState<RoomGroup | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [order, setOrder] = useState(0);
  const [lists, setLists] = useState<Lists>(NO_LISTS);
  const change = (key: string, items: AclEntry[]) => setLists((l) => ({ ...l, [key]: items }));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [del, setDel] = useState(false);
  const fill = (x: RoomGroup) => {
    setG(x); setName(x.name); setDescription(x.description ?? ""); setOrder(x.sort_order);
    const m = x.members ?? [];
    const a = x.access ?? [];
    const strip = ({ subject_type, subject_ref, display_name }: AclEntry) => ({ subject_type, subject_ref, display_name });
    setLists({ owners: m.filter((e) => e.role === "owner").map(strip), operators: m.filter((e) => e.role === "operator").map(strip),
               allow: a.filter((e) => e.effect === "allow").map(strip), deny: a.filter((e) => e.effect === "deny").map(strip) });
  };
  useEffect(() => { if (id) api.groups.get(id).then(fill).catch((e) => setErr((e as ApiError).message)); }, [id]);

  const save = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(""); setNote("");
    try {
      if (!g) { fill(await api.groups.create({ name: name.trim(), description: description.trim() || null })); setNote("Группа создана. Выберите значок и назначьте людей."); onChanged(); return; }
      await api.groups.patch(g.id, { name: name.trim(), description: description.trim() || null, ...(g.can_owners ? { sort_order: order } : {}) });
      const { owners, ...rest } = lists;
      fill(await api.groups.members(g.id, g.can_owners ? { owners, ...rest } : rest));
      setNote("Сохранено."); onChanged();
    } catch (x) { setErr((x as ApiError).message); } finally { setBusy(false); }
  };
  return (
    <Modal title={g ? `Группа «${g.name}»` : id ? "Группа комнат" : "Новая группа комнат"} onClose={onClose} wide>
      <form className="form" onSubmit={(e) => void save(e)}>
        <div className="cols">
          <label>Название<input autoFocus value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder="Например: Отдел продаж" /></label>
          {g?.can_owners && <label className="field-short">Порядок на главной<input type="number" min={-1000} max={1000} value={order} onChange={(e) => setOrder(Math.round(Number(e.target.value) || 0))} />
            <span className="help">Меньше — выше; при равном — по названию.</span></label>}
        </div>
        <label>Описание<input value={description} maxLength={500} onChange={(e) => setDescription(e.target.value)} placeholder="Необязательно, например: комнаты отдела и его проектов" /></label>
        {g && <RoomIconPicker target={api.groups.icon(g.id)} legend="Значок группы" name={name || g.name} icon={g.icon} onChange={(icon) => { setG({ ...g, icon }); onChanged(); }} />}
        {g && (
          <fieldset className="group">
            <legend>Люди группы</legend>
            <AclPicker lists={peopleLists(lists, g.can_owners)} onChange={change} search={(k, q) => api.groups.search(g.id, k, q)} />
          </fieldset>)}
        {g && (
          <fieldset className="group">
            <legend>Вход в комнаты группы</legend>
            <AclPicker lists={accessLists(lists)} onChange={change} search={(k, q) => api.groups.search(g.id, k, q)} />
          </fieldset>)}
        {err && <div className="alert error" role="alert">{err}</div>}
        {note && <div className="alert ok" role="status">{note}</div>}
        <div className="row">
          <button className="btn primary" disabled={busy || !name.trim() || (!!id && !g)}>{busy ? "Сохранение…" : g ? "Сохранить" : "Создать группу"}</button>
          <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Закрыть</button>
          <div className="spacer" />
          {g?.can_owners && <button type="button" className="btn danger" onClick={() => setDel(true)} disabled={busy}>Удалить группу</button>}
        </div>
      </form>
      {del && g && <ConfirmDialog title="Удалить группу?" confirmLabel="Удалить группу" onClose={() => setDel(false)}
                                   body={<p>Группа «{g.name}» исчезнет с главной. Комнаты останутся и будут показаны отдельно, со всеми встречами и материалами. Владельцы и операторы группы перестанут ими управлять.</p>}
                                   onConfirm={async () => { await api.groups.remove(g.id); onChanged(); onClose(); }} />}
    </Modal>
  );
}

/** Раздел администрирования «Группы комнат»: список, создание, переход к настройкам. Комнату в группу переносят в её настройках («Группа на главной»). */
export function RoomGroupsAdmin() {
  const [groups, setGroups] = useState<RoomGroup[] | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState<string | null | undefined>(undefined);
  const load = () => { api.groups.list().then(setGroups).catch((e) => setErr((e as ApiError).message)); };
  useEffect(load, []);
  return (
    <section className="card">
      <div className="row"><h2>Группы комнат</h2><div className="spacer" /><button type="button" className="btn primary" onClick={() => setOpen(null)}><Icon name="plus" size={16} /> Новая группа</button></div>
      <p className="muted">Группа собирает комнаты подразделения в одну плитку на главной. Владельцы группы (их назначает администратор) и операторы (их назначают владельцы) сами создают комнаты группы и управляют ими без доступа к администрированию.
        Существующую комнату перенесите в группу в её настройках: поле «Группа на главной».</p>
      {err && <div className="alert error" role="alert">{err}</div>}
      {groups && !groups.length && <p className="muted">Групп пока нет.</p>}
      {groups && groups.length > 0 && (
        <div className="rooms-rows" role="list">
          {groups.map((g) => (
            <button key={g.id} type="button" className="rm rg-row" role="listitem" onClick={() => setOpen(g.id)}>
              <RoomIcon name={g.name} icon={g.icon} size={36} className="rm-mark" />
              <span className="rm-main"><span className="rm-name">{g.name}</span>{g.description && <span className="rm-desc">{g.description}</span>}</span>
              <span className="rm-cap">порядок {g.sort_order}</span>
              <span className="rm-act"><span className="btn mini">Настроить <Icon name="gear" size={14} /></span></span>
            </button>))}
        </div>)}
      {open !== undefined && <GroupSettingsDialog id={open} onClose={() => setOpen(undefined)} onChanged={load} />}
    </section>
  );
}
