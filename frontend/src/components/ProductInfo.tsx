import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Modal } from "./Dialogs";
import HelpDialog from "./HelpDialog";
import { useSite } from "../site";
import { Icon } from "./Icons";
import { ANDROID_RELEASE_URL, ANDROID_VERSION } from "../androidDist";
import { DESKTOP_LINUX_URL, DESKTOP_MAC_URL, DESKTOP_SETUP_URL, DESKTOP_VERSION } from "../desktopDist";
import { PROJECT_URL, WIKI_URL } from "../projectUrl";
import { clientPlatform, type ClientPlatform } from "../clientInfo";

export { PROJECT_URL };
export const CHANGELOG_URL = `${PROJECT_URL}/blob/main/CHANGELOG.md`;

export interface BuildInfo { version: string; commit: string; built_at?: string }
const short = (c?: string | null) => (c && c !== "unknown" ? c.slice(0, 7) : "");

function AuthorCredit() {
  const { pathname } = useLocation();
  if (pathname !== "/") return null;
  return (
    <div className="product-credit">
      © {new Date().getFullYear()} Peregovorka · Дизайн и разработка{" "}
      <a href="https://calleograph.ru/" target="_blank" rel="noopener noreferrer">@calleograph</a>
    </div>
  );
}

/** Подвал входа: название системы (организации), ссылки на опубликованные документы, помощь; сведения о проекте Peregovorka и лицензии остаются всегда. */
export function LoginFooter({ info }: { info: BuildInfo | null }) {
  const site = useSite();
  const [help, setHelp] = useState(false);
  return (
    <footer className="login-foot">
      <span>{site.org.short || site.name}{info?.version ? ` · ${info.version}` : ""}</span>
      {site.documents.map((d) => <span key={d.kind}><span aria-hidden> · </span><Link to={`/legal/${d.kind}`}>{d.title}</Link></span>)}
      {(site.support || site.documents.length > 0) && <span><span aria-hidden> · </span><button type="button" className="linklike" onClick={() => setHelp(true)}>Помощь и поддержка</button></span>}
      <span aria-hidden> · </span><a href={PROJECT_URL} target="_blank" rel="noopener noreferrer">Peregovorka (open source)</a>
      {site.footer_text && <div className="login-foot-extra">{site.footer_text}</div>}
      <AuthorCredit />
      {help && <HelpDialog onClose={() => setHelp(false)} />}
    </footer>
  );
}

/** Окно «О системе»: сведения об установке и организации; продукт Peregovorka, его репозиторий и лицензия указаны всегда. */
export function AboutDialog({ info, onClose }: { info: BuildInfo | null; onClose: () => void }) {
  const site = useSite();
  return (
    <Modal title="О системе" onClose={onClose}>
      <dl className="profile-dl">
        <div><dt>Система</dt><dd>{site.name}{site.subtitle ? ` — ${site.subtitle}` : ""}</dd></div>
        {(site.org.full || site.org.short) && <div><dt>Организация</dt><dd>{site.org.full || site.org.short}</dd></div>}
        {site.org.unit && <div><dt>Подразделение</dt><dd>{site.org.unit}</dd></div>}
        {site.org.legal_name && <div><dt>Юридическое наименование</dt><dd>{site.org.legal_name}</dd></div>}
        {site.org.address && <div><dt>Адрес</dt><dd>{site.org.address}</dd></div>}
        {site.org.url && <div><dt>Сайт организации</dt><dd><a href={site.org.url} target="_blank" rel="noopener noreferrer">{site.org.url}</a></dd></div>}
        <div><dt>Версия</dt><dd>{info?.version || "—"}</dd></div>
        <div><dt>Сборка</dt><dd>{short(info?.commit) || "неизвестна"}{info?.built_at ? <span className="muted"> · {info.built_at}</span> : null}</dd></div>
        <div><dt>Программное обеспечение</dt><dd>Peregovorka — свободный проект с открытым исходным кодом · <a href={PROJECT_URL} target="_blank" rel="noopener noreferrer">{PROJECT_URL.replace("https://", "")}</a></dd></div>
        <div><dt>Что нового</dt><dd><a href={CHANGELOG_URL} target="_blank" rel="noopener noreferrer">Список изменений версий</a></dd></div>
      </dl>
      <div className="row"><button className="btn ghost" onClick={onClose}>Закрыть</button></div>
    </Modal>
  );
}

