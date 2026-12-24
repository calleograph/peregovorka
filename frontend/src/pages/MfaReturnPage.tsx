import { useEffect, useState } from "react";
import { api, type ApiError, type MfaInfo } from "../api";
import { mfaError, type MfaReturn } from "../mfa";
import { fmt } from "../util";

/** Страница MULTIFACTOR вернула человека не туда, где он вводил пароль (вход в приложении, подтверждение в браузере). Сеанса здесь нет: человек видит, какой вход подтверждает, и решает. */
export default function MfaReturnPage({ ret }: { ret: MfaReturn }) {
  const [info, setInfo] = useState<MfaInfo | null>(null);
  const [done, setDone] = useState<"" | "ok" | "no">("");
  const [err, setErr] = useState(ret.error ? mfaError(ret.error) : ret.code || ret.test ? "" : "Эта страница открывается после подтверждения входа. Начните со страницы входа.");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (ret.code) api.mfaInfo(ret.code).then(setInfo).catch((e) => setErr((e as ApiError).message)); }, [ret.code]);
  const decide = async (approve: boolean) => {
    setBusy(true); setErr("");
    try { await api.mfaDecide(ret.code!, approve); setDone(approve ? "ok" : "no"); } catch (e) { setErr((e as ApiError).message); }
    setBusy(false);
  };
  return (
    <main className="login-center">
      <div className="login-card px-form mfa-return">
        {ret.test ? <><h1>Проверка пройдена</h1><p>MULTIFACTOR подтвердил запрос, ответ принят. Эту вкладку можно закрыть.</p></>
          : done === "ok" ? <><h1>Вход подтверждён</h1><p>Вернитесь туда, где вводили пароль: вход завершится сам. Эту вкладку можно закрыть.</p></>
          : done === "no" ? <><h1>Вход отклонён</h1><p>Кто-то знает ваш пароль. Смените его и сообщите администратору.</p></>
          : err ? <><h1>Вход не завершён</h1><div className="alert error" role="alert">{err}</div><a className="btn" href="/">На страницу входа</a></>
          : !info ? <p role="status">Загрузка…</p>
          : <>
              <h1>Это вы входите?</h1>
              <dl className="mfa-facts">
                <dt>Учётная запись</dt><dd>{info.login}</dd>
                <dt>Устройство</dt><dd>{info.device}</dd>
                <dt>Адрес</dt><dd>{info.ip || "не определён"}</dd>
                <dt>Время</dt><dd>{fmt(new Date(info.at * 1000).toISOString())}</dd>
              </dl>
              <p className="help">Подтверждайте, только если сами только что ввели пароль на этом устройстве.</p>
              <button type="button" className="btn primary cta wide px-cta" disabled={busy} onClick={() => void decide(true)}>Да, это я</button>
              <button type="button" className="btn ghost" disabled={busy} onClick={() => void decide(false)}>Нет, отклонить</button>
            </>}
      </div>
    </main>
  );
}
