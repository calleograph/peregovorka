import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import "./adminNav.css";
import { useFocusOnMount } from "../useInitialFocus";
import { ADMIN_DOCS, helpUrl } from "../help/docs";
import { useLocation, useNavigate } from "react-router-dom";
import { nextIndex, tabFromSearch } from "../navMenu";
import { focusAnchor } from "../focusAnchor";
import { api } from "../api";
import { collapseAll, expandAll, initialCollapsed, saveCollapsed, toggleGroup } from "../adminNav";
import { Icon } from "../components/Icons";
import { ADMIN_ICONS } from "../adminIcons";
import AccessAdmin from "./admin/AccessAdmin";
import LoginAccessAdmin from "./admin/LoginAccessAdmin";
import AsrModelsAdmin from "./admin/AsrModelsAdmin";
import Bitrix24Admin from "./admin/Bitrix24Admin";
import MultifactorAdmin from "./admin/MultifactorAdmin";
import PublicApiAdmin from "./admin/PublicApiAdmin";
import CaAdmin from "./admin/CaAdmin";
import SiteAdmin from "./admin/SiteAdmin";
import ClientDiagAdmin from "./admin/ClientDiagAdmin";
import { liveFields, videoFields, audioStorageFields, authSecurityFields, loginProtectionFields, securityLogFields, chatFilesFields, chatsFields, sipPolicyFields, profilePolicyFields, generalFields, journalFields, mailPolicyFields, privacyFields, protocolFields, screenFields, storageFields } from "./admin/fields";
import JournalAdmin from "./admin/JournalAdmin";
import LdapAdmin from "./admin/LdapAdmin";
import MailAdmin, { MailLogAdmin } from "./admin/MailAdmin";
import MailTemplatesAdmin from "./admin/MailTemplatesAdmin";
import LlmAdmin from "./admin/LlmAdmin";
import PrivacyAdmin from "./admin/PrivacyAdmin";
import UpdatesAdmin from "./admin/UpdatesAdmin";
import RoomsAdmin from "./admin/RoomsAdmin";
import OutlookAdmin from "./admin/OutlookAdmin";
import { confirmLeave } from "../dirtyGuard";
import SipAdmin from "./admin/SipAdmin";
import VideoAdmin from "./admin/VideoAdmin";
import LiveAdmin from "./admin/LiveAdmin";
import IpAccessAdmin from "./admin/IpAccessAdmin";
import { RoomGroupsAdmin } from "../components/RoomGroups";
import SecurityEventsAdmin from "./admin/SecurityEventsAdmin";
import WafAdmin from "./admin/WafAdmin";
import CaptchaAdmin from "./admin/CaptchaAdmin";
import NetTrustAdmin from "./admin/NetTrustAdmin";
import SettingsForm from "./admin/SettingsForm";
import StorageSyncAdmin from "./admin/StorageSyncAdmin";
import RestoreAdmin from "./admin/RestoreAdmin";
import StoragesAdmin from "./admin/StoragesAdmin";
import ConfigBackupAdmin from "./admin/ConfigBackupAdmin";
import CryptoAdmin from "./admin/CryptoAdmin";
import SigningAdmin from "./admin/SigningAdmin";
import SystemAdmin from "./admin/SystemAdmin";
import PerformanceAdmin from "./admin/PerformanceAdmin";
import NetworkAdmin from "./admin/NetworkAdmin";
import { AuditAdmin, MeetingsAdmin, RecordingsAdmin, UsersAdmin } from "./admin/Tables";
import TemplatesAdmin from "./admin/TemplatesAdmin";

interface Page { id: string; label: string; render: (go: (id: string) => void) => ReactNode }
interface Group { title: string; pages: Page[] }

