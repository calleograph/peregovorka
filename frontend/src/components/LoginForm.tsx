import { FormEvent, KeyboardEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, type Me, type MfaChallenge, type SessionLimitInfo, type TotpChallenge } from "../api";
import { MFA_PATH, mfaError, parseReturn, readPending, safeUrl, savePending, type MfaPending } from "../mfa";
import MfaWait from "./MfaWait";
import OpenInApp from "./OpenInApp";
import { fmt } from "../util";
import { Icon } from "./Icons";
import { magnet } from "../fx";
import { isValidLogin, LOGIN_HINT } from "../loginRules";
import { useSite } from "../site";

/** Форма входа со всеми шагами (пароль, код подтверждения или MULTIFACTOR, лишние сеансы): на странице входа и поверх встречи, если сеанс истёк во время звонка.
 *  `inCall` — страницу покидать нельзя (идёт разговор): MULTIFACTOR открывается в новой вкладке по кнопке. */
export default function LoginForm({ onLogin, inCall = false }: { onLogin: (m: Me) => void; inCall?: boolean }) {
  const navigate = useNavigate();
  const [back] = useState(() => (window.location.pathname === MFA_PATH ? parseReturn(window.location.hash) : {}));      // вернулись со страницы MULTIFACTOR
  const [mfa, setMfa] = useState<MfaPending | null>(() => (back.error ? null : readPending()));
  const site = useSite();
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const [error, setError] = useState(back.error ? mfaError(back.error) : "");
  useEffect(() => {
    if (window.location.pathname !== MFA_PATH) return;
    // Адрес, с которого начинали вход, возвращается сразу, а не после входа: ссылка на комнату не теряется, одноразовый код не остаётся в адресе
    const p = readPending();
    if (back.error) { savePending(null); if (p) void api.cancelMultifactor(p.challenge).catch(() => undefined); }
    navigate(p?.path ?? "/", { replace: true });
  }, [back.error, navigate]);
  const [busy, setBusy] = useState(false);
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [limit, setLimit] = useState<SessionLimitInfo | null>(null);
  const valid = isValidLogin(login);
  const onFail = (ae: ApiError) => {
    if (ae.code === "session_limit" && ae.extra) { setLimit({ ...(ae.extra as unknown as SessionLimitInfo), message: ae.message }); setPassword(""); setChallenge(""); setCode(""); return true; }
    return false;
  };
  const free = async (id: string) => {
    if (!limit) return;
    setBusy(true); setError("");
    try { onLogin(await api.freeSlot(limit.free_token, id)); }
    catch (err) { setError((err as ApiError).message); if ((err as ApiError).code === "free_expired") setLimit(null); }
    finally { setBusy(false); }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await api.login(login.trim(), password);
      if ((r as TotpChallenge).totp_required) { setChallenge((r as TotpChallenge).challenge); setPassword(""); }
      else if ((r as MfaChallenge).multifactor_required) {
        const c = r as MfaChallenge;
        const p = { challenge: c.challenge, url: c.url, until: Date.now() + c.expires_in * 1000, path: window.location.pathname + window.location.search };
        setPassword(""); savePending(p); setMfa(p);
        if (!inCall && safeUrl(c.url)) window.location.assign(c.url);        // браузер уходит на страницу MULTIFACTOR, приложения открывают её в браузере системы и остаются здесь
      } else onLogin(r as Me);
    } catch (err) {
      const ae = err as ApiError;
      if (onFail(ae)) return;
      setError(ae.status === 429 && ae.retryAfter ? `Слишком много неудачных попыток. Повторите через ${Math.max(1, Math.ceil(ae.retryAfter / 60))} мин.` : ae.message);
      setPassword("");
    } finally {
      setBusy(false);
    }
  };
  const submitCode = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try { onLogin(await api.loginTotp(challenge, code.trim())); }
    catch (err) {
      const ae = err as ApiError;
      if (onFail(ae)) return;
      setError(ae.message);
      setCode("");
      if (ae.code === "totp_expired") { setChallenge(""); }
    } finally { setBusy(false); }
  };
  const checkCaps = (e: KeyboardEvent<HTMLInputElement>) => setCaps(e.getModifierState?.("CapsLock") ?? false);

  if (mfa && !limit) {
    return <MfaWait pending={mfa} code={back.code} newTab={inCall} onLogin={onLogin}
                    onFail={(e) => { if (!onFail(e)) setError(e.message); setMfa(null); }} />;
  }
  return limit ? (
    <div className="login-card px-form" role="dialog" aria-label="Слишком много активных сеансов">
      <p className="px-welcome">{limit.message}</p>
      <ul className="sess-list">
        {limit.sessions.map((s) => (
          <li key={s.id}><span><b>{s.device}</b><small className="muted">{[s.ip || "адрес не определён", s.last_seen ? `активность ${fmt(new Date(s.last_seen * 1000).toISOString())}` : ""].filter(Boolean).join(" · ")}</small></span>
            <button className="btn primary mini" disabled={busy} onClick={() => void free(s.id)}>Завершить и войти здесь</button></li>))}
      </ul>
      {error && <div className="alert error" role="alert">{error}</div>}
      <button type="button" className="btn ghost" onClick={() => { setLimit(null); setError(""); }}>Отмена</button>
    </div>
  ) : challenge ? (
    <form className="login-card px-form" onSubmit={submitCode} aria-label="Подтверждение входа">
      <p className="px-welcome">Введите шестизначный код из приложения-аутентификатора или резервный код.</p>
      <label>Код подтверждения
        <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" inputMode="text" autoFocus required maxLength={32} autoCapitalize="none" spellCheck={false} placeholder="123456" />
      </label>
      {error && <div className="alert error" role="alert">{error}</div>}
      <button className="btn primary cta wide px-cta" disabled={busy || code.trim().length < 6}>{busy ? <><i className="spin" aria-hidden /> Проверка…</> : <>Подтвердить <Icon name="arrowR" size={17} /></>}</button>
      <button type="button" className="btn ghost" onClick={() => { setChallenge(""); setCode(""); setError(""); }}>Назад</button>
    </form>
  ) : (
  <form className="login-card px-form" onSubmit={submit} aria-label="Вход">
    {site.welcome_text && <p className="px-welcome">{site.welcome_text}</p>}
    <label>Логин
      <input value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="username" autoFocus required maxLength={256}
             autoCapitalize="none" spellCheck={false} aria-invalid={login !== "" && !valid} placeholder="ivanov" />
      {login !== "" && !valid
        ? <span className="field-err" role="alert">{LOGIN_HINT}</span>
        : <span className="help">Введите обычный доменный логин, без @domain и DOMAIN\</span>}
    </label>
    <label>Пароль
      <span className="pw">
        <input type={show ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)} onKeyUp={checkCaps} onKeyDown={checkCaps}
               autoComplete="current-password" required maxLength={512} />
        <button type="button" className="pw-toggle" onClick={() => setShow((s) => !s)} aria-label={show ? "Скрыть пароль" : "Показать пароль"} aria-pressed={show} title={show ? "Скрыть пароль" : "Показать пароль"}>
          <Icon name={show ? "eyeOff" : "eye"} size={18} />
        </button>
      </span>
      {caps ? <span className="field-warn" role="status">Включён Caps Lock</span> : <span className="help">Ваш доменный пароль</span>}
    </label>
    {error && <div className="alert error" role="alert">{error}</div>}
    <button className="btn primary cta wide px-cta" {...magnet} disabled={busy || !valid || !password}>
      {busy ? <><i className="spin" aria-hidden /> Проверка…</> : <>Войти <Icon name="arrowR" size={17} /></>}
    </button>
    {!inCall && /^\/(rooms|p)\//.test(window.location.pathname) && <OpenInApp />}
  </form>
  );
}
