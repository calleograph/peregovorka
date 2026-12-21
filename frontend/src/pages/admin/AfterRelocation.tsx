import { useCallback, useEffect, useState } from "react";
import { api, type ApiError, type ArchiveBatch, type ArchiveOverview, type ArchivePreview } from "../../api";
import { ConfirmDialog, Modal } from "../../components/Dialogs";
import { fmtDate } from "./common";

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString("ru-RU") : "—");
const reasons = (r: Record<string, number>) => Object.entries(r).map(([k, n]) => `${k} — ${n}`).join("; ");

/** «После переезда»: ссылки на материалы хранилища, выведенного из работы, отсоединяются от сверки партией и возвращаются ею же (services/material_archive.py). */
export default function AfterRelocation({ disabled, onChanged }: { disabled: boolean; onChanged: () => void }) {
  const [ov, setOv] = useState<ArchiveOverview | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [checking, setChecking] = useState("");
  const [preview, setPreview] = useState<ArchivePreview | null>(null);
  const [undo, setUndo] = useState<ArchiveBatch | null>(null);
  const load = useCallback(() => api.admin.archiveOverview().then(setOv).catch((e) => setError((e as ApiError).message)), []);
  useEffect(() => { void load(); }, [load]);
  if (!ov || (!ov.retired.length && !ov.batches.length)) return error ? <div className="alert error" role="alert">{error}</div> : null;

  const check = async (id: string) => {
    setChecking(id); setError(""); setNotice("");
    try { setPreview(await api.admin.archivePreview(id)); } catch (e) { setError((e as ApiError).message); }
    setChecking("");
  };
  const changed = (text: string) => { setNotice(text); void load(); onChanged(); };

  return (
    <div className="card">
      <h3>После переезда</h3>
      <p className="muted small">Старое хранилище отключено навсегда, а сверка всё ещё пытается проверить выгруженные туда материалы? Отсоедините эти ссылки: сверка и страницы
        перестанут обращаться к хранилищу. Встречи, тексты стенограмм и протоколов в базе остаются, партию можно вернуть.</p>
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert info" role="status">{notice}</div>}
      {ov.retired.length > 0 && (
        <div className="table-scroll"><table className="table">
          <thead><tr><th>Хранилище не используется</th><th>Адрес</th><th>В архиве</th><th /></tr></thead>
          <tbody>{ov.retired.map((p) => (
            <tr key={p.id}><td>{p.name}</td><td className="small"><code>{p.address}</code></td><td>{p.archived}</td>
              <td><button className="btn mini" disabled={disabled || !!checking} onClick={() => void check(p.id)}>{checking === p.id ? "Проверка…" : "Проверить…"}</button></td></tr>))}</tbody>
        </table></div>)}
      {ov.batches.length > 0 && (<>
        <h4>Отсоединённые партии</h4>
        <div className="table-scroll"><table className="table">
          <thead><tr><th>Когда</th><th>Хранилище</th><th>Ссылок</th><th>Кто</th><th /></tr></thead>
          <tbody>{ov.batches.map((b) => (
            <tr key={b.id}><td className="small">{b.created_at ? fmtDate(b.created_at) : "—"}</td><td>{b.profile}</td><td>{b.count}</td><td className="small">{b.actor ?? "—"}</td>
              <td>{b.undone_at ? <span className="muted small">возвращена {fmtDate(b.undone_at)}</span>
                : <button className="btn mini ghost" disabled={disabled} onClick={() => setUndo(b)}>Вернуть…</button>}</td></tr>))}</tbody>
        </table></div></>)}
      {preview && <ArchiveDialog preview={preview} onClose={() => setPreview(null)}
        onDone={(n) => { setPreview(null); changed(`Отсоединено ссылок: ${n}. Сверка их больше не проверяет.`); }} />}
      {undo && <ConfirmDialog title="Вернуть партию в сверку?" danger={false} confirmLabel="Вернуть" onClose={() => setUndo(null)}
        body={<p>Ссылки ({undo.count}) снова будут проверяться. Если хранилище «{undo.profile}» по-прежнему недоступно, в отчёте сверки вернётся «не удалось проверить».</p>}
        onConfirm={async () => {
          const r = await api.admin.archiveUndo(undo.id);
          changed(`Возвращено ссылок: ${r.returned}.${Object.keys(r.skipped).length ? ` Пропущено: ${reasons(r.skipped)}.` : ""}`);
        }} />}
    </div>
  );
}

function ArchiveDialog({ preview: p, onClose, onDone }: { preview: ArchivePreview; onClose: () => void; onDone: (count: number) => void }) {
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const apply = async () => {
    setBusy(true); setErr("");
    try { onDone((await api.admin.archiveApply(p.profile.id, p.token)).count); } catch (e) { setErr((e as ApiError).message); setBusy(false); }
  };
  return (
    <Modal title={`Отсоединить материалы: ${p.profile.name}`} onClose={busy ? () => undefined : onClose}>
      <p className="small"><code>{p.profile.address}</code></p>
      {p.reachable
        ? <div className="alert warn">Хранилище сейчас отвечает. Отсоединяйте ссылки, только если его действительно выводят из работы: файлы оттуда станут недоступны в приложении.</div>
        : <div className="alert info">Хранилище недоступно: {p.error}</div>}
      {p.count > 0 ? (<>
        <p>Встречи с {day(p.period.from)} по {day(p.period.to)}: будет отсоединено ссылок — <b>{p.count}</b>.</p>
        <table className="table"><tbody>{Object.entries(p.by_kind).map(([k, n]) => <tr key={k}><td>{k}</td><td>{n}</td></tr>)}</tbody></table>
        {!!p.states.missing && <p className="small muted">Из них сверка уже отмечала отсутствующими: {p.states.missing}.</p>}
      </>) : <p>Отсоединять нечего: ссылок на это хранилище не осталось.</p>}
      {Object.keys(p.skipped).length > 0 && <p className="small muted">Не трогаются: {reasons(p.skipped)}.</p>}
      {p.archived > 0 && <p className="small muted">Уже в архиве: {p.archived}.</p>}
      {p.count > 0 && <label className="check"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />
        Хранилище выведено из работы окончательно</label>}
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="row">
        {p.count > 0 && <button className="btn danger" disabled={!sure || busy} onClick={() => void apply()}>{busy ? "Выполняется…" : `Отсоединить ${p.count}`}</button>}
        <button className="btn ghost" onClick={onClose} disabled={busy}>{p.count > 0 ? "Отмена" : "Закрыть"}</button>
      </div>
    </Modal>
  );
}
