import { FormEvent, useEffect, useState } from "react";
import { api, type ApiError, type MfaCheck, type MfaTest } from "../../api";
import { copyText } from "../../util";
import { multifactorFields } from "./fields";
import SettingsForm from "./SettingsForm";

/** MULTIFACTOR вместо встроенных кодов: настройки, проверка подключения и пробное подтверждение для одного человека. Порядок рассчитан на поэтапное внедрение: сначала проверка, потом включение. */
export default function MultifactorAdmin() {
  const [login, setLogin] = useState("");
  const [check, setCheck] = useState<MfaCheck | null>(null);
  const [test, setTest] = useState<MfaTest | null>(null);
  const [state, setState] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (f: () => Promise<void>) => { setBusy(true); setErr(""); try { await f(); } catch (x) { setErr((x as ApiError).message); } finally { setBusy(false); } };
  const start = (e: FormEvent) => { e.preventDefault(); void run(async () => { setTest(null); setState("wait"); setTest(await api.admin.mfaTest(login.trim())); }); };
  useEffect(() => {
    if (!test || state !== "wait") return;
    const t = window.setInterval(() => { void api.admin.mfaTestStatus(test.challenge).then((r) => setState(r.status)).catch(() => undefined); }, 2000);
    return () => window.clearInterval(t);
  }, [test, state]);

  return (
    <>
      <SettingsForm key="multifactor" group="multifactor" title="Второй фактор через MULTIFACTOR" fields={multifactorFields}
        intro="Сотрудник подтверждает вход тем же способом, что для VPN и почты."
        note="Порядок подключения: сохраните ключи, не включая → «Проверить подключение» → пробное подтверждение → выберите себя или тестовую группу и включите. Если MULTIFACTOR не отвечает, выбранные сотрудники войти не смогут: обхода нет намеренно, поэтому держите под рукой локального администратора. Уже открытые сеансы не прерываются." />
      <div className="card form">
        <h2>Проверка MULTIFACTOR</h2>
        <div className="row">
          <button type="button" className="btn" disabled={busy} onClick={() => void run(async () => { setCheck(null); setCheck(await api.admin.mfaCheck()); })}>Проверить подключение</button>
          <span className="muted small">Связь, часы сервера, ключи подписи и ключи ресурса. Проверяются сохранённые настройки.</span>
        </div>
        {check && (
          <div className={`alert ${check.ok ? "ok" : "error"}`} role="status">
            <strong>{check.ok ? "Подключение работает" : "Есть проблемы"}</strong> <span className="muted small">({check.ms} мс)</span>
            <ul className="small">{check.steps.map((s) => <li key={s.name}>{s.ok ? "✓" : "✗"} <strong>{s.name}:</strong> {s.message}</li>)}</ul>
          </div>)}
        <form className="row" onSubmit={start}>
          <input value={login} onChange={(e) => setLogin(e.target.value)} placeholder="Логин сотрудника, например ivanov" aria-label="Логин для пробного подтверждения" maxLength={256} spellCheck={false} autoCapitalize="none" />
          <button className="btn" disabled={busy || !login.trim()}>Пробное подтверждение</button>
        </form>
        <p className="help">Настоящий запрос второго фактора без входа. Работает и при выключенной интеграции.</p>
        {test && (
          <div className={`alert ${state === "confirmed" ? "ok" : state === "wait" ? "info" : "error"}`} role="status">
            <strong>{state === "confirmed" ? "Подтверждение получено и проверено" : state === "wait" ? "Ждём подтверждения…" : "Подтверждения не было: время вышло"}</strong>
            <div className="small">{test.display_name}, в MULTIFACTOR — <code>{test.identity}</code>. {test.covered ? "По сохранённой политике входит через MULTIFACTOR." : "Сохранённая политика его не затрагивает."}</div>
            {state !== "confirmed" && (
              <p className="small">Запрос создан, ответ MULTIFACTOR на сервер ещё не пришёл. Если после подтверждения браузер показал <strong>Forbidden</strong>, ответ остановил WAF или прокси: разрешите <code>POST /api/v1/auth/multifactor/callback</code> со страницы <code>access.multifactor.ru</code>.</p>)}
            {state === "wait" && (
              <div className="row">
                <a className="btn mini primary" href={test.url} target="_blank" rel="noopener noreferrer">Открыть страницу подтверждения</a>
                <button type="button" className="btn mini" onClick={() => void copyText(test.url)}>Копировать ссылку для сотрудника</button>
              </div>)}
          </div>)}
        {err && <div className="alert error" role="alert">{err}</div>}
      </div>
    </>
  );
}
