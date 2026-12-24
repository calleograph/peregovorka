import { useEffect, useRef, useState } from "react";
import { api, ApiError, type Me } from "../api";
import { savePending, type MfaPending } from "../mfa";

const POLL_MS = 2000;

/** Пароль принят, ждём подтверждения в MULTIFACTOR. `code` — одноразовый код, если эта же вкладка только что вернулась со страницы подтверждения. */
export default function MfaWait({ pending, code, newTab, onLogin, onFail }: { pending: MfaPending; code?: string; newTab: boolean; onLogin: (m: Me) => void; onFail: (e: ApiError) => void }) {
  const [offline, setOffline] = useState(false);
  const [slow, setSlow] = useState(false);
  useEffect(() => { const t = window.setTimeout(() => setSlow(true), 30_000); return () => window.clearTimeout(t); }, [pending.challenge]);
  const cb = useRef({ onLogin, onFail });
  cb.current = { onLogin, onFail };
  useEffect(() => {
    let alive = true, timer = 0;
    const tick = async () => {
      try {
        const r = await api.loginMultifactor(pending.challenge, code);
        if (!alive) return;
        setOffline(false);
        if (!("pending" in r)) { savePending(null); cb.current.onLogin(r); return; }
      } catch (e) {
        if (!alive) return;
        const ae = e as ApiError;
        if (ae.status !== 0 && ae.status < 500 && ae.status !== 429) { savePending(null); cb.current.onFail(ae); return; }
        setOffline(true);                                     // сеть или сервер моргнули: подтверждение не теряется
      }
      timer = window.setTimeout(() => void tick(), POLL_MS);
    };
    timer = window.setTimeout(() => void tick(), 0);
    return () => { alive = false; window.clearTimeout(timer); };
  }, [pending.challenge, code]);

  const cancel = () => {
    void api.cancelMultifactor(pending.challenge).catch(() => undefined);
    savePending(null);
    onFail(new ApiError(0, "cancelled", ""));
  };
  return (
    <div className="login-card px-form" role="group" aria-label="Подтверждение входа через MULTIFACTOR">
      <p className="px-welcome"><b>Подтвердите вход в MULTIFACTOR</b></p>
      <p className="px-welcome">{code ? "Подтверждение получено, открываем сеанс." : "Пароль принят. Подтвердите вход на странице MULTIFACTOR привычным способом — здесь вы войдёте автоматически."}</p>
      <p className="px-welcome" role="status"><i className="spin" aria-hidden /> {offline ? "Нет связи с сервером, пробуем снова…" : code ? "Входим…" : "Ждём подтверждения…"}</p>
      <a className="btn primary cta wide px-cta" href={pending.url} {...(newTab ? { target: "_blank", rel: "noopener" } : {})}>Подтвердить вход</a>
      {slow && !code && <p className="px-welcome small">Уже подтвердили, а вход не открылся или вы увидели Forbidden? Сообщите администратору: ответ MULTIFACTOR не дошёл до сервера.</p>}
      <button type="button" className="btn ghost" onClick={cancel}>Отмена</button>
    </div>
  );
}
