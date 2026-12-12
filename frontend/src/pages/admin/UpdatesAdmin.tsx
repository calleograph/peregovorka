import Lead from "../../components/Lead";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type ApiError, type DockerMaintenanceOp, type UpdateAttempt, type UpdateReport, type UpdatesOverview } from "../../api";
import { ConfirmDialog } from "../../components/Dialogs";
import { Markdown } from "../../components/Markdown";
import { downloadText, fmt, shortCommit, versionLabel } from "../../util";
import AutoUpdatePanel from "./AutoUpdatePanel";
import ChangesDialog from "./ChangesDialog";
import ComponentsTable from "./ComponentsTable";
import DockerMaintenanceCard from "./DockerMaintenanceCard";
import { HelperAlert, HelperBadge } from "./HelperStatus";
import RepairsPanel from "./RepairsPanel";
import InfoTip from "../../components/InfoTip";

const MAX_LOG = 600_000;

/** Единый отчёт последнего обновления: итог, этап и причина, что сделано автоматически, сборка по компонентам, сервисы, что делать дальше. */
function UpdateReportCard({ r, open }: { r: UpdateReport; open: boolean }) {
  const list = (title: string, items: string[]) => items.length > 0 && <><div className="l">{title}</div><ul className="small">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></>;
  return (
    <details className="card upd-report" open={open}>
      <summary><b>Отчёт о последнем обновлении:</b> {r.ok ? <span className="badge ok">успешно</span> : <span className="badge warn">{r.result}</span>}{r.target && <span className="muted small"> · целевая версия {r.target}</span>}</summary>
      {r.cause && <p><b>Причина:</b> {r.cause}{r.stage && <span className="muted"> (этап «{r.stage}»)</span>}</p>}
      {r.advice && <p><b>Что сделать:</b> {r.advice}</p>}
      {r.running && <p className="small">Работает сейчас: {r.running}{r.previous && <> · до обновления: {r.previous}</>}</p>}
      {list("Автоматические действия", r.actions)}
      {list("Сборка компонентов", r.build)}
      {list("Источники сборки (проверка из среды сборки)", r.sources)}
      {list("Состояние сервисов", r.services)}
      <div className="row"><button className="btn mini" onClick={() => downloadText(r.text, "peregovorka-update-report.txt")}>Скачать отчёт</button>
        <span className="muted small">Пароли, ключи и токены в отчёте скрыты.</span></div>
    </details>
  );
}

function ago(sec?: number | null): string {
  if (sec == null) return "—";
  if (sec < 90) return `${sec} с назад`;
  if (sec < 5400) return `${Math.round(sec / 60)} мин назад`;
  return `${Math.round(sec / 3600)} ч назад`;
}

/**
 * Обновление проекта из веб-интерфейса. Сам backend ничего не обновляет: запрос передаётся исполнителю на сервере (scripts/updater.sh),
 * который запускает штатный scripts/update.sh. Ход обновления (этапы, сборка образов, миграции, проверки) показывается построчно в окне;
 * окно переживает перезапуск самого сервиса — журнал читается с диска, соединение восстанавливается автоматически.
 */
