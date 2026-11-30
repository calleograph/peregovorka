import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Modal } from "../components/Dialogs";
import { Icon } from "../components/Icons";
import { usePeopleSearch } from "../chat/usePeopleSearch";
import type { Person } from "../chat/chatApi";
import { callsApi, isRinging, onRoomCall, onUserChannelReady, type RoomCall } from "./roomCalls";

const statusText = { pending: "Вызываем…", accepted: "Вызов принят", declined: "Вызов отклонён", expired: "Нет ответа", cancelled: "Вызов отменён" };

export function InviteEmployee({ meetingId }: { meetingId: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [call, setCall] = useState<RoomCall | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const early = useRef<RoomCall | null>(null);
  const search = useCallback((q: string) => callsApi.people(meetingId, q), [meetingId]);
  const { res, busy: searching, error: searchError } = usePeopleSearch(open ? query : "", search);

  useEffect(() => onRoomCall((update) => {
    if (update.meeting_id !== meetingId) return;
    if (sending.current && update.status !== "pending") early.current = update;
    setCall((previous) => previous?.id === update.id && previous.status === "pending" ? update : previous);
  }), [meetingId]);
  useEffect(() => {
    if (!call || call.status !== "pending") return;
    let current = true, timer = 0;
    const refresh = async () => {
      try {
        const fresh = await callsApi.get(call.id);
        if (!current) return;
        setCall((c) => c?.id === fresh.id && c.status === "pending" ? fresh : c);
        if (fresh.status !== "pending") setError("");
        else if (!isRinging(fresh)) timer = window.setTimeout(refresh, 1500);
      } catch (e) {
        if (!current) return;
        setError((e as Error).message); timer = window.setTimeout(refresh, 5000);
      }
    };
    const expire = window.setTimeout(refresh, Math.max(0, Date.parse(call.expires_at) - Date.now()) + 100);
    const ready = onUserChannelReady(refresh);
    window.addEventListener("focus", refresh);
    return () => { current = false; window.clearTimeout(expire); window.clearTimeout(timer); ready(); window.removeEventListener("focus", refresh); };
  }, [call?.id, call?.status, call?.expires_at]);
  const invite = async (p: Person) => {
    if (sending.current) return;
    sending.current = true; early.current = null; setBusy(true); setError("");
    try {
      const sent = await callsApi.invite(meetingId, p), received = early.current as RoomCall | null;
      setCall(received?.id === sent.id ? received : sent); setQuery("");
    } catch (e) { setError((e as Error).message); }
    finally { sending.current = false; setBusy(false); }
  };
  const cancel = async () => {
    if (!call || sending.current) return;
    sending.current = true; setBusy(true); setError("");
    try { setCall(await callsApi.cancel(call.id)); }
    catch (e) { setError((e as Error).message); try { setCall(await callsApi.get(call.id)); } catch { /* сервер пока недоступен */ } }
    finally { sending.current = false; setBusy(false); }
  };
  const ringing = call?.status === "pending";
  return <>
    <button type="button" className="btn mini invite-employee" aria-haspopup="dialog" aria-label="Позвать сотрудника" title="Позвать сотрудника" onClick={() => setOpen(true)}>
      <Icon name="plus" size={17} /><span>Позвать сотрудника</span>
    </button>
    {open && createPortal(<Modal title="Позвать сотрудника" onClose={() => setOpen(false)}>
      <div className="call-picker">
        {call && <div className="call-progress"><p role="status"><b>{call.recipient_name}</b> · {statusText[call.status]}</p>
          {ringing && <button type="button" className="btn mini" disabled={busy} onClick={() => void cancel()}>Отменить вызов</button>}</div>}
        {!ringing && <><label>Поиск сотрудника<input type="search" value={query} maxLength={100} aria-label="Поиск сотрудника" placeholder="Имя, логин или почта" onChange={(e) => { setQuery(e.target.value); setError(""); }} /></label>
          {searching && <p className="muted small" role="status">Ищем сотрудников…</p>}
          {res && !res.users.length && <p role="status">Сотрудник не найден.</p>}
          {res?.directory === "unavailable" && <p className="muted small">Каталог временно недоступен. Показаны сотрудники, которые уже входили в систему.</p>}
          {!!res?.users.length && <ul className="call-people">{res.users.map((p) => <li key={p.id || p.ref}>
            <div><b>{p.name}</b><small>{[p.department, p.login].filter(Boolean).join(" · ")}</small></div>
            <button type="button" className="btn mini" aria-label={`Позвонить: ${p.name}`} disabled={busy} onClick={() => void invite(p)}>Позвонить</button>
          </li>)}</ul>}</>}
        {(error || searchError) && <p className="alert error" role="alert">{error || searchError}</p>}
      </div>
    </Modal>, document.body)}
  </>;
}