/** Спокойный подвал рабочих страниц: слева — организация (или название системы), версия, документы и помощь; справа — сведения о проекте Peregovorka. */
export function AppFooter({ info }: { info: BuildInfo | null }) {
  const [open, setOpen] = useState(false);
  const [iphone, setIphone] = useState(false);
  const [help, setHelp] = useState(false);
  const site = useSite();
  const [mine] = useState(() => clientPlatform());
  // приложение для этого устройства — чуть заметнее остальных, без навязчивости
  const yours = (p: ClientPlatform) => ({ className: mine === p ? "app-foot-platform is-yours" : "app-foot-platform" });
  const sr = (p: ClientPlatform) => mine === p && <span className="sr-only"> — подходит для этого устройства</span>;
  const hint = (p: ClientPlatform, title: string) => mine === p ? `${title} — подходит для этого устройства` : title;
  return (
    <>
      <footer className="app-foot">
        <div className="app-foot-in">
          <span>
            <button type="button" onClick={() => setOpen(true)} title="О системе">{site.org.short || site.name}{info?.version ? ` ${info.version}` : ""}</button>
            {site.documents.map((d) => <span key={d.kind}><span className="sep" aria-hidden>·</span><Link to={`/legal/${d.kind}`}>{d.title}</Link></span>)}
            {(site.support || site.documents.length > 0) && <><span className="sep" aria-hidden>·</span><button type="button" onClick={() => setHelp(true)}>Помощь и поддержка</button></>}
            {site.footer_text && <><span className="sep" aria-hidden>·</span><span>{site.footer_text}</span></>}
            {site.org.url && <><span className="sep" aria-hidden>·</span><a href={site.org.url} target="_blank" rel="noopener noreferrer">{site.org.url.replace(/^https?:\/\//, "")}</a></>}
          </span>
          <div className="app-foot-tools">
            <div className="app-foot-downloads" role="group" aria-label="Приложения Peregovorka">
              <span>Скачать для</span>
              <a {...yours("windows")} href={DESKTOP_SETUP_URL} title={hint("windows", `Скачать установщик Windows ${DESKTOP_VERSION}`)}>
                <Icon name="windows" size={16} /> Windows{sr("windows")}
              </a>
              <a {...yours("linux")} href={DESKTOP_LINUX_URL} target="_blank" rel="noopener noreferrer" title={hint("linux", "Установка в Ubuntu и Debian")}>
                <Icon name="linux" size={18} /> Linux{sr("linux")}
              </a>
              <a {...yours("macos")} href={DESKTOP_MAC_URL} target="_blank" rel="noopener noreferrer" title={hint("macos", "Приложение для macOS: установка и разрешения")}>
                <Icon name="apple" size={17} /> macOS{sr("macos")}
              </a>
              <a {...yours("android")} href={ANDROID_RELEASE_URL} target="_blank" rel="noopener noreferrer" title={hint("android", `Выпуск Android ${ANDROID_VERSION} с файлом APK`)}>
                <Icon name="android" size={18} /> Android{sr("android")}
              </a>
            </div>
            <button type="button" {...yours("iphone")} aria-haspopup="dialog" title={hint("iphone", "Добавить Peregovorka на экран «Домой»")} onClick={() => setIphone(true)}>
              <Icon name="smartphone" size={17} /> iPhone{sr("iphone")}
            </button>
            <div className="app-foot-links">
              <a href={WIKI_URL} target="_blank" rel="noopener noreferrer" title="Подробные инструкции: вход и второй фактор, встречи, приложения">Помощь и инструкции</a>
              <a href={PROJECT_URL} target="_blank" rel="noopener noreferrer">Peregovorka (open source)</a>
              <a href={CHANGELOG_URL} target="_blank" rel="noopener noreferrer">Что нового</a>
            </div>
          </div>
          <AuthorCredit />
        </div>
      </footer>
      {iphone && <Modal title="Переговорка на iPhone" onClose={() => setIphone(false)}>
        <div className="iphone-setup">
          <p>На iPhone доступна веб-версия. Добавьте её значок на экран «Домой».</p>
          <ol>
            <li>Откройте главную страницу вашей Переговорки в Safari.</li>
            <li>Нажмите <b>«Поделиться»</b> и выберите <b>«На экран „Домой“»</b>. В Safari «Поделиться» может быть в меню страницы.</li>
            <li>Если есть переключатель <b>«Открыть как веб-приложение»</b>, включите его. Нажмите <b>«Добавить»</b>.</li>
          </ol>
          <p>Затем открывайте Переговорку с нового значка.</p>
          <button type="button" className="btn primary" onClick={() => setIphone(false)}>Понятно</button>
        </div>
      </Modal>}
      {open && <AboutDialog info={info} onClose={() => setOpen(false)} />}
      {help && <HelpDialog onClose={() => setHelp(false)} />}
    </>
  );
}

import { DEFAULT_COOKIE_TEXT, loadPrivacy } from "../privacy";

const KEY = "pg:cookieNotice";

/** Компактное уведомление о cookie: сервис использует только технические cookie (сессия, защита от подделки запросов); аналитических и рекламных нет. Решение запоминается. */
export function CookieNotice() {
  const [shown, setShown] = useState(false);
  const [text, setText] = useState(DEFAULT_COOKIE_TEXT);
  useEffect(() => {
    try { setShown(localStorage.getItem(KEY) !== "1"); } catch { setShown(true); }
    void loadPrivacy().then((p) => { if (p.cookie_text.trim()) setText(p.cookie_text); });
  }, []);
  if (!shown) return null;
  return (
    <div className="cookie-note" role="region" aria-label="Уведомление о cookie">
      <span>{text}</span>
      <span className="cookie-actions">
        <Link to="/privacy" className="btn mini ghost">Подробнее</Link>
        <button type="button" className="btn mini primary" onClick={() => { try { localStorage.setItem(KEY, "1"); } catch { /* не запомнится — покажем снова */ } setShown(false); }}>Понятно</button>
      </span>
    </div>
  );
}
