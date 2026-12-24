import { useState } from "react";
import { type Me } from "../api";
import { Modal } from "./Dialogs";
import LoginForm from "./LoginForm";

/** Сеанс истёк во время звонка. Звук и видео продолжаются, поэтому страница встречи остаётся на месте, а вход — поверх неё. */
export default function ReloginNotice({ onLogin }: { onLogin: (m: Me) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="relogin">
      <div className="alert warn relogin-bar" role="alert">
        <span>Сеанс входа истёк. Разговор продолжается, но чат, стенограмма и управление встречей не работают.</span>
        <button type="button" className="btn primary mini" onClick={() => setOpen(true)}>Войти снова</button>
      </div>
      {open && <Modal title="Войти снова" onClose={() => setOpen(false)}><LoginForm onLogin={onLogin} inCall /></Modal>}
    </div>
  );
}
