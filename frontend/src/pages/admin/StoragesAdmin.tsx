import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, type ApiError, type StorageProfile, type TestResult } from "../../api";
import StorageMigrationAdmin from "./StorageMigrationAdmin";
import StorageTransferAdmin from "./StorageTransferAdmin";
import { useFocusOnMount } from "../../useInitialFocus";
import InfoTip from "../../components/InfoTip";

interface Form {
  id?: string; name: string; kind: "local" | "smb"; local_path: string; smb_path: string;
  smb_domain: string; smb_username: string; secret: string; secret_set: boolean; external_volume: boolean; host_path: string;
}

const empty: Form = { name: "", kind: "smb", local_path: "/data/exports", smb_path: "", smb_domain: "", smb_username: "", secret: "", secret_set: false, external_volume: false, host_path: "" };

const toForm = (p: StorageProfile): Form => ({
  id: p.id, name: p.name, kind: p.kind, local_path: p.config.local_path ?? "/data/exports", smb_path: p.kind === "smb" ? p.address : "",
  smb_domain: p.config.smb_domain ?? "", smb_username: p.config.smb_username ?? "", secret: "", secret_set: p.secret_set, external_volume: !!p.external_volume, host_path: p.host_path ?? "",
});

const SMB_PATH_EXAMPLE = String.raw`\\files.corp.local\Docs\Отдел\Переговорка`;
const STORAGE_HELP = "https://github.com/calleograph/peregovorka/wiki/Решение-проблем-файловых-хранилищ";

const FOLDER_HELP: [string, string][] = [
  ["Audio", "аудиозаписи"], ["Video", "видеозаписи (MP4)"], ["Transcripts", "стенограммы"], ["Protocols", "протоколы и резюме"], ["Chat", "переписка и вложения чата"], ["Boards", "схемы доски"], ["Logs", "журнал событий"],
];

/**
 * Хранилища создаются один раз: «Файловый сервер №1 → SMB → \\сервер\ресурс → учётная запись». Функции (аудио- и видеозаписи, протоколы, вложения чата, журнал)
 * потом лишь выбирают хранилище в своих разделах — адрес и пароль второй раз вводить не нужно. Подпапки внутри создаются автоматически.
 */