export default function UpdatesAdmin({ onOpen }: { onOpen?: (page: string) => void } = {}) {
  const [ov, setOv] = useState<UpdatesOverview | null>(null);
  const [err, setErr] = useState("");
  const [log, setLog] = useState("");
  const [lost, setLost] = useState(false);
  const [force, setForce] = useState(false);
  const [pull, setPull] = useState(false);
  const [allowDockerRecovery, setAllowDockerRecovery] = useState(false);
  const [dockerConfirm, setDockerConfirm] = useState<"prune" | "recover" | null>(null);
  const [dockerRequest, setDockerRequest] = useState<{ id: string; op: DockerMaintenanceOp } | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [changesOpen, setChangesOpen] = useState(false);
  const [histChanges, setHistChanges] = useState<{ from: string; to: string } | null>(null);
  const [busy, setBusy] = useState("");
  const [ranHere, setRanHere] = useState(false);   // обновление запускали из этого окна: показываем его ход и после завершения
  const [follow, setFollow] = useState(true);
  const offset = useRef(0);
  const term = useRef<HTMLPreElement>(null);
  const watchUntil = useRef(0);   // после запуска опрашиваем часто, даже пока исполнитель не успел сменить состояние

  const loadOverview = useCallback(async () => {
    try { setOv(await api.admin.updates()); setErr(""); setLost(false); } catch (e) { const ae = e as ApiError; if (ae.status === 0 || ae.status >= 500) setLost(true); else setErr(ae.message); }
  }, []);

  const pollLog = useCallback(async () => {
    try {
      const r = await api.admin.updatesLog(offset.current);
      setLost(false);
      if (r.reset) setLog("");
      offset.current = r.offset;
      if (r.text) setLog((l) => (l + r.text).slice(-MAX_LOG));
    } catch (e) { const ae = e as ApiError; if (ae.status === 0 || ae.status >= 500) setLost(true); }
  }, []);

  useEffect(() => { void loadOverview(); void pollLog(); }, [loadOverview, pollLog]);
  const u = ov?.updater, rem = ov?.remote;
  const waitingForDocker = !!dockerRequest && u?.request_id !== dockerRequest.id && Date.now() < watchUntil.current;
  const isDocker = u?.action === "docker" || waitingForDocker;
  const isDockerDiagnosis = isDocker && (waitingForDocker ? dockerRequest?.op : u?.docker_op) === "diagnose";
  const running = u?.state === "updating" || u?.state === "repairing" || u?.state === "maintaining_docker"
    || u?.request_pending || waitingForDocker || (!dockerRequest && Date.now() < watchUntil.current);
  useEffect(() => {
    const t = window.setInterval(() => { void pollLog(); void loadOverview(); }, running ? 1500 : 8000);
    return () => window.clearInterval(t);
  }, [running, pollLog, loadOverview]);
  useEffect(() => { if (follow && term.current) term.current.scrollTop = term.current.scrollHeight; }, [log, follow]);

  const act = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(what); setErr("");
    try { await fn(); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(""); }
  };
  const check = () => act("check", async () => { await api.admin.updatesCheck(); setDockerRequest(null); watchUntil.current = Date.now() + 15000; await loadOverview(); });
  const start = async () => {
    await api.admin.updatesRun({ confirm: true, force_build: force, pull, allow_docker_recovery: allowDockerRecovery });
    setAllowDockerRecovery(false);
    setDockerRequest(null);
    watchUntil.current = Date.now() + 60000;
    setRanHere(true);
    offset.current = 0; setLog(""); setFollow(true);
    await loadOverview();
  };
  const startDocker = async (op: DockerMaintenanceOp) => {
    const request = await api.admin.updatesDocker({ op, confirm: op === "diagnose" ? undefined : true });
    watchUntil.current = Date.now() + 60000;
    setDockerRequest({ id: request.request_id, op });
    if (op !== "diagnose") {
      setRanHere(true);
      offset.current = 0; setLog(""); setFollow(true);
    }
    await loadOverview();
  };
  const selectDocker = (op: DockerMaintenanceOp) => {
    if (op === "diagnose") void act("docker", () => startDocker(op));
    else setDockerConfirm(op);
  };

  const dockerSupported = u?.docker_recovery_supported === true;
  const restartReason = ov && ov.active_meetings > 0
    ? "Дождитесь завершения всех встреч, чтобы перезапустить Docker."
    : ov?.docker?.restart_blocked_reason || null;
  const canAllowDockerRecovery = dockerSupported && !!ov?.helper.privileged && !restartReason && ov?.active_meetings === 0;
  useEffect(() => { if (!canAllowDockerRecovery) setAllowDockerRecovery(false); }, [canAllowDockerRecovery]);
  const unknownBuild = !!ov && (!ov.installed.commit || ov.installed.commit === "unknown");
  const pct = u?.step_total ? Math.min(100, Math.round(((u.step_no ?? 0) / u.step_total) * 100)) : 0;
  const isRepair = u?.action === "repair";
  const oc = ov?.outcome ?? null;
  // Итоги раздельно: сбой проверки интеграций (LDAP и т. п.) — не «обновление завершено с ошибкой»: версия установлена, сервисы работают
  const finishedOk = !waitingForDocker && u?.state === "idle" && u?.result === "ok";
  const finishedBad = !waitingForDocker && u?.state === "idle" && u?.result === "failed";
  const integFail = finishedOk && !isRepair && oc?.integrations === "fail";
  const healthFail = finishedBad && !isRepair && oc?.update === "ok" && oc?.health === "fail";
  const st = (v?: string) => (v === "ok" ? <span className="badge ok">успешно</span> : v === "fail" || v === "failed" ? <span className="badge warn">ошибка</span> : v === "skipped" ? <span className="badge">пропущено</span> : <span className="badge">нет данных</span>);
  const behind = rem?.behind ?? 0;
  const releaseNotes = rem?.changelog?.trim() ?? "";
  const [latestNotes, olderNotes] = releaseNotes.split(/\n(?=## \d+\.\d+\.\d+(?:\s|$))/, 2);
  const previewNotes = latestNotes.replace(/^## \d+\.\d+\.\d+[^\S\n]*(?:\n+|$)/, "").trim();
  const hasImportant = !!ov?.changes && (ov.changes.important.length > 0 || ov.changes.facts.length > 0);

  return (
    <section className="updates">
      <div className="row"><h2>Обновления</h2><div className="spacer" />
        <button className="btn" onClick={check} disabled={!!busy || !u?.available}>{busy === "check" ? "Проверка…" : "Проверить сейчас"}</button></div>
      <Lead summary="Установленная версия, опубликованные выпуски и обновление одной кнопкой.">Здесь видно, какая редакция проекта установлена на сервере и что опубликовано на GitHub, и можно обновиться одной кнопкой. Обновление выполняет тот же скрипт, что и в командной строке
        (<code>scripts/update.sh</code>): резервная копия базы и настроек, сборка, миграции, перезапуск, проверки. Данные, модели и настройки не удаляются.</Lead>
      {err && <div className="alert error" role="alert">{err}</div>}
      {lost && <div className="alert info" role="status">{isDocker
        ? "Связь с сервером прервана. Во время перезапуска Docker это ожидаемо. Страница попытается подключиться снова."
        : "Связь с сервером прервана — вероятно, он перезапускается при обновлении. Окно переподключится само; обновление продолжается на сервере."}</div>}

      <div className="card upd-project">
        <div className="upd-versions">
          <div><div className="l">Установлено на сервере</div><div className="v small-v">{ov ? versionLabel(ov.installed.version, ov.installed.commit) : "—"}</div>
            {ov?.last_success && <div className="l">последнее успешное обновление: {fmt(new Date(ov.last_success.at * 1000).toISOString())} · {attemptRoute(ov.last_success)} · {ov.last_success.source === "web" ? "из веб-интерфейса" : "из терминала"}</div>}
            <div className="l">{unknownBuild ? <span className="badge warn" title="Образ собран без данных Git — вероятно, вручную командой docker compose build">собран вне штатного обновления</span> : ov?.installed.built_at && ov.installed.built_at !== "unknown" ? `сборка ${ov.installed.built_at}` : ""}</div></div>
          <div><div className="l">Опубликовано на GitHub</div><div className="v small-v">{rem?.ok ? (rem.remote_version ? versionLabel(rem.remote_version, rem.remote) : shortCommit(rem.remote)) : "—"}</div>
            <div className="l">{rem ? `проверено ${ago(rem.age_s)}` : "проверка ещё не выполнялась"}</div></div>
          <div><div className="l">Помощник обновлений</div>
            <div className="v small-v"><HelperBadge h={ov?.helper} /></div>
            <div className="l">{u?.heartbeat_age_s != null ? `пульс ${ago(u.heartbeat_age_s)}` : "нет данных"}</div></div>
        </div>

        {unknownBuild && (
          <div className="alert error unknown-build" role="alert">
            <b>Установленный образ собран вне штатного обновления</b> (commit «unknown»): обычно это следствие ручной команды <code>docker compose build</code>, которая не передаёт версию и commit.
            Работа системы это не нарушает, но проверка версий и отладка затруднены. <b>Рекомендация:</b> выполните обновление с опцией «Полная пересборка всех образов» (или на сервере <code>./scripts/rebuild.sh</code>).
            <div className="row" style={{ marginTop: 6 }}>{!force && <button className="btn mini primary" onClick={() => setForce(true)}>Отметить полную пересборку</button>}{force && <span className="badge ok">полная пересборка отмечена</span>}</div>
          </div>
        )}
        {ov && <HelperAlert h={ov.helper} onReload={loadOverview} />}
        {rem && !rem.ok && <div className="alert error">Не удалось проверить GitHub: {rem.error || "нет данных"}. Возможно, у сервера нет выхода в интернет — тогда обновляйте на сервере командой <code>./scripts/update.sh --env ...</code> из заранее полученного репозитория.</div>}
        {ov && !ov.deploy.consistent && (
          <div className="alert error" role="alert"><b>Обновление установлено не полностью:</b> {ov.deploy.problems.join("; ")}. Так бывает после прерванного обновления.
            Нажмите «Обновить проект» — обновление доведёт установку до кода на сервере (сборка недостающих образов, резервная копия и миграции, перезапуск, проверка).</div>
        )}
        {rem?.ok && behind === 0 && ov?.deploy.consistent && <div className="alert ok">Установлена актуальная редакция проекта{ov ? ` (версия ${ov.installed.version})` : ""}.</div>}
        {rem?.ok && behind > 0 && (
          <div className="upd-available">
            <section className="alert upd-release" aria-labelledby="available-update-title">
              <h3 id="available-update-title" className="upd-available-title">Доступно обновление{rem.remote_version && ov && rem.remote_version !== ov.installed.version ? ` до версии ${rem.remote_version}` : ""}</h3>
              {previewNotes ? <div className="changelog"><Markdown source={previewNotes} /></div>
                : <p>Описание для этого обновления отсутствует. <a href="https://github.com/calleograph/peregovorka/releases" target="_blank" rel="noopener noreferrer">Описания выпусков на GitHub</a></p>}
              {ov?.changes && (olderNotes || hasImportant) && (
                <button className="btn mini" onClick={() => setChangesOpen(true)}>
                  {hasImportant ? "Что учесть перед обновлением" : "Все изменения по версиям"}
                </button>
              )}
            </section>
            <div className="row chips-info">
              {rem.migrations_changed > 0 && <span className="badge warn" title="Будет создана резервная копия базы, миграции применятся автоматически">изменения схемы БД: {rem.migrations_changed}</span>}
              {rem.env_example_changed && <span className="badge" title="Новые безопасные параметры дописываются в .env автоматически; остальные показываются списком">есть новые параметры .env</span>}
              {rem.local_changes > 0 && <span className="badge warn" title="Перед обновлением они будут сохранены в каталог резервных копий (патч, новые файлы, инструкция возврата), затем обновление продолжится">локальные изменения на сервере: {rem.local_changes}</span>}
              {!rem.ff_possible && <span className="badge warn" title="Локальные коммиты будут сохранены, затем установится версия из репозитория">история на сервере расходится с репозиторием</span>}
            </div>
            {(rem.local_changes > 0 || !rem.ff_possible) && <div className="alert">На сервере изменены файлы проекта{!rem.ff_possible ? " или есть свои коммиты" : ""}. Обновление сохранит их в каталог резервных копий (<code>local-changes-…</code>, с инструкцией возврата) и продолжится — ничего не удаляется. Настройки (.env) и данные не затрагиваются.</div>}
          </div>
        )}

        <fieldset className="group"><legend>Дополнительные параметры (необязательно)</legend>
          <p className="opts-lead"><b>Для обычного обновления дополнительных параметров не требуется.</b> Проект пересоберёт образы, у которых изменился код.</p>
          <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
            <span className="check-body">Полная пересборка всех образов (обычно не требуется)
              <InfoTip>Образы собираются заново из <b>проверенного комплекта зависимостей этого релиза</b> (точные версии и digest базовых образов закреплены в проекте). Это воспроизведение релиза, а не поиск новых версий:
                новые версии компонентов приходят вместе с релизом после проверки совместимости. Включайте после ручной сборки образов, если у установленного образа «commit unknown» или он помечен «собран вне штатного обновления»,
                при проблемах с кэшем сборки или сомнениях в содержимом образов, а также если в «Версиях компонентов» у компонента статус «Требуется проверка». Занимает намного дольше — десятки минут из-за ASR (PyTorch и GigaAM).</InfoTip></span></label>
          <label className="check"><input type="checkbox" checked={pull} onChange={(e) => setPull(e.target.checked)} />
            <span className="check-body">Заново скачать базовые образы (необязательно)
              <InfoTip>Базовые образы закреплены по digest в проекте, поэтому обычно скачивать заново нечего: исправления безопасности образов приходят с релизом (ревизия версий). Опция нужна, если образ на сервере повреждён или удалён.
                Обновление проекта работает и без этого.</InfoTip></span></label>
          <label className="check"><input type="checkbox" checked={allowDockerRecovery} disabled={!canAllowDockerRecovery || running} onChange={(e) => setAllowDockerRecovery(e.target.checked)} />
            <span className="check-body">Разрешить перезапуск Docker при нехватке места
              <InfoTip>Разрешение действует на один запуск обновления. Если очистка кеша не обеспечит нужного места, помощник проверит встречи и другие контейнеры, затем сможет один раз перезапустить Docker и containerd. На это время сервис станет недоступен.</InfoTip>
            </span></label>
        </fieldset>
        <div className="alert">
          <b>Что произойдёт.</b> Сервис перезапустится на время от 1–2 минут (дольше при пересборке): <b>идущие звонки прервутся</b>, участники переподключатся сами. Поэтому обновляйтесь вне встреч.
          Перед миграциями делается резервная копия базы; если что-то пойдёт не так, обновление остановится с понятным сообщением, а откат — <code>./scripts/rollback.sh</code> (откат кода не откатывает базу — скрипт предупредит). Если есть сомнения — выполните обновление на сервере вручную.
        </div>
        {(ov?.active_meetings ?? 0) > 0 && <div className="alert error">Сейчас идут встречи: {ov?.active_meetings}. Обновление их прервёт.</div>}
        <div className="row">
          <button className="btn primary" disabled={!ov?.can_update || !!busy} onClick={() => setConfirm(true)}
                  title={ov?.can_update ? "Запустить обновление на сервере" : ov?.reasons.join(" ")}>Обновить проект</button>
          {behind === 0 && rem?.ok && ov?.can_update && <span className="muted small">{ov.deploy.consistent ? "Новых изменений нет; обновление пересоберёт и проверит текущую редакцию." : "Новых изменений нет; обновление завершит развёртывание текущей редакции."}</span>}
          {!ov?.can_update && ov?.reasons.map((r) => <span key={r} className="muted small">{r}</span>)}
        </div>
      </div>

      {ov?.backups && <BackupSummary data={ov.backups} />}

      <DockerMaintenanceCard data={ov?.docker ?? null} updater={u} busy={running || !!busy} supported={dockerSupported}
        helperAvailable={!!u?.available} privileged={!!ov?.helper.privileged} restartReason={restartReason}
        diagnosing={isDockerDiagnosis && running} onAction={selectDocker} />

      <RepairsPanel onOpen={onOpen} quiet />

      {(running || ranHere) && !isDockerDiagnosis && (
        <div className="card upd-term">
          <div className="row">
            <h3 style={{ margin: 0 }}>{isDocker ? "Ход обслуживания Docker" : isRepair ? "Ход исправления" : "Ход обновления"}</h3>
            {running && <span className="badge rec">выполняется</span>}
            {finishedOk && !integFail && <span className="badge ok">завершено успешно</span>}
            {integFail && <span className="badge ok">обновление завершено</span>}
            {integFail && <span className="badge warn">окружение: нужна проверка</span>}
            {finishedBad && <span className="badge warn">{isRepair ? "исправить не удалось" : healthFail ? "установлено, проверка нашла ошибки" : "остановлено"} (код {u?.exit_code})</span>}
            {u?.by && <span className="muted small">запустил: {u.by}</span>}
            {u?.finished_at ? <span className="muted small">окончание: {fmt(new Date(u.finished_at * 1000).toISOString())}</span> : null}
            <div className="spacer" />
            <label className="check small"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> следить за концом</label>
            <button className="btn mini" disabled={!log} onClick={() => downloadText(log, `peregovorka-update-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.log`)}>Скачать журнал</button>
          </div>
          {u && (running || (u.step_no ?? 0) > 0) && (
            <div className="upd-progress" aria-label={isDocker ? "Ход обслуживания Docker" : "Ход обновления"}>
              <div className="bar"><i style={{ width: `${running ? Math.max(pct, 3) : finishedOk ? 100 : pct}%` }} /></div>
              <div className="small">{u.step_no && !waitingForDocker ? `Этап ${u.step_no} из ${u.step_total}: ${u.step_name}` : "Запуск…"}</div>
            </div>
          )}
          <pre className="term" ref={term} tabIndex={0} aria-live="off" onScroll={(e) => { const t = e.currentTarget; setFollow(t.scrollHeight - t.scrollTop - t.clientHeight < 40); }}>{log || "Ожидание вывода…"}</pre>
          {oc && !isRepair && !isDocker && !running && (
            <ul className="outcome" aria-label="Итог обновления">
              <li>Обновление программы: {st(oc.update)}</li>
              <li>Развёртывание (сервисы запущены): {st(oc.deployment)}</li>
              <li>Работоспособность (база, ASR, звонки, веб): {st(oc.health)}</li>
              <li>Внешнее окружение (каталог LDAP, публичный адрес): {oc.integrations === "fail" ? <span className="badge warn">требуют внимания{oc.integration_issues ? `: ${oc.integration_issues}` : ""}</span> : st(oc.integrations)}</li>
            </ul>
          )}
          {integFail && (
            <div className="alert info">
              <b>Версия установлена, сервисы работают.</b> Не прошла проверка внешнего окружения{oc?.integration_issues ? `: ${oc.integration_issues}` : ""} — это не ошибка обновления, но указанное нужно исправить на стороне окружения (каталог, прокси, сертификат).
              <div className="row" style={{ marginTop: 6 }}>
                {/LDAP|AD/.test(oc?.integration_issues ?? "") && <button className="btn primary" onClick={() => onOpen?.("ldap")}>Открыть диагностику LDAP</button>}
                <button className="btn" onClick={() => onOpen?.("system")}>Обзор</button></div>
              <div className="small muted">Когда причина устранена, нажмите «Проверить заново» в блоке «Найденные проблемы» — отчёт обновится сам.</div>
            </div>
          )}
          {healthFail && (
            <div className="alert error">
              <b>Версия установлена, но проверка работоспособности нашла ошибки{oc?.health_reason ? `: ${oc.health_reason}` : ""}.</b> Данные, настройки и модели не затронуты. Когда причина устранена (или была временной), нажмите «Проверить заново» в блоке «Найденные проблемы» ниже: при успехе статус обновления исправится сам, а запись о первой проверке останется в истории. Откат кода: <code>./scripts/rollback.sh</code>.
            </div>
          )}
          {finishedBad && !healthFail && !isDocker && <div className="alert error">{isRepair ? "Исправление не выполнено. Остальная система не затронута; причина — в последних строках журнала." : "Обновление остановилось."} Данные, настройки и модели не затронуты. Причина — в последних строках журнала. Исправьте её и нажмите «Обновить» снова (повтор безопасен) либо выполните <code>./scripts/update.sh</code> на сервере.</div>}
          {finishedOk && !isRepair && !isDocker && <div className="alert ok">Обновление выполнено{integFail ? "" : ": проверки пройдены"}. Обновите страницу, чтобы загрузить новую версию интерфейса.
            <button className="btn mini primary" onClick={() => window.location.reload()}>Обновить страницу</button></div>}
        </div>
      )}

      {ov?.report && <UpdateReportCard r={ov.report} open={!ov.report.ok && !running} />}

      <AutoUpdatePanel />

      <div className="card upd-history">
        <h3 style={{ margin: "0 0 6px" }}>История попыток обновления</h3>
        {!ov?.history.length && <p className="muted small">Попыток пока нет (учитываются обновления через <code>scripts/update.sh</code> — и из терминала, и из этого раздела).</p>}
        {!!ov?.history.length && (
          <div className="table-scroll"><table className="table">
            <thead><tr><th>Когда</th><th>Версия</th><th>Откуда</th><th>Результат</th></tr></thead>
            <tbody>{ov.history.map((h, i) => {
              const superseded = h.result === "failed" && ov.history.slice(0, i).some((n) => n.result === "ok");
              return (
                <tr key={`${h.at}-${i}`} className={superseded ? "muted" : undefined}>
                  <td>{fmt(new Date(h.at * 1000).toISOString())}</td>
                  <td>{attemptRoute(h)}{h.has_changes && h.from_version && h.to_version && <> <button className="btn mini ghost" onClick={() => setHistChanges({ from: h.from_version, to: h.to_version })}>что изменилось</button></>}</td>
                  <td>{h.by === "auto-update" ? <span className="badge" title="Запущено автоматическим обновлением по расписанию">автоматически</span> : h.source === "web" ? `веб-интерфейс${h.by ? ` (${h.by})` : ""}` : "терминал"}</td>
                  <td>{h.result === "ok" ? <span className="badge ok">успешно</span> : <><span className="badge warn">ошибка</span> <span className="small">{h.stage}</span>{superseded && <span className="small"> · устранено последующим успешным обновлением</span>}</>}</td>
                </tr>);
            })}</tbody>
          </table></div>
        )}
        {!running && !ranHere && log && (
          <details className="small"><summary>Журнал последнего запуска из веб-интерфейса{u?.finished_at ? ` (${fmt(new Date(u.finished_at * 1000).toISOString())}${u.stale ? ", устарел — позднее обновление прошло успешно" : ""})` : ""}</summary>
            <pre className="term" tabIndex={0}>{log}</pre></details>
        )}
      </div>

      <div className="card"><ComponentsTable /></div>

      {changesOpen && ov?.changes && (
        <ChangesDialog data={ov.changes} notes={releaseNotes} onClose={() => setChangesOpen(false)}
          footer={<button className="btn primary" disabled={!ov.can_update || !!busy} onClick={() => { setChangesOpen(false); setConfirm(true); }}>Обновить проект</button>} />
      )}
      {histChanges && <ChangesDialog from={histChanges.from} to={histChanges.to} onClose={() => setHistChanges(null)} />}
      {dockerConfirm && <ConfirmDialog
        title={dockerConfirm === "recover" ? "Перезапустить Docker и containerd?" : "Очистить кеш сборки?"}
        confirmLabel={dockerConfirm === "recover" ? "Перезапустить" : "Очистить кеш"}
        typed={dockerConfirm === "recover" ? "ПЕРЕЗАПУСК" : undefined}
        danger={dockerConfirm === "recover"}
        body={dockerConfirm === "recover"
          ? <p>Docker временно остановится на всём сервере. Переговорка на это время станет недоступна. Помощник начнёт перезапуск только при отсутствии активных встреч и других контейнеров. После запуска он очистит неиспользуемый кеш сборки и проверит свободное место.</p>
          : <p>Docker удалит неиспользуемый кеш сборки. При следующей сборке часть слоёв потребуется собрать или скачать заново. Рабочие образы, образы отката и данные сохранятся.</p>}
        onClose={() => setDockerConfirm(null)} onConfirm={() => startDocker(dockerConfirm)} />}
      {confirm && (
        <ConfirmDialog title="Обновить проект на сервере?" confirmLabel="Обновить" danger={(ov?.active_meetings ?? 0) > 0 || allowDockerRecovery} typed={allowDockerRecovery ? "ПЕРЕЗАПУСК" : (ov?.active_meetings ?? 0) > 0 ? "ОБНОВИТЬ" : undefined}
          onClose={() => setConfirm(false)}
          body={<>
            <p>Будет выполнен <code>scripts/update.sh</code>{force ? ", с пересборкой образов" : ""}{pull ? ", с обновлением базовых образов" : ""}. Сервис перезапустится, звонки прервутся на несколько минут.</p>
            {(ov?.active_meetings ?? 0) > 0 && <p><b>Сейчас идут встречи ({ov?.active_meetings}) — они будут прерваны.</b> Для подтверждения введите слово ниже.</p>}
            {allowDockerRecovery && <p>Вы разрешаете один перезапуск Docker и containerd, если после очистки кеша места будет недостаточно. Помощник повторно проверит, что на сервере нет активных встреч и других контейнеров. На время перезапуска Переговорка станет недоступна.</p>}
            {behind > 0 && rem?.migrations_changed ? <p>В обновлении есть изменения схемы БД: перед ними автоматически создаётся резервная копия.</p> : null}
            <p className="muted small">Окно можно закрыть: обновление продолжится на сервере, ход останется в этом разделе.</p>
          </>}
          onConfirm={start} />
      )}
    </section>
  );
}

/** «0.1.3 · b93967a → 0.1.4 · 99defd0» — откуда и куда шла попытка (версия может быть неизвестна у очень старых записей). */
function attemptRoute(h: UpdateAttempt): string {
  const a = [h.from_version, h.from_commit && h.from_commit.slice(0, 7)].filter(Boolean).join(" · ");
  const b = [h.to_version, h.to_commit && h.to_commit.slice(0, 7)].filter(Boolean).join(" · ");
  return a && b && a !== b ? `${a} → ${b}` : b || a || "—";
}

function BackupSummary({ data }: { data: NonNullable<UpdatesOverview["backups"]> }) {
  const title = { local: "Основная копия базы", external: "Копия во втором каталоге", check: "Пробное восстановление" };
  const failed = { local: "Проверьте доступность PostgreSQL, права записи и место на диске.",
    external: "Проверьте подключение и свободное место второго хранилища. Предыдущие наборы сохранены.",
    check: "Посмотрите причину в выводе restore.sh. Сохраните прежние копии." };
  const date = (ts: number) => fmt(new Date(ts * 1000).toISOString());
  return <section className="card" aria-label="Резервные копии базы">
    <h3>Резервные копии базы</h3>
    <div className="upd-versions">
      {(["local", "external", "check"] as const).map((key) => {
        const item = data[key];
        return <div key={key}><div className="l">{title[key]}</div>
          {item.state === "failed" && <div className="alert warn">Ошибка {item.at && date(item.at)}. {failed[key]}</div>}
          {item.state === "disabled" ? <span>Не настроено</span> : item.last_ok
            ? <span>{item.state === "failed" ? "Последний успех " : ""}{date(item.last_ok)}</span>
            : <span className="muted">Нет данных</span>}
        </div>;
      })}
    </div>
    <p className="small muted">Здесь показаны результаты запусков <code>backup.sh</code> и <code>restore.sh --check</code>.
      Пробная проверка относится к выбранному дампу. Более новые копии нужно проверить отдельно.</p>
  </section>;
}