/** Разделы сгруппированы по назначению: обзор, встречи, комнаты и пользователи, интеграции, безопасность, хранение и журналы, система. Идентификаторы разделов (адрес `/admin?tab=…`) не менять: на них ссылаются мастер настройки, меню и документация. */
const GROUPS: Group[] = [
  { title: "Обзор", pages: [
    { id: "system", label: "Обзор", render: (go) => <SystemAdmin onOpen={go} /> },
    { id: "system_tech", label: "Технические показатели", render: (go) => <SystemAdmin onOpen={go} view="tech" /> },
    { id: "performance", label: "Производительность", render: () => <PerformanceAdmin /> },
    { id: "clients", label: "Диагностика клиентов", render: () => <ClientDiagAdmin /> },
  ] },
  { title: "Встречи", pages: [
    { id: "meetings", label: "Встречи", render: () => <MeetingsAdmin /> },
    { id: "recordings", label: "Записи встреч", render: () => <RecordingsAdmin /> },
    { id: "protocol", label: "Протоколы: инструкции и режим", render: () => (
      <SettingsForm key="protocol" group="protocol" title="Инструкции и режим формирования протоколов" fields={protocolFields}
        intro="Что по умолчанию просит модель и когда документы создаются сами. Пользователь всегда видит инструкцию в окне «Сформировать протокол» и может её изменить." />) },
    { id: "templates", label: "Протоколы: общие шаблоны", render: () => <TemplatesAdmin /> },
  ] },
  { title: "Комнаты и пользователи", pages: [
    { id: "rooms", label: "Комнаты и доступ", render: () => <RoomsAdmin /> },
    { id: "room_groups", label: "Группы комнат", render: () => <RoomGroupsAdmin /> },
    { id: "users", label: "Пользователи", render: () => <UsersAdmin /> },
    { id: "login_access", label: "Кто может входить", render: (go) => <LoginAccessAdmin onOpen={go} /> },
    { id: "access", label: "Администраторы сервера", render: () => <AccessAdmin /> },
    { id: "profile_policy", label: "Правка профиля", render: () => (
      <SettingsForm key="profile_policy" group="profile_policy" title="Что пользователь может изменить в личном кабинете" fields={profilePolicyFields}
        intro="Правка пользователя сильнее данных каталога: вход и «обновить из AD» её не перезаписывают, а кнопка «Восстановить из LDAP» возвращает значение каталога. Все правки записываются в журнал аудита." />) },
  ] },
  { title: "Интеграции", pages: [
    { id: "ldap", label: "Каталог: подключения LDAP/AD", render: (go) => <LdapAdmin onOpen={go} /> },
    { id: "ca", label: "Каталог: сертификаты (CA)", render: () => <CaAdmin /> },
    { id: "mail", label: "Почта: сервер SMTP", render: (go) => <MailAdmin onOpen={go} /> },
    { id: "asr", label: "Распознавание речи (ASR)", render: () => <AsrModelsAdmin /> },
    { id: "llm", label: "Языковая модель (LLM)", render: () => <LlmAdmin /> },
    { id: "anon", label: "Обезличивание", render: () => <PrivacyAdmin /> },
    { id: "storages", label: "Файловые хранилища", render: (go) => <StoragesAdmin onOpen={go} /> },
    { id: "outlook", label: "Microsoft Outlook", render: () => <OutlookAdmin /> },
    { id: "sip", label: "SIP-телефония", render: () => <SipAdmin /> },
    { id: "sip_policy", label: "Политика телефонии", render: () => (
      <SettingsForm key="sip_policy" group="sip_policy" title="Политика телефонии: ограничения и журнал вызовов" fields={sipPolicyFields}
        intro="Ограничения действуют на звонки из комнат и на входящие вызовы. Профили, порты и проверка АТС — в разделе «SIP-телефония»." />) },
    { id: "video", label: "Видеозапись", render: () => <VideoAdmin fields={videoFields} /> },
    { id: "live", label: "Трансляции", render: () => <LiveAdmin fields={liveFields} /> },
    { id: "bitrix24", label: "Bitrix24 (профили)", render: () => <Bitrix24Admin /> },
    { id: "public_api", label: "Публичный API", render: () => <PublicApiAdmin /> },
  ] },
  { title: "Windows-клиент", pages: [
    { id: "desktop_signing", label: "Подпись и корпоративные сборки", render: () => <SigningAdmin /> },
  ] },
  { title: "Безопасность", pages: [
    { id: "auth_security", label: "Вход и сеансы", render: () => (<>
      <SettingsForm key="auth_security" group="auth_security" title="Вход и сеансы: второй фактор, число входов, приложение" fields={authSecurityFields}
        intro="Потерял телефон с кодами — сбросьте второй фактор в «Пользователях»; локальному администратору — admin-reset на сервере." />
      <MultifactorAdmin /></>) },
    { id: "security_events", label: "События и блокировки", render: () => <SecurityEventsAdmin /> },
    { id: "security_blocks", label: "Заблокированные адреса", render: () => <SecurityEventsAdmin initialTab="blocks" key="blocks" /> },
    { id: "login_protection", label: "Защита входа от перебора", render: () => (
      <SettingsForm key="login_protection" group="login_protection" title="Защита входа от перебора паролей" fields={loginProtectionFields}
        intro="Серверные счётчики по учётной записи, по IP-адресу, по их паре и по общей интенсивности запросов; состояние хранится в Redis, поэтому закрытие браузера, режим инкогнито, очистка cookie, смена User-Agent и перезапуск не сбрасывают защиту. Реакции нарастают: CAPTCHA → замедление → защита каталога → временная блокировка адреса. Учётная запись целиком не блокируется. Пороги CAPTCHA — в разделе «CAPTCHA»." />) },
    { id: "captcha", label: "CAPTCHA", render: () => <CaptchaAdmin intro="Локальная проверка без внешних сервисов. По умолчанию — картинка с символами: после заданного числа неудачных попыток сервер не принимает вход без правильно введённых символов. Защищает вход, вход гостя по ссылке и создание временной переговорки. CAPTCHA — не единственная защита: перебор ограничивается и без неё." /> },
    { id: "waf", label: "Защита веб-приложения (WAF)", render: () => <WafAdmin /> },
    { id: "security_log", label: "Хранение журнала безопасности", render: () => (
      <SettingsForm key="security_log" group="security_log" title="Хранение событий безопасности" fields={securityLogFields}
        intro="Сколько хранить события раздела «События и блокировки» и сколько строк оставлять максимум. Старые записи удаляются автоматически раз в час. Пароли, токены и cookie в журнал не попадают." />) },
    { id: "ip_access", label: "Доверенные подсети", render: () => <IpAccessAdmin /> },
    { id: "net_trust", label: "Сеть и IP-адреса (прокси, WAF)", render: () => <NetTrustAdmin /> },
    { id: "crypto", label: "Шифрование хранилища", render: () => <CryptoAdmin /> },
    { id: "audit", label: "Журнал аудита", render: () => <AuditAdmin /> },
  ] },
  { title: "Хранение и журналы", pages: [
    { id: "storage", label: "Хранилище документов встреч", render: () => (
      <SettingsForm key="storage" group="storage" title="Хранилище протоколов и материалов" fields={storageFields} testable
        intro="Куда складываются стенограммы, протоколы, переписка и схемы доски. Выберите хранилище из раздела «Файловые хранилища» — подпапки создаются автоматически." />) },
    { id: "audio_storage", label: "Хранилище аудиозаписей", render: () => (
      <SettingsForm key="audio_storage" group="audio_storage" title="Хранилище аудиозаписей" fields={audioStorageFields} testable
        intro="Отдельное место для звука встреч — так большие файлы не смешиваются с протоколами. Выберите хранилище из раздела «Файловые хранилища»." />) },
    { id: "chats", label: "Корпоративные чаты", render: () => (
      <SettingsForm key="chats" group="chats" title="Корпоративные чаты" fields={chatsFields}
        intro="Личные и групповые переписки сотрудников. Вложения подчиняются правилам раздела «Хранилище вложений чата» (размер, типы, хранилище). Тексты переписки в технические журналы не пишутся." />) },
    { id: "chat_files", label: "Хранилище вложений чата", render: () => (
      <SettingsForm key="chat_files" group="chat_files" title="Вложения чата" fields={chatFilesFields} testable
        intro="Файлы и картинки в чате встречи и в корпоративных чатах: размер, допустимые типы и место хранения (общее хранилище, в том числе SMB)." />) },
    { id: "storage_sync", label: "Целостность хранилищ", render: () => <StorageSyncAdmin /> },
    { id: "restore", label: "Восстановление материалов", render: () => <RestoreAdmin /> },
    { id: "journal", label: "Журнал событий", render: (go) => <JournalAdmin onOpenSettings={() => go("journal_settings")} /> },
    { id: "journal_settings", label: "Хранение журнала", render: () => (
      <SettingsForm key="journal" group="journal" title="Хранение журнала событий" fields={journalFields} testable
        intro="Сколько хранить записи, нужно ли держать их в базе сервера и куда дублировать во внешнее хранилище (диск или сетевой ресурс), чтобы не занимать место на сервере." />) },
    { id: "mail_log", label: "Почта: журнал отправки", render: () => <MailLogAdmin /> },
  ] },
  { title: "Система", pages: [
    { id: "network", label: "Сетевая доступность", render: () => <NetworkAdmin /> },
    { id: "updates", label: "Обновления и версии", render: (go) => <UpdatesAdmin onOpen={go} /> },
    { id: "config_backup", label: "Резервная копия конфигурации", render: () => <ConfigBackupAdmin /> },
    { id: "general", label: "Общие настройки", render: () => <SettingsForm key="general" group="general" title="Общие настройки" fields={generalFields} /> },
    { id: "site", label: "Настройки сайта", render: () => <SiteAdmin /> },
    { id: "privacy", label: "Конфиденциальность и cookie", render: () => (
      <SettingsForm key="privacy" group="privacy" title="Конфиденциальность и cookie" fields={privacyFields}
        intro="Тексты для страницы входа и страницы «Обработка данных» (открывается без входа и по ссылке «Подробнее»). Юридические формулировки в приложении не зашиты — заполните их по правилам вашей организации. Используются только технические cookie." /> ) },
    { id: "screen", label: "Демонстрация экрана", render: () => <SettingsForm key="screen" group="screen" title="Демонстрация экрана" fields={screenFields} intro="Качество и поведение показа экрана для всех комнат, где он разрешён." /> },
    { id: "mail_policy", label: "Почта: правила рассылки", render: () => (
      <SettingsForm key="mail_policy" group="mail_policy" title="Правила рассылки материалов встреч" fields={mailPolicyFields}
        intro="Глобальные ограничения. Руководитель комнаты выбирает только, какие материалы и кому отправлять (в «Настройки комнаты» → «Автоотправка»); адреса сервера и пароль ему не показываются." />) },
    { id: "mail_templates", label: "Почта: шаблоны писем", render: () => <MailTemplatesAdmin /> },
  ] },
];