export default function StoragesAdmin({ onOpen }: { onOpen?: (id: string) => void }) {
  const focusOnMount = useFocusOnMount();
  const [items, setItems] = useState<StorageProfile[]>([]);
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [tests, setTests] = useState<Partial<Record<string, (TestResult & { received?: boolean }) | "run">>>({});

  const load = useCallback(() => api.admin.storages().then((r) => setItems(r.items)).catch((e) => setError((e as ApiError).message)), []);
  useEffect(() => { void load(); }, [load]);

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => (f ? { ...f, [k]: v } : f));

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!form) return;
    setError(""); setNote("");
    if (!form.name.trim()) { setError("Укажите название хранилища, например «Файловый сервер №1»."); return; }
    if (form.kind === "smb" && !form.smb_path.trim()) {
      setError("Вставьте адрес сетевой папки целиком, включая имя общего ресурса.");
      return;
    }
    const config: Record<string, string | boolean> = form.kind === "local" ? { local_path: form.local_path, external_volume: form.external_volume, host_path: form.external_volume ? form.host_path.trim() : "" } : {
      smb_path: form.smb_path.trim(), smb_domain: form.smb_domain.trim(), smb_username: form.smb_username.trim() };
    const { id } = form;
    setBusy(true);
    try {
      if (id) {
        await api.admin.updateStorage(id, { name: form.name.trim(), config, ...(form.secret !== "" ? { secret: form.secret } : {}) });
        setTests((current) => ({ ...current, [id]: undefined }));
      } else {
        await api.admin.createStorage({ name: form.name.trim(), kind: form.kind, config, ...(form.secret ? { secret: form.secret } : {}) });
      }
      setForm(null); setNote("Сохранено. Нажмите «Проверить» — приложение попробует записать файл и создать подпапки."); await load();
    } catch (err) { setError((err as ApiError).message); }
    setBusy(false);
  };

  const test = async (p: StorageProfile) => {
    setTests((t) => ({ ...t, [p.id]: "run" }));
    try { const r = await api.admin.testStorage(p.id); setTests((t) => ({ ...t, [p.id]: { ...r, received: true } })); }
    catch (e) { setTests((t) => ({ ...t, [p.id]: { ok: false, message: (e as ApiError).message, ms: 0 } })); }
  };

  const remove = async (p: StorageProfile) => {
    if (!window.confirm(`Удалить хранилище «${p.name}»? Файлы на самом ресурсе не удаляются.`)) return;
    setError(""); setNote("");
    try { await api.admin.deleteStorage(p.id); await load(); } catch (e) { setError((e as ApiError).message); }
  };

  return (
    <section>
      <div className="row"><h2>Файловые хранилища</h2><div className="spacer" />
        {!form && <button className="btn primary" onClick={() => { setForm({ ...empty }); setError(""); setNote(""); }}>＋ Добавить хранилище</button>}</div>
      <p className="muted">Адрес и учётная запись вводятся здесь один раз. Записи, протоколы, вложения чата и журнал только выбирают хранилище в своих разделах. Внутри автоматически создаются подпапки:{" "}
        {FOLDER_HELP.map(([f, d], i) => <span key={f}>{i ? ", " : ""}<code>{f}/</code> — {d}</span>)}.</p>
      {note && <div className="alert ok" role="status">{note}</div>}
      {error && <div className="alert error" role="alert">{error}</div>}

      {form && (
        <form ref={focusOnMount} className="card form" onSubmit={save} noValidate>
          <h3 style={{ margin: 0 }}>{form.id ? `Изменение хранилища «${form.name}»` : "Новое хранилище"}</h3>
          <label>Название<input value={form.name} onChange={(e) => set("name", e.target.value)} placeholder="Файловый сервер №1" maxLength={120} />
            <span className="example">Пример: <code>Файловый сервер №1</code></span></label>
          <label><span className="field-title">Тип<InfoTip>Приложение подключается к SMB само — монтировать ресурс в систему не нужно. Тип после создания не меняется.</InfoTip></span><select value={form.kind} disabled={!!form.id} onChange={(e) => set("kind", e.target.value as "local" | "smb")}>
              <option value="smb">Сетевой ресурс SMB (общая папка Windows / NAS)</option>
              <option value="local">Локальный каталог на сервере приложения</option>
            </select>
            </label>
          {form.kind === "local" && !form.external_volume ? (
            <label><span className="field-title">Каталог внутри контейнера<InfoTip>Абсолютный путь внутри контейнера приложения (лежит в разделе DATA_ROOT на сервере). Не путь Windows.</InfoTip></span><input value={form.local_path} onChange={(e) => set("local_path", e.target.value)} placeholder="/data/exports" />
              </label>
          ) : null}
          {form.kind === "local" && form.external_volume ? (
            <label><span className="field-title">Путь на сервере<InfoTip>Каталог на самом сервере, куда системный администратор уже смонтировал ресурс или диск. Приложение проверит его и подключит само: редактировать Docker и .env не нужно. Разрешены каталоги внутри /mnt, /media и /srv; другие корни задаются на сервере в .env (VOLUME_ALLOWED_ROOTS).</InfoTip></span>
              <input value={form.host_path} onChange={(e) => set("host_path", e.target.value)} placeholder="/mnt/qnap-nfs" spellCheck={false} />
              <span className="example">Пример: <code>/mnt/qnap-nfs</code></span></label>
          ) : null}
          {form.kind === "local" ? (
            <label className="check"><input type="checkbox" checked={form.external_volume} onChange={(e) => set("external_volume", e.target.checked)} />
              <span className="check-body">Внешний том: смонтированная сетевая папка или диск<InfoTip>Включает защиту: кнопка «Проверить» ставит на том метку и запоминает, что он смонтирован, — если том отключится, запись, выгрузка и перенос в него остановятся, а не заполнят системный диск. Для переноса записей в папку отметка обязательна; обычная папка на диске сервера работает без неё.</InfoTip></span></label>
          ) : (
            <fieldset className="group"><legend>Сетевой ресурс SMB</legend>
              <label><span id="smb-path-label">Адрес сетевой папки</span>
                <input value={form.smb_path} onChange={(e) => set("smb_path", e.target.value)} aria-labelledby="smb-path-label" aria-describedby="smb-path-help"
                  required autoComplete="off" autoCapitalize="none" spellCheck={false} />
                <span id="smb-path-help" className="muted small">
                  Вставьте полный путь, например <code className="storage-path-example">{SMB_PATH_EXAMPLE}</code>. Можно использовать адрес с <code>smb://</code>.
                </span>
              </label>
              <div className="cols">
                <label>Домен <span className="muted small">(необязательно)</span><input value={form.smb_domain} onChange={(e) => set("smb_domain", e.target.value)} placeholder="CORP" /></label>
                <label>Учётная запись с правом записи<input value={form.smb_username} onChange={(e) => set("smb_username", e.target.value)} placeholder="svc-peregovorka" autoComplete="off" /></label>
              </div>
              <label><span className="field-title">Пароль учётной записи<InfoTip>Хранится в зашифрованном виде и после сохранения не показывается.</InfoTip></span>{form.id && <span className="muted small">— {form.secret_set ? "задан (пусто — не менять)" : "не задан"}</span>}
                <input type="password" value={form.secret} onChange={(e) => set("secret", e.target.value)} autoComplete="new-password" placeholder={form.secret_set ? "••••••••" : ""} />
                </label>
            </fieldset>
          )}
          <div className="row form-actions"><button className="btn primary" disabled={busy}>{busy ? "Сохранение…" : "Сохранить"}</button><button type="button" className="btn ghost" onClick={() => setForm(null)}>Отмена</button></div>
        </form>
      )}

      {!items.length && !form && <div className="card"><p className="muted">Хранилищ пока нет. Добавьте файловый сервер — после этого его можно выбрать для записей, протоколов и вложений чата.</p></div>}
      <div className="table-scroll">{items.length > 0 && (
        <table className="table">
          <thead><tr><th>Название</th><th>Адрес</th><th>Используется для</th><th /></tr></thead>
          <tbody>
            {items.map((p) => {
              const status = tests[p.id];
              const result = status === "run" ? undefined : status;
              return (
                <tr key={p.id}>
                  <td><div>{p.name}<div className="muted small">{p.kind === "smb" ? `SMB${p.config.smb_username ? ` · ${p.config.smb_domain ? `${p.config.smb_domain}\\` : ""}${p.config.smb_username}` : ""}` : "локальный каталог"}</div></div></td>
                  <td className="small"><div><code>{p.address}</code>{p.volume && <div className="small">
                    {p.volume.state === "attached" ? <span className="badge ok">подключён{p.volume.free != null ? `, свободно ${Math.round(p.volume.free / 1024 ** 3)} ГБ` : ""}</span>
                      : p.volume.state === "unreachable" ? <span className="badge warn">не отвечает: запись остановлена</span> : <span className="badge warn">не подключён: запись остановлена</span>}</div>}</div></td>
                  <td className="small"><div>
                    {p.used_by.length ? p.used_by.join(", ") : <span className="muted">пока никем</span>}
                    <div className={result?.ok ? "ok-text" : "err"} aria-label={`Результат проверки «${p.name}»`} role="status">{result?.message}</div>
                    {result && !result.ok && <div className="row">
                      <a href={STORAGE_HELP} target="_blank" rel="noopener noreferrer">Как устранить ошибку</a>
                      {onOpen && result.received && <button type="button" className="btn ghost mini" onClick={() => onOpen("journal")}>Журнал событий</button>}
                    </div>}
                  </div></td>
                  <td className="actions">
                    <button className="btn ghost" disabled={status === "run" || form?.id === p.id} onClick={() => void test(p)} title="Пробная запись и создание подпапок">{status === "run" ? "Проверка…" : "Проверить"}</button>
                    <button className="btn ghost" disabled={status === "run"} onClick={() => { setForm(toForm(p)); setError(""); setNote(""); }}>Изменить</button>
                    <button className="btn ghost danger" onClick={() => void remove(p)}>Удалить</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}</div>
      {onOpen && items.length > 0 && <p className="muted small">Выбрать хранилище: «Хранилище документов встреч», «Хранилище аудиозаписей», «Видеозапись», «Хранилище вложений чата», «Хранение журнала».</p>}
      {items.length > 0 && <StorageMigrationAdmin profiles={items} />}
      {items.length > 0 && <StorageTransferAdmin />}
    </section>
  );
}
