import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getActiveMeeting, useActiveMeeting } from "../activeMeeting";
import { ApiError } from "../api";
import { desktop, desktopNotify, onDesktopCommand } from "../desktop";
import { Icon } from "../components/Icons";
import { callsApi, callRoomPath, isRinging, onRoomCall, onUserChannelReady, type RoomCall } from "./roomCalls";
import "./calls.css";

/** Личный канал общий для всех страниц. Сервер присылает изменение и на остальные устройства адресата. */
export function IncomingCalls({ userId }: { userId: string }) {
  const navigate = useNavigate();
  const meeting = useActiveMeeting();
  const [pending, setPending] = useState<RoomCall[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const working = useRef(false);
  const mounted = useRef(false);
  const nativeIds = useRef(new Set<string>());
  const pendingRef = useRef(pending);
  pendingRef.current = pending;
  useEffect(() => {
    mounted.current = true;
    let alive = true, seq = 0;
    const touched = new Set<string>();
    const sync = async () => {
      const version = ++seq; touched.clear();
      try {
        const { items } = await callsApi.pending();
        if (!alive || version !== seq) return;
        const changed = new Set(touched);
        setPending((rows) => [...rows.filter((r) => changed.has(r.id)), ...items.filter((r) => r.recipient_id === userId && !changed.has(r.id) && isRinging(r))]);
      } catch { /* при восстановлении соединения повторяем запрос */ }
    };
    const off = onRoomCall((call) => {
      if (call.recipient_id !== userId) return;
      touched.add(call.id);
      setPending((rows) => [...rows.filter((r) => r.id !== call.id), ...(isRinging(call) ? [call] : [])]);
    });
    const visible = () => { if (!document.hidden) void sync(); };
    const ready = onUserChannelReady(sync);
    window.addEventListener("focus", sync); document.addEventListener("visibilitychange", visible);
    void sync();
    return () => {
      alive = false; mounted.current = false; off(); ready();
      window.removeEventListener("focus", sync); document.removeEventListener("visibilitychange", visible);
      for (const id of nativeIds.current) desktop?.dismissCall?.(id);
      nativeIds.current.clear();
    };
  }, [userId]);
  useEffect(() => {
    if (!pending.length) return;
    const t = window.setTimeout(() => setPending((rows) => rows.filter((r) => isRinging(r))), Math.max(0, Math.min(...pending.map((r) => Date.parse(r.expires_at))) - Date.now()) + 15);
    return () => window.clearTimeout(t);
  }, [pending]);

  const answer = useCallback(async (id: string, accept: boolean) => {
    if (working.current) return;
    working.current = true; setBusy(id); setError("");
    try {
      const call = pendingRef.current.find((r) => r.id === id) ?? await callsApi.get(id);
      if (!mounted.current || call.recipient_id !== userId || !isRinging(call)) return;
      const active = getActiveMeeting();
      if (accept && active && active !== call.meeting_id) {
        setError("Сначала выйдите из текущей встречи. До окончания вызова его можно принять здесь."); return;
      }
      if (accept) {
        const result = await callsApi.accept(id);
        if (!mounted.current) return;
        const current = getActiveMeeting();
        if (!current) {
          const route = callRoomPath(result.join_url, call.meeting_id, window.location.origin);
          navigate(route, { state: { answeredMeeting: call.meeting_id } });
        } else if (current !== call.meeting_id) setError("Ответ принят. Вы остались в текущей встрече.");
      } else await callsApi.decline(id);
      if (mounted.current) setPending((rows) => rows.filter((r) => r.id !== id));
    } catch (e) {
      if (!mounted.current) return;
      setError((e as Error).message || "Не удалось ответить на вызов.");
      if (e instanceof ApiError && ["call_expired", "call_closed", "meeting_ended"].includes(e.code)) setPending((rows) => rows.filter((r) => r.id !== id));
    } finally { working.current = false; if (mounted.current) setBusy(null); }
  }, [userId, navigate]);
  useEffect(() => {
    const a = onDesktopCommand("call-answer", (c) => { if (c.callId) void answer(c.callId, true); });
    const d = onDesktopCommand("call-decline", (c) => { if (c.callId) void answer(c.callId, false); });
    return () => { a(); d(); };
  }, [answer]);
  useEffect(() => {
    const ids = new Set(pending.map((c) => c.id));
    for (const id of nativeIds.current) if (!ids.has(id)) { desktop?.dismissCall?.(id); nativeIds.current.delete(id); }
    const present = (event?: Event) => {
      for (const c of pending) {
        if (!isRinging(c)) continue;
        if (nativeIds.current.has(c.id) && (!desktop?.presentCall || !event)) continue;
        if (desktop?.presentCall) {
          desktop.presentCall({ id: c.id, caller: c.caller_name, room: c.room_name, expiresAt: Date.parse(c.expires_at) });
          nativeIds.current.add(c.id);
        } else if (desktopNotify({ tag: "room-call:" + c.id, kind: "meeting", title: "Входящий вызов", body: c.caller_name + " · " + c.room_name })) nativeIds.current.add(c.id);
      }
    };
    present(); window.addEventListener("blur", present); document.addEventListener("visibilitychange", present);
    return () => { window.removeEventListener("blur", present); document.removeEventListener("visibilitychange", present); };
  }, [pending]);
  if (!pending.length && !error) return null;
  return <aside className="incoming-calls" aria-label="Вызовы">
    {pending.map((c) => <article key={c.id} className="incoming-card" aria-label="Входящий вызов">
      <div className="incoming-line"><Icon name="phone" size={18} /><strong>Входящий вызов</strong></div>
      <p role="status"><b>{c.caller_name}</b> зовёт в переговорку «{c.room_name}».</p>
      {meeting && meeting !== c.meeting_id && <p className="muted small">Сейчас вы в другой встрече. Чтобы принять вызов, сначала выйдите из неё.</p>}
      <div className="row wrap"><button className="btn primary" disabled={!!busy || !!meeting && meeting !== c.meeting_id} onClick={() => void answer(c.id, true)}>Принять</button>
        <button className="btn" disabled={!!busy} onClick={() => void answer(c.id, false)}>Отклонить</button></div>
    </article>)}
    {error && <div className="incoming-card"><p role="alert">{error}</p><button className="btn mini" onClick={() => setError("")}>Закрыть</button></div>}
  </aside>;
}
