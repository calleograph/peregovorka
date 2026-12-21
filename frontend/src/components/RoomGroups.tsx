import { useEffect, useState, type FormEvent } from "react";
import { api, type AclEntry, type ApiError, type Room, type RoomGroup } from "../api";
import AclPicker from "./AclPicker";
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

/** Плитка группы (вид «Плитка») или строка (вид «Список»): открывает группу. */
export function GroupCard({ g, rooms, list, onOpen }: { g: RoomGroup; rooms: Room[]; list: boolean; onOpen: () => void }) {
  const s = groupStats(rooms);
  const state = (
    <>
      {s.onair > 0 && <span className="pill onair" title="Идёт прямой эфир"><i className="pulse" aria-hidden />ЭФИР{s.onair > 1 ? ` · ${s.onair}` : ""}</span>}
      {s.busy > 0 ? <span className="pill live" title="Комнат, где сейчас идёт встреча"><i className="pulse" aria-hidden />Идёт встреча{s.busy > 1 ? ` · ${s.busy}` : ""}</span>
        : <span className="pill free"><i className="pulse" aria-hidden />Встреч нет</span>}
    </>
  );
  const label = `Группа «${g.name}»: ${s.total} ${roomsWord(s.total)}${s.busy ? `, идёт встреча в ${s.busy}` : ""}`;
  if (list) {
    return (
      <button type="button" className={`rm rg-row ${s.busy ? "is-live" : ""}`} role="listitem" onClick={onOpen} aria-label={label}>
        <RoomIcon name={g.name} icon={g.icon} size={38} className="rm-mark" />
        <span className="rm-main"><span className="rm-name">{g.name} <span className="tag rg-kind"><Icon name="grid" size={12} /> Группа</span></span>
          {g.description && <span className="rm-desc">{g.description}</span>}</span>
        <span className="rm-tags">{g.role && <span className="tag">{ROLE_LABEL[g.role]}</span>}</span>
        <span className="rm-status">{state}</span>
        <span className="rm-cap">{s.total} {roomsWord(s.total)}</span>
        <span className="rm-act"><span className="btn mini go">Открыть <Icon name="arrowR" size={14} /></span></span>
      </button>
    );
  }
  return (
    <div className="rc-cell rg-cell">
      <button type="button" className={`room-card rc rg ${s.busy ? "is-live" : ""}`} onClick={onOpen} aria-label={label}>
        <span className="rc-top">
          <RoomIcon name={g.name} icon={g.icon} size={40} className="rc-mark" />
          <span className="rc-title">
            <span className="rc-h" title={g.name}>{g.name}</span>
            <span className="rc-state">{state}</span>
          </span>
        </span>
        {g.description && <span className="rc-desc">{g.description}</span>}
        <span className="rc-tags"><span className="tag rg-kind"><Icon name="grid" size={12} /> Группа комнат</span>{g.role && <span className="tag">{ROLE_LABEL[g.role]}</span>}</span>
        <span className="rc-foot">
          <span className="rc-cap">{s.total} {roomsWord(s.total)}</span>
          <span className="rc-go btn mini go">Открыть <Icon name="arrowR" size={15} /></span>
        </span>
      </button>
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
          <span className="help">После создания откроются настройки комнаты: укажите, кто может заходить. Пока список пуст, комнату видят только люди группы и администраторы.</span></label>
        {err && <div className="alert error" role="alert">{err}</div>}
        <div className="row"><button className="btn primary" disabled={busy || !name.trim()}>{busy ? "Создание…" : "Создать"}</button>
          <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Отмена</button></div>
      </form>
    </Modal>
  );
}

const PEOPLE = {
  left: { title: "Владельцы", help: "Меняют название, описание и значок группы, назначают операторов, создают и удаляют комнаты группы. Назначает администратор.", empty: "Владельцев нет — группой управляют администраторы.", add: "＋ Владельцем" },
  right: { title: "Операторы", help: "Создают комнаты в группе и управляют всеми её комнатами: настройки, доступ, руководители, встречи и их история. Группу не меняют и комнаты не удаляют.", empty: "Операторов нет.", add: "＋ Оператором" },
};

/** «Настройки группы» (владелец и администратор) и создание группы (администратор, `id` = null): сначала название, затем значок и люди. */
export function GroupSettingsDialog({ id, onClose, onChanged }: { id: string | null; onClose: () => void; onChanged: () => void }) {
  const [g, setG] = useState<RoomGroup | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [order, setOrder] = useState(0);
  const [owners, setOwners] = useState<AclEntry[]>([]);
  const [operators, setOperators] = useState<AclEntry[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [del, setDel] = useState(false);
  const fill = (x: RoomGroup) => {
    setG(x); setName(x.name); setDescription(x.description ?? ""); setOrder(x.sort_order);
    const m = x.members ?? [];
    const strip = ({ subject_type, subject_ref, display_name }: AclEntry) => ({ subject_type, subject_ref, display_name });
    setOwners(m.filter((e) => e.role === "owner").map(strip)); setOperators(m.filter((e) => e.role === "operator").map(strip));
  };
  useEffect(() => { if (id) api.groups.get(id).then(fill).catch((e) => setErr((e as ApiError).message)); }, [id]);

  const save = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(""); setNote("");
    try {
      if (!g) { fill(await api.groups.create({ name: name.trim(), description: description.trim() || null })); setNote("Группа создана. Выберите значок и назначьте людей."); onChanged(); return; }
      await api.groups.patch(g.id, { name: name.trim(), description: description.trim() || null, ...(g.can_owners ? { sort_order: order } : {}) });
      fill(await api.groups.members(g.id, g.can_owners ? { owners, operators } : { operators }));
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
            <AclPicker acl={owners} moderators={operators} onChange={(n) => { setOwners(n.acl); setOperators(n.moderators); }} search={(k, q) => api.groups.search(g.id, k, q)}
                       texts={PEOPLE} lockLeft={!g.can_owners} />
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
