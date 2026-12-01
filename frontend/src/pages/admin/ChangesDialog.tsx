import { useEffect, useState } from "react";
import { api, type ApiError, type UpdateChanges } from "../../api";
import { Modal } from "../../components/Dialogs";
import { Markdown, MarkdownInline } from "../../components/Markdown";

const ALERT_TITLE: Record<string, string> = {
  db: "Схема базы данных", port: "Сетевые порты", restart: "Перезапуск LiveKit", manual: "Ручное действие", download: "Загрузка при обновлении", breaking: "Убирается прежнее поведение",
  config: "Конфигурация",
};

/** Сначала условия обновления, затем описание каждого выпуска. */
export function ChangesView({ data, notes }: { data: UpdateChanges; notes?: string }) {
  const hasImportant = data.important.length > 0 || data.facts.length > 0;
  const source = notes || data.notes;
  return (
    <div className="changes">
      {hasImportant && (
        <div className="alert error" role="alert" style={{ marginBottom: 10 }}>
          <b>Обратите внимание перед обновлением</b>
          <ul style={{ margin: "4px 0 0", paddingLeft: 20 }}>
            {data.facts.map((f) => <li key={f.text}><b>{ALERT_TITLE[f.kind] ?? f.kind}:</b> {f.text}</li>)}
            {data.important.map((x, i) => (
              <li key={i}><b>{x.kinds.map((k) => ALERT_TITLE[k] ?? k).join(", ")}</b> · {x.version}: <MarkdownInline source={x.text} /></li>
            ))}
          </ul>
        </div>
      )}
      {source ? <div className="changelog"><Markdown source={source} /></div>
        : data.empty ? <p className="muted">Описания изменений для этого перехода нет.</p>
        : data.versions.map((version) => (
          <section key={version}>
            <h3>Версия {version}</h3>
            {data.groups.map((group) => {
              const items = group.items.filter((item) => item.version === version);
              return items.length > 0 && <section key={group.id}>
                <h4>{group.title}</h4>
                <ul>{items.map((item, i) => <li key={i}><MarkdownInline source={item.text} /></li>)}</ul>
              </section>;
            })}
          </section>
        ))}
    </div>
  );
}

/** Окно «Что нового»: текущие изменения (передаются готовыми) либо сохранённые для перехода версий из истории. */
export default function ChangesDialog({ data, notes, from, to, onClose, footer }: { data?: UpdateChanges | null; notes?: string; from?: string; to?: string; onClose: () => void; footer?: React.ReactNode }) {
  const [saved, setSaved] = useState<UpdateChanges | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (data || !from || !to) return;
    void api.admin.updateChanges(from, to).then(setSaved).catch((e) => setErr((e as ApiError).message));
  }, [data, from, to]);
  const d = data ?? saved;
  return (
    <Modal title={data ? "Что нового в обновлении" : `Что изменилось: ${from} → ${to}`} onClose={onClose} wide>
      {err && <div className="alert info">{err}</div>}
      {!d && !err && <div className="muted">Загрузка…</div>}
      {d && <ChangesView data={d} notes={notes} />}
      <div className="row" style={{ marginTop: 10 }}>{footer}<button className="btn ghost" onClick={onClose}>Закрыть</button></div>
    </Modal>
  );
}
