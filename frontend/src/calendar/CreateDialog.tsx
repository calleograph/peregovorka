import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, type Room } from "../api";
import { calendarApi, type CalendarStatus, type CreatedEvent } from "../calendarApi";
import { buildCreateBody, defaultForm, DURATIONS, durationText, endOf, formError, includeTypedEmail, localZone, newKey, REPEATS, WEEKDAYS, type CreateForm } from "../calendarView";
import { Modal } from "../components/Dialogs";
import { useToast } from "../components/Toast";
import { copyText } from "../util";
import { errText } from "./common";
import { TimeField } from "./TimeField";
import { Who, unfinishedAttendee } from "./Who";

export interface UnconfirmedMeeting {
  form: CreateForm;
  key: string;
  body: Record<string, unknown>;
  message: string;
}

export function CreateDialog({ status, initial, minutes, draft, onDraft, onClose, onCreated }: {
  status: CalendarStatus; initial: Date; minutes?: number; draft: UnconfirmedMeeting | null;
  onDraft: (d: UnconfirmedMeeting | null) => void; onClose: () => void; onCreated: (c: CreatedEvent) => void;
}) {
  const [f, setF] = useState<CreateForm>(() => draft?.form ?? defaultForm(initial, status.guests_allowed, minutes));
  const [query, setQuery] = useState("");
  const [rooms, setRooms] = useState<Room[]>([]);
  const [roomError, setRoomError] = useState("");
  const [roomRequest, setRoomRequest] = useState(0);
  const [busy, setBusy] = useState(false);
  const uncertain = draft !== null;
  const [err, setErr] = useState(draft?.message ?? "");
  const [done, setDone] = useState<CreatedEvent | null>(null);
  const sending = useRef(false);
  const [key, setKey] = useState(() => draft?.key ?? newKey());
  const set = (p: Partial<CreateForm>) => setF((x) => ({ ...x, ...p }));
  useEffect(() => {
    let current = true;
    setRoomError("");
    api.rooms().then((available) => {
      if (current) setRooms(available.filter((r) => (r.lifetime ?? "permanent") === "permanent" && (r.lifecycle ?? "active") === "active"));
    }).catch((e) => { if (current) setRoomError(errText(e)); });
    return () => { current = false; };
  }, [roomRequest]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (sending.current) return;
    let request = draft;
    if (!request) {
      const bad = formError(f);
      if (bad) { setErr(bad); return; }
      const attendees = includeTypedEmail(f.attendees, query);
      if (!attendees) { setErr(unfinishedAttendee); return; }
      const form = { ...f, attendees };
      request = { form, body: buildCreateBody(form, key, localZone()), key, message: "" };
      setF(form); setQuery("");
    }
    sending.current = true; setBusy(true); setErr("");
    try {
      const c = await calendarApi.create(request.body);
      onDraft(null); setDone(c); onCreated(c);
    } catch (x) {
      const message = x instanceof ApiError && x.status === 500 ? "Сервер не подтвердил создание встречи." : errText(x);
      const unknown = x instanceof ApiError && (x.status === 500 || ["exchange_uncertain", "busy", "network"].includes(x.code)
        || (x.code === "error" && [502, 503, 504].includes(x.status)));
      if (unknown || draft) onDraft({ ...request, message });
      setErr(message);
    } finally { sending.current = false; setBusy(false); }
  };
  const [toast, show] = useToast();
  const copy = (url: string, what: string) => void copyText(url).then((ok) => show(ok ? `${what} скопирована` : "Не удалось скопировать", ok ? "ok" : "error"));
  if (done) {
    const count = done.attendee_count;
    return <Modal title="Встреча создана" onClose={onClose}>
      <div className="stack">
        <p>«{done.title}» появилась в вашем календаре Outlook.</p>
        {count !== undefined ? <p>{count ? `Адресатов приглашения в Exchange: ${count}.` : "Приглашённых участников нет."}</p> : null}
        {done.confirmation_status === "sent" && <p>Подтверждение отправлено на вашу почту.</p>}
        {done.confirmation_status === "pending" && <p role="status">Статус письма на вашу почту пока неизвестен.</p>}
        {done.confirmation_status === "failed" && <div className="alert warn" role="status">Письмо с подтверждением на вашу почту отправить не удалось. Встреча уже есть в календаре.</div>}
        {done.skipped?.length ? <div className="alert warn">У этих сотрудников в профиле нет адреса почты, приглашение им не отправлено: {done.skipped.join(", ")}.</div> : null}
        {done.join_url && <div className="cal-link"><span>Для сотрудников</span><code>{done.join_url}</code><button className="btn mini" onClick={() => copy(done.join_url!, "Ссылка")}>Копировать</button></div>}
        {done.guest_url && <div className="cal-link"><span>Для внешних участников</span><code>{done.guest_url}</code><button className="btn mini" onClick={() => copy(done.guest_url!, "Гостевая ссылка")}>Копировать</button></div>}
        <div className="row"><button className="btn primary" onClick={onClose}>Готово</button></div>
      </div>{toast}
    </Modal>;
  }
  const end = endOf(f.time, f.minutes);
  return <Modal title="Новая встреча" onClose={() => { if (!sending.current) onClose(); }} wide>
    <form className="form cal-form cal-create" onSubmit={(e) => void submit(e)} noValidate aria-busy={busy}>
      <fieldset className="cal-form-body" disabled={busy || uncertain}>
        <label className="cal-f">Название<input value={f.title} maxLength={200} onChange={(e) => set({ title: e.target.value })} placeholder="Например, согласование бюджета" /></label>
        <div className="cal-schedule">
          <label className="cal-f">Дата<input type="date" value={f.date} onChange={(e) => set({ date: e.target.value })} /></label>
          <div className="cal-f"><span>Начало</span><TimeField label="Начало" value={f.time} onChange={(time) => set({ time })} /></div>
          <label className="cal-f">Длительность<select value={f.minutes} onChange={(e) => set({ minutes: Number(e.target.value) })}>{[...new Set([...DURATIONS, f.minutes])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{durationText(m)}</option>)}</select></label>
          <label className="cal-f">Повторение<select value={f.repeat} onChange={(e) => set({ repeat: e.target.value as CreateForm["repeat"] })}>{REPEATS.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</select></label>
        </div>
        {end && <p className="cal-end">{f.time} – {end.text}{end.nextDay ? " (на следующий день)" : ""}</p>}
        {f.repeat !== "none" && <div className="cal-series">
          {f.repeat === "weekly" && <span className="cal-days" role="group" aria-label="Дни недели">{WEEKDAYS.map((w, i) => <button key={w} type="button" className={`chip ${f.days.includes(i) ? "on" : ""}`} aria-pressed={f.days.includes(i)} onClick={() => set({ days: f.days.includes(i) ? f.days.filter((d) => d !== i) : [...f.days, i] })}>{w}</button>)}</span>}
          <select aria-label="Окончание повторения" value={f.endMode} onChange={(e) => set({ endMode: e.target.value as CreateForm["endMode"] })}><option value="never">Без окончания</option><option value="count">Повторить N раз</option><option value="date">До даты</option></select>
          {f.endMode === "count" && <input type="number" aria-label="Число повторений" min={1} max={999} value={f.count} onChange={(e) => set({ count: Number(e.target.value) })} />}
          {f.endMode === "date" && <input type="date" aria-label="Повторять до" value={f.until} min={f.date} onChange={(e) => set({ until: e.target.value })} />}
        </div>}
        <div className="cal-place">
          <label className="cal-f">Место<input value={f.location} maxLength={300} onChange={(e) => set({ location: e.target.value })} placeholder="Кабинет или адрес" /></label>
          <label className="cal-f">Переговорка<select value={f.conference ? f.roomId || "new" : "none"} onChange={({ target: { value } }) => set({ conference: value !== "none", roomId: ["none", "new"].includes(value) ? "" : value, guest: false })}>
            <option value="new">Новая комната для встречи</option><option value="none">Без видеоконференции</option>
            {!!rooms.length && <optgroup label="Постоянные переговорки">{rooms.map((room) => <option key={room.id} value={room.id}>{room.name}</option>)}</optgroup>}
          </select></label>
        </div>
        {roomError && <p className="cal-room-error" role="status">Не удалось загрузить переговорки. <button className="btn ghost mini" type="button" onClick={() => setRoomRequest((n) => n + 1)}>Повторить</button></p>}
        {status.guests_allowed && f.conference && !f.roomId && <label className="check cal-guest"><input type="checkbox" checked={f.guest} onChange={(e) => set({ guest: e.target.checked })} />Добавить гостевую ссылку для входа без учётной записи</label>}
        <Who list={f.attendees} onChange={(attendees) => set({ attendees })} query={query} onQuery={setQuery} onError={setErr} />
        <label className="cal-f">Описание<textarea value={f.description} maxLength={4000} rows={2} onChange={(e) => set({ description: e.target.value })} placeholder="Повестка встречи (необязательно)" /></label>
      </fieldset>
      {err && <div className={`alert ${uncertain ? "warn" : "error"}`} role="alert">{err}{uncertain && " Проверьте результат, чтобы продолжить с той же встречей."}</div>}
      <div className="cal-form-foot"><button className="btn primary" disabled={busy}>{busy ? (uncertain ? "Проверяем…" : "Создаём…") : uncertain ? "Проверить результат" : "Создать встречу"}</button>
        {uncertain && <button type="button" className="btn ghost" disabled={busy} onClick={() => { onDraft(null); setKey(newKey()); setF(defaultForm(initial, status.guests_allowed, minutes)); setQuery(""); setErr(""); }}>Начать другую встречу</button>}
        <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>{uncertain ? "Закрыть" : "Отмена"}</button></div>
    </form>
  </Modal>;
}