/** Дополнительные слова для поиска по меню: технические названия остаются в подсказках, а не в названиях разделов. */
const KEYWORDS: Record<string, string> = {
  updates: "обновление сервер версия docker containerd резервная копия базы резервные копии бэкап backup восстановление дамп",
  restore: "восстановление найти материалы перенос хранилища записи стенограммы протоколы паспорт manifest сканирование диск потерялись не отображаются",
  network: "порты межсетевой экран firewall nat udp tcp livekit публикация интернет reverse proxy turn stun доступность сеть",
  config_backup: "экспорт импорт настройки перенос восстановление архив бэкап пароль секреты", system: "состояние здоровье сервисы проблемы", system_tech: "cpu память ядро asr rtf тайминги обслуживание очистка", ldap: "active directory ad ldaps домен каталог", ca: "сертификат ssl tls корневой",
  crypto: "шифрование ключи aes хранилище чат стенограммы мастер-ключ", desktop_signing: "windows приложение клиент подпись сертификат code signing authenticode msi exe установщик gpo ad cs обновления", outlook: "outlook календарь надстройка office exchange приглашение расписание манифест", profile_policy: "профиль правка редактирование поля ldap должность телефон", captcha: "капча captcha перебор бот защита altcha картинка", login_protection: "перебор пароль блокировка ip защита входа брутфорс замедление nat", security_events: "события безопасности журнал блокировки неудачные входы отчёт заблокированные ip", security_blocks: "заблокированные адреса снять блокировку разблокировать вручную ip", waf: "waf межсетевой экран правила наблюдение защита сканирование sql xss инъекции owasp", security_log: "хранение событий безопасности срок размер", ip_access: "доверенные подсети разрешённые ip адреса сети cidr ограничить доступ firewall allowlist whitelist", net_trust: "ip адрес клиента прокси waf x-forwarded-for reverse proxy доверенные заголовок cloudflare", auth_security: "multifactor мультифактор push 2fa totp двухфакторная аутентификация код приложение qr резервные коды", login_access: "группы вход доступ ldap", access: "администратор права роли", storages: "smb cifs сетевая папка каталог nas", storage_sync: "сверка целостность хранилище",
  mail: "smtp почта письма сервер", mail_policy: "рассылка вложения получатели", llm: "модель языковая api ключ openai подключение", asr: "whisper распознавание речи транскрибация", anon: "обезличивание персональные данные пароли секреты словари профили лаборатория",
  public_api: "ключи токены интеграции rest webhook scopes права swagger openapi", video: "видеозапись egress mp4 запись видео экран качество 720p 1080p квота", sip: "телефония asterisk звонок атс инструкция порты rtp журнал вызовов", sip_policy: "телефония политика лимит звонков запрещённые направления перебор", bitrix24: "битрикс портал должность подразделение фото аватарка сотрудники профиль webhook", journal: "события ошибки лог", audit: "аудит действия", privacy: "cookie данные политика", site: "название логотип favicon цвет тема оформление брендинг организация контакты поддержка документы политика согласие соглашение персональные данные", screen: "показ экрана трансляция", users: "учётные записи сотрудники", rooms: "переговорки комнаты ссылки", room_groups: "группы комнат подразделения отделы департаменты владельцы операторы папки главная",
};

