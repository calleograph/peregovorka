import { useCallback, useEffect, useState } from "react";
import { api, type ApiError, type MediaItem, type MeetingMedia } from "../api";
import { fmtTime } from "../mediaPlayerMath";
import { bytes, fmt } from "../util";
import { Icon } from "./Icons";
import { useLocation } from "react-router-dom";
import { parseMoment } from "../player/playerMath";
import { openPlayer } from "../player/store";

const ready = (m: MediaItem) => `${fmtTime(m.duration_s ?? 0)} · ${bytes(m.size_bytes)} · ${m.has_video ? "MP4" : "M4A"}${m.started_at ? ` · с ${fmt(m.started_at)}` : ""}`;
/** Этап общей записи: пока файл не готов, показываем, что именно происходит, а не «ошибку»; «Смотреть» доступна, когда файл можно открыть. */
const PHASE_TEXT: Record<string, (m: MediaItem) => string> = {
  recording: () => "идёт запись встречи…",
  finalizing: (m) => (m.has_video ? "запись завершена, файл закрывается — обычно до минуты…" : "формируется…"),
  saving: (m) => `${ready(m)} · переносится в хранилище (смотреть можно сейчас)`,
  failed: (m) => `не удалось сформировать: ${m.error ?? "ошибка"}`,
  missing: () => "файл удалён из хранилища",
  archived: () => "в архиве: хранилище выведено из работы",
  deleting: (m) => `удаляется${m.delete_error ? `: ${m.delete_error}` : ""}${m.delete_next_at ? ` · повтор в ${new Date(m.delete_next_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}` : ""}`,
  ready,
};
const TITLE: Record<string, string> = { mix_video: "Видеозапись встречи", mix_audio: "Аудиозапись встречи", participant: "Запись участника" };

/** Блок «Записи» на странице завершённой встречи: общая запись (основной материал) и, для администратора, файлы участников. «Смотреть» и «Слушать» открывают плеер поверх страницы. */
export default function RecordingsBlock({ meetingId }: { meetingId: string }) {
  const [data, setData] = useState<MeetingMedia | null>(null);
  const [err, setErr] = useState("");
  const { search } = useLocation();
  const load = useCallback(() => api.meetingMedia(meetingId).then((d) => { setData(d); setErr(""); }).catch((e) => setErr((e as ApiError).message)), [meetingId]);
  useEffect(() => { void load(); }, [load]);
  // пока общая запись формируется в фоне — обновляем список
  const processing = !!data?.mixes.some((m) => m.status === "processing" || m.phase === "saving");
  useEffect(() => { if (!processing) return; const t = window.setInterval(() => void load(), 8000); return () => window.clearInterval(t); }, [processing, load]);

  // ссылка на момент записи (?rec=…&t=…): открывается только если запись входит в список доступных этому пользователю
  useEffect(() => {
    const mom = parseMoment(search);
    const m = mom && data?.mixes.find((x) => x.id === mom.rec);
    if (mom && m && m.status === "ready") openPlayer({ id: m.id, meetingId, title: m.has_video ? "Запись встречи (видео)" : "Запись встречи (звук)", kind: m.kind, hasVideo: m.has_video, durationS: m.duration_s ?? 0, canDownload: m.can_download, startAt: mom.t });
  }, [data, search, meetingId]);

  if (err) return null;                                  // записей нет или нет доступа — блок не показываем
  if (!data || (!data.mixes.length && !data.participants.length)) return null;
  const open = (m: MediaItem, title: string, subtitle?: string) => openPlayer({ id: m.id, meetingId, title, subtitle, kind: m.kind, hasVideo: m.has_video, durationS: m.duration_s ?? 0, canDownload: m.can_download });

  return (
    <div className="card rec-block" aria-label="Записи встречи">
      <h2>Записи</h2>
      {data.mixes.map((m) => {
        const vids = data.mixes.filter((x) => x.has_video);
        const title = (TITLE[m.kind] ?? "Запись") + (m.has_video && vids.length > 1 ? ` — часть ${vids.indexOf(m) + 1} из ${vids.length}` : "");   // остановка и повторный запуск видеозаписи дают отдельные фрагменты
        return (
        <div key={m.id} className="rec-row">
          <Icon name={m.has_video ? "video" : "mic"} size={20} />
          <div className="rec-info">
            <b>{title}</b>
            <span className="muted small">
              {PHASE_TEXT[m.phase ?? ""]?.(m) ?? (m.status === "processing" ? (m.has_video ? "идёт запись или обработка файла…" : "формируется…") : m.status === "failed" ? `не удалось сформировать: ${m.error ?? "ошибка"}` : m.file_state === "missing" ? "файл удалён из хранилища"
                : `${fmtTime(m.duration_s ?? 0)} · ${bytes(m.size_bytes)} · ${m.has_video ? "MP4" : "M4A"}${m.started_at ? ` · с ${fmt(m.started_at)}` : ""}`)}
            </span>
          </div>
          <button type="button" className="btn primary" disabled={m.status !== "ready" || m.file_state === "missing" || m.file_state === "archived"} onClick={() => open(m, title)}>
            {m.has_video ? "Смотреть" : "Слушать"}
          </button>
        </div>
        );
      })}
      {data.participants.length > 0 && (
        <details className="rec-individual">
          <summary>Индивидуальные записи участников ({data.participants.length})</summary>
          {data.participants.map((p) => (
            <div key={p.id} className="rec-row small">
              <Icon name="mic" size={16} />
              <div className="rec-info"><span>{p.name}</span><span className="muted">{fmtTime(p.duration_s ?? 0)} · {bytes(p.size_bytes)}</span></div>
              <button type="button" className="btn mini" disabled={p.file_state === "missing" || p.file_state === "archived"} onClick={() => open(p, p.name ?? "Запись участника", "запись участника")}>Слушать</button>
            </div>
          ))}
        </details>
      )}
    </div>
  );
}
