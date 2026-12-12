// Журнал нужен и до входа в комнату. Здесь нет зависимостей от WebRTC и LiveKit.
import { api } from "./api";
import { redactSecrets } from "./lkDiag";

export interface EventFields { meetingId?: string; reason?: string; detail?: string; room?: string; data?: Record<string, unknown> }
export function reportEvent(event: string, fields: EventFields = {}): void {
  // токены доступа и join_request из текстов ошибок удаляются до отправки на сервер
  api.clientEvent({ event, meeting_id: fields.meetingId, reason: fields.reason && redactSecrets(fields.reason, 200), detail: fields.detail && redactSecrets(fields.detail, 280), room: fields.room, data: scrub(fields.data) });
}
/** Строковые значения данных события проходят через redactSecrets (на случай URL с токеном в тексте). */
function scrub(data?: Record<string, unknown>): Record<string, unknown> | undefined {
  if (!data) return data;
  const walk = (v: unknown, depth = 0): unknown => {
    if (typeof v === "string") return redactSecrets(v, 300);
    if (v === null || typeof v !== "object") return v;
    if (depth > 4) return "…";
    if (Array.isArray(v)) return v.slice(0, 40).map((x) => walk(x, depth + 1));
    return Object.fromEntries(Object.entries(v as Record<string, unknown>).map(([k, x]) => [k, walk(x, depth + 1)]));
  };
  return walk(data) as Record<string, unknown>;
}
