import type { DockerDiagnostics, DockerMaintenanceOp, UpdaterState } from "../../api";
import { bytes, fmt } from "../../util";

const DISKS = { data: "Данные Переговорки", docker: "Хранилище Docker", containerd: "Хранилище containerd" };
const STATES: Record<string, string> = { active: "работает", inactive: "остановлена", failed: "сбой", activating: "запускается", deactivating: "останавливается" };
const OPERATIONS = { diagnose: "проверка Docker и диска", prune: "очистка кеша сборки", recover: "перезапуск Docker и containerd" };

export default function DockerMaintenanceCard({ data, updater, diagnosing, busy, supported, helperAvailable, privileged, restartReason, onAction }: {
  data: DockerDiagnostics | null; busy: boolean; supported: boolean; helperAvailable: boolean; privileged: boolean;
  updater?: UpdaterState; restartReason: string | null; diagnosing: boolean; onAction: (op: DockerMaintenanceOp) => void;
}) {
  const enabled = supported && helperAvailable && !busy;
  const completed = !busy && updater?.action === "docker" && updater.docker_op && updater.finished_at
    ? { action: OPERATIONS[updater.docker_op], at: updater.finished_at, ok: updater.result === "ok" } : null;
  return (
    <section className="card">
      <h3>Docker и свободное место</h3>
      {data ? <>
        {Number.isFinite(data.checked_at) && <p className="muted small">Проверено {fmt(new Date(data.checked_at * 1000).toISOString())}</p>}
        <p>
          <strong>Docker отвечает:</strong> {data.docker_available ? "да" : "нет"}.{" "}
          <strong>Служба Docker:</strong> {STATES[data.docker_state] ?? "нет данных"}.{" "}
          <strong>Служба containerd:</strong> {STATES[data.containerd_state] ?? "нет данных"}.
        </p>
        <div className="table-wrap">
          <table className="table" aria-label="Свободное место на диске">
            <thead><tr><th scope="col">Хранилище</th><th scope="col">Свободно</th><th scope="col">Нужно для обновления</th></tr></thead>
            <tbody>{(data.filesystems ?? []).map((disk) => (
              <tr key={disk.id}>
                <th scope="row"><div>{DISKS[disk.id]}{disk.path && <small className="muted" style={{ display: "block", overflowWrap: "anywhere" }}>{disk.path}</small>}</div></th>
                <td>{disk.available_bytes != null && disk.available_bytes < disk.required_bytes
                  ? <strong className="field-err">{bytes(disk.available_bytes)}</strong> : bytes(disk.available_bytes)}</td>
                <td>{disk.required_bytes > 0 ? bytes(disk.required_bytes) : "—"}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        <div className="table-wrap">
          <table className="table" aria-label="Кеш сборки">
            <thead><tr><th scope="col">Кеш сборки</th><th scope="col">Занимает</th><th scope="col">Доступно для очистки</th></tr></thead>
            <tbody>
              <tr><th scope="row">Docker</th><td>{bytes(data.build_cache?.docker_total_bytes)}</td><td>{bytes(data.build_cache?.docker_reclaimable_bytes)}</td></tr>
              <tr><th scope="row">Buildx</th><td>{bytes(data.build_cache?.buildx_total_bytes)}</td><td>{bytes(data.build_cache?.buildx_reclaimable_bytes)}</td></tr>
            </tbody>
          </table>
        </div>
        <p>
          <strong>Размер хранилища containerd:</strong> {bytes(data.containerd_bytes)}.{" "}
          <strong>Временные точки монтирования containerd:</strong> {data.mount_candidates ?? "нет данных"}.{" "}
          <strong>Контейнеры вне проекта:</strong> {data.other_containers_count ?? "нет данных"}.
        </p>
      </> : <p>Проверьте свободное место и сколько кеша Docker может очистить.</p>}
      {helperAvailable && !supported && <p>Обновите помощник на сервере командой <code>sudo ./scripts/updater.sh install --yes</code>.</p>}
      {restartReason && <p>{restartReason}</p>}
      {diagnosing && <p role="status">Помощник проверяет Docker и свободное место.</p>}
      {completed && <p role="status">Последнее действие — {completed.action}. {completed.ok ? "Завершилось успешно." : updater?.docker_op === "diagnose" ? "Помощник не смог сохранить результаты проверки." : "Не удалось выполнить. Причина в журнале последнего запуска ниже."} {fmt(new Date(completed.at * 1000).toISOString())}</p>}
      <div className="row">
        <button className="btn" disabled={!enabled} onClick={() => onAction("diagnose")}>Проверить Docker и диск</button>
        <button className="btn" disabled={!enabled || !privileged || !data?.cache_cleanup_available} onClick={() => onAction("prune")}>Очистить кеш сборки</button>
        <button className="btn danger" disabled={!enabled || !privileged || !data?.docker_available || !!restartReason} onClick={() => onAction("recover")}>Перезапустить Docker и containerd</button>
      </div>
      <p className="small"><a href="https://github.com/calleograph/peregovorka/wiki/Решение-проблем-обновления#мало-места-на-диске"
        target="_blank" rel="noopener noreferrer">Почему Docker может не освободить место</a></p>
    </section>
  );
}
