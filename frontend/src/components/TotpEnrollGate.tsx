import { useEffect, useState } from "react";
import { api, type ApiError, type TotpStatus } from "../api";
import { PROJECT_URL, TOTP_HELP_URL } from "../projectUrl";
import TotpSetup from "./TotpSetup";

/** Экран принудительной настройки 2FA: политика безопасности требует её, а у пользователя она ещё не включена. Слева — инструкция, справа — настройка. */
export default function TotpEnrollGate({ onDone, onLogout }: { onDone: () => void; onLogout: () => void }) {
  const [st, setSt] = useState<TotpStatus | null>(null);
  const [err, setErr] = useState("");
  const load = () => { api.totp.status().then((s) => { setSt(s); if (s.enabled) onDone(); }).catch((e) => setErr((e as ApiError).message)); };
  useEffect(load, []);
  return (
    <main className="login-center">
      <div className="card totp-gate">
        <h1>Подключите второй фактор входа</h1>
        <p className="muted">Политика безопасности организации требует двухфакторную защиту. Пока она не настроена, остальные разделы недоступны. Это займёт пару минут.</p>
        <div className="totp-gate-cols">
          <section className="totp-guide" aria-labelledby="totp-guide-h">
            <h2 id="totp-guide-h">Как подключить — на примере приложения Яндекс ID</h2>
            <ol>
              <li>Установите на телефон приложение <b>Яндекс ID</b>. Оно бесплатное, есть в App Store и Google Play.</li>
              <li>В поле <b>Ваш пароль</b> введите пароль от своей учётной записи и нажмите <b>Настроить</b>. Появится QR-код.</li>
              <li>В Яндекс ID добавьте новый аккаунт и отсканируйте этот QR-код камерой телефона. Если вы входите с этого же телефона, нажмите <b>Добавить в приложение на этом телефоне</b> или введите ключ под QR-кодом вручную.</li>
              <li>Приложение начнёт показывать шестизначные коды, они меняются каждые 30 секунд. Введите текущий код в поле <b>Код</b> и нажмите <b>Включить</b>.</li>
              <li>Сохраните резервные коды: распечатайте или запишите их. Они нужны, если телефон потеряется.</li>
            </ol>
            <p>Дальше при каждом входе после пароля понадобится код из приложения.</p>
            <p className="small muted">Подойдёт и любое другое приложение с одноразовыми кодами: Google Authenticator, Microsoft Authenticator, Aegis, FreeOTP.</p>
            <p className="small">
              <a href={TOTP_HELP_URL} target="_blank" rel="noopener noreferrer">Подробная инструкция в вики</a>
              <span aria-hidden> · </span><a href={PROJECT_URL} target="_blank" rel="noopener noreferrer">Проект Peregovorka</a>
            </p>
          </section>
          <section aria-label="Настройка">
            {err && <div className="alert error">{err}</div>}
            {st && <TotpSetup status={st} forced onChanged={load} />}
          </section>
        </div>
        <p><button className="btn ghost" onClick={onLogout}>Выйти</button></p>
      </div>
    </main>
  );
}
