import { useEffect, useState } from "react";
import { appLink, offerApp } from "../desktop";

/** Страница, с которой открыли вкладку: предлагать приложение есть смысл только пришедшему по ссылке, а не тому, кто уже ходит по сайту в браузере. */
const LANDED = typeof window !== "undefined" ? window.location.pathname : "";
const KEY = "pg:open-in-app";
const read = () => { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } };

/** «Открыть в приложении» под ссылкой на встречу. Сайт не может узнать, установлено ли приложение, поэтому само открытие — только после выбора человека на этом устройстве. */
export default function OpenInApp() {
  const [always, setAlways] = useState(read);
  const show = window.location.pathname === LANDED && offerApp();
  useEffect(() => {
    if (!show || !read()) return;
    const tried = `${KEY}:${LANDED}`;                 // один раз на вкладку: вернувшийся в браузер остаётся в браузере
    try { if (sessionStorage.getItem(tried)) return; sessionStorage.setItem(tried, "1"); } catch { return; }
    window.location.assign(appLink());
  }, [show]);
  if (!show) return null;
  const remember = (on: boolean) => {
    setAlways(on);
    try { if (on) localStorage.setItem(KEY, "1"); else localStorage.removeItem(KEY); } catch { /* хранилище закрыто — выбор не запоминается */ }
  };
  return (
    <div className="open-in-app small muted">
      <span>Установлено приложение Peregovorka? <a href={appLink()}>Открыть в приложении</a></span>
      <label className="check"><input type="checkbox" checked={always} onChange={(e) => remember(e.target.checked)} /> Всегда открывать ссылки встреч в приложении</label>
    </div>
  );
}