const normalize = (text: string) => text.toLowerCase().replace(/ё/g, "е");
const pages = GROUPS.flatMap((g) => g.pages.map((p) => ({
  ...p, group: g.title,
  title: normalize(p.label),
  keywords: normalize(`${p.label} ${KEYWORDS[p.id] ?? ""}`),
})));
const ids = pages.map((p) => p.id);

/** Совпадения в названии важнее служебных слов и названия группы. Enter открывает первый результат. */
export function findSections(query: string) {
  const needle = normalize(query.trim());
  if (!needle) return null;
  const words = needle.split(/\s+/);
  const matches = (text: string) => words.every((word) => text.includes(word));
  return pages.flatMap((page) => {
    if (!matches(page.keywords + " " + normalize(page.group))) return [];
    const rank = page.title.startsWith(needle) ? 0 : matches(page.title) ? 1 : matches(page.keywords) ? 2 : 3;
    return [{ ...page, rank }];
  }).sort((a, b) => a.rank - b.rank);
}

export default function AdminPage({ version }: { version: string }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [tab, setTab] = useState(() => tabFromSearch(location.search, ids) ?? (() => { const t = sessionStorage.getItem("adminTab"); return t && ids.includes(t) ? t : "system"; })());
  const [collapsed, setCollapsed] = useState<Set<string>>(() => initialCollapsed(GROUPS.map((g) => g.title), pages.find((p) => p.id === tab)?.group));
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState(0);
  const found = findSections(q);
  const result = found?.[selected];
  const toggle = useRef<HTMLButtonElement>(null);
  const focusSearch = useFocusOnMount<HTMLDivElement>();
  const search = (value: string) => { setQ(value); setSelected(0); };
  const [navOpen, setNavOpen] = useState(false);                     // узкий экран: список разделов свёрнут в одну кнопку с названием текущего
  const setGroups = (s: Set<string>) => { setCollapsed(s); saveCollapsed(s); };
  // переход к странице (из мастера настройки, верхнего меню) раскрывает её раздел, чтобы пункт не оказался скрытым
  const pick = (t: string, fromUrl = false) => {
    if (t !== tab && !confirmLeave()) return;
    if (navOpen) toggle.current?.focus({ preventScroll: true });
    setNavOpen(false);
    search("");
    setTab(t);
    if (t !== tab) window.scrollTo(0, 0);
    if (!fromUrl && t !== tab) {
      const params = new URLSearchParams(location.search);
      params.set("tab", t);
      params.delete("focus");
      navigate({ search: params.toString() }, { replace: true });
    }
    try { sessionStorage.setItem("adminTab", t); } catch { /* ignore */ }
    const group = pages.find((p) => p.id === t)?.group;
    if (group && collapsed.has(group)) setGroups(toggleGroup(collapsed, group));
  };
  // переход из мастера первоначальной настройки (страница могла быть уже открыта)
  useEffect(() => {
    const on = (e: Event) => { const t = (e as CustomEvent<string>).detail; if (ids.includes(t)) pick(t); };
    window.addEventListener("admin:goto", on);
    return () => window.removeEventListener("admin:goto", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, location.search, navOpen, collapsed]);
  // переход из верхнего меню (/admin?tab=…) при уже открытой странице
  useEffect(() => {
    const t = tabFromSearch(location.search, ids);
    if (t) pick(t, true);
    const f = new URLSearchParams(location.search).get("focus");
    if (f && /^[\w-]{1,80}$/.test(f)) focusAnchor(f);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.search]);
  // число состояний, требующих действия (критичные и предупреждения) — значком у «Обзора» в меню
  const [attn, setAttn] = useState(0);
  useEffect(() => {
    const f = () => api.admin.attention().then((a) => setAttn(a.counts.critical + a.counts.warning)).catch(() => undefined);
    void f(); const t = window.setInterval(f, 60000); return () => window.clearInterval(t);
  }, []);
  const page = pages.find((p) => p.id === tab);
  // прокрутка меню сохраняется при уходе со страницы администрирования и возврате; выбранный пункт всегда в видимой области меню
  const navRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const n = navRef.current;
    if (!n) return;
    try { n.scrollTop = Number(sessionStorage.getItem("adminNavScroll") || 0); } catch { /* без сохранённого положения */ }
    const save = () => { try { sessionStorage.setItem("adminNavScroll", String(Math.round(n.scrollTop))); } catch { /* не запомнится */ } };
    n.addEventListener("scroll", save, { passive: true });
    return () => n.removeEventListener("scroll", save);
  }, []);
  useEffect(() => {
    const n = navRef.current;
    const a = n?.querySelector<HTMLElement>(found ? '[aria-selected="true"]' : '[aria-current="page"]');
    if (!n || !a) return;
    const nr = n.getBoundingClientRect(), ar = a.getBoundingClientRect();                    // только внутри меню: scrollIntoView прокрутил бы и страницу
    if (ar.top < nr.top) n.scrollTop -= nr.top - ar.top + 8;
    else if (ar.bottom > nr.bottom) n.scrollTop += ar.bottom - nr.bottom + 8;
  }, [tab, q, selected, navOpen]);
  return (
    <section>
      <div className="admin-title"><h1>Администрирование</h1><span className="muted small">Версия: {version || "—"}</span></div>
      <div className="admin-layout">
        <nav className={`admin-nav ${navOpen ? "nav-open" : ""}`} aria-label="Разделы администрирования"
          onKeyDown={(e) => {
            if (e.key !== "Escape" || e.nativeEvent.isComposing) return;
            if (q) { e.preventDefault(); search(""); }
            else if (navOpen) { setNavOpen(false); toggle.current?.focus(); }
          }}>
          <button type="button" ref={toggle} className="nav-toggle" aria-expanded={navOpen} onClick={() => setNavOpen((o) => !o)}>
            <span className="muted small">Раздел</span>{page && <Icon name={ADMIN_ICONS[page.id]} size={18} className="nav-ico" />}<b>{page?.label ?? "—"}</b><Icon name="chevronD" size={16} className="chev" />
          </button>
          <div className="nav-toolbar" ref={navOpen ? focusSearch : undefined}>
            <div className="nav-query">
              <Icon name="search" size={16} />
              <input type="search" className="nav-search" placeholder="Найти раздел" aria-label="Поиск по разделам администрирования"
                role="combobox" aria-autocomplete="list" aria-expanded={!!found?.length} aria-controls={found?.length ? "nav-matches" : undefined}
                aria-activedescendant={result ? `nav-match-${result.id}` : undefined}
                value={q} onChange={(e) => search(e.target.value)}
                onKeyDown={(e) => {
                  if (!found || !result || e.nativeEvent.isComposing) return;
                  if (e.key === "Enter") { e.preventDefault(); pick(result.id); }
                  if (e.key === "ArrowUp" || e.key === "ArrowDown") {
                    e.preventDefault();
                    setSelected(nextIndex(e.key, selected, found.length) ?? selected);
                  }
                }} />
            </div>
            {!found && <div className="nav-tools" role="group" aria-label="Все разделы меню">
              <button type="button" className="icon-btn" onClick={() => setGroups(expandAll())} title="Развернуть все разделы" aria-label="Развернуть все разделы"><Icon name="expandAll" size={16} /></button>
              <button type="button" className="icon-btn" onClick={() => setGroups(collapseAll(GROUPS.map((g) => g.title)))} title="Свернуть все разделы" aria-label="Свернуть все разделы"><Icon name="collapseAll" size={16} /></button>
            </div>}
          </div>
          <div className="nav-list" ref={navRef}>
            {found && <div role="status" className={found.length ? "sr-only" : "nav-empty muted"}>
              {found.length ? `Найдено разделов: ${found.length}` : "Разделов не найдено. Попробуйте другое название или аббревиатуру, например SMTP."}
            </div>}
            {!!found?.length && <div id="nav-matches" className="nav-found" role="listbox" aria-label="Найденные разделы">
              {found.map((x, i) => <button key={x.id} id={`nav-match-${x.id}`} type="button" role="option" tabIndex={-1}
                aria-selected={selected === i} aria-current={tab === x.id ? "page" : undefined} onMouseDown={(e) => e.preventDefault()} onClick={() => pick(x.id)}>
                <Icon name={ADMIN_ICONS[x.id]} size={18} className="nav-ico" /><span className="nav-label">{x.label}<span className="muted small nav-sub">{x.group}</span></span>
              </button>)}
            </div>}
            {!found && GROUPS.map((g, gi) => {
              const open = !collapsed.has(g.title);
              return (
                <div key={g.title} className={`nav-group ${open ? "open" : ""}`}>
                  <h2><button type="button" className="nav-head" aria-expanded={open} aria-controls={`navg-${gi}`} onClick={() => setGroups(toggleGroup(collapsed, g.title))}
                              title={open ? "Свернуть раздел" : "Развернуть раздел"}><Icon name="chevronD" size={14} className="chev" /><span>{g.title}</span></button></h2>
                  <div id={`navg-${gi}`} className="nav-items" hidden={!open}>
                    {g.pages.map((p) => <button key={p.id} className={tab === p.id ? "active" : ""} aria-current={tab === p.id ? "page" : undefined} onClick={() => pick(p.id)}>
                      <Icon name={ADMIN_ICONS[p.id]} size={18} className="nav-ico" /><span className="nav-label">{p.label}</span>{p.id === "system" && attn > 0 && <span className="nav-badge" aria-label={`требует внимания: ${attn}`}>{attn}</span>}</button>)}
                  </div>
                </div>
              );
            })}
          </div>
        </nav>
        <div style={{ minWidth: 0 }}>
          {ADMIN_DOCS[tab] && <p className="admin-doc"><a href={helpUrl(ADMIN_DOCS[tab])} target="_blank" rel="noopener noreferrer">Инструкция к этому разделу</a></p>}
          {page?.render(pick)}
        </div>
      </div>
    </section>
  );
}
