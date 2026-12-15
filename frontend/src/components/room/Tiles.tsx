import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { netDetail, netLabel, type NetShown, type RecvStats } from "../../quality/tileNet";
import { Participant, Track } from "livekit-client";
import { Icon } from "../Icons";
import { useContextMenu, type MenuItem } from "../ContextMenu";
import { api } from "../../api";
import { copyText } from "../../util";
import { IDENTITY, clampView, panBy, percent, rescaleView, wheelFactor, zoomAt, type Size, type View } from "../../screenZoom";
import { videoPoint, wheelUnits, type RcInput } from "../../remoteControl";

export interface PView {
  identity: string; name: string; local: boolean; mic: boolean; cam: boolean; screen: boolean; speaking: boolean; participant: Participant;
  /** Участнику дано слово (презентационная комната) / участник — руководитель комнаты. */
  floor?: boolean; leader?: boolean;
  /** Поднята рука; номер в очереди (1 — раньше всех). */
  hand?: boolean; handOrder?: number;
  /** Качество связи участника до медиасервера (сглаженное, quality/tileNet.ts); netKey — для сравнения без лишних перерисовок. */
  net?: NetShown; netKey?: string;
}

/** Действия руководителя над участником; нет обработчика — нет и пункта меню. Права всё равно проверяет сервер. */
export interface TileActions {
  presentation: boolean;
  onMute?: (p: PView) => void;
  onFloor?: (p: PView, granted: boolean) => void;
  onKick?: (p: PView) => void;
  /** Опустить руку участнику (руководитель). */
  onLowerHand?: (p: PView) => void;
  onStopCamera?: (p: PView) => void;
  /** Остановить показ экрана; block — и запретить повторный показ до конца встречи. */
  onStopShare?: (p: PView, block: boolean) => void;
  onAllowShare?: (p: PView) => void;
  /** Кому в этой встрече запрещён показ экрана (известно по событиям встречи). */
  shareBlocked?: ReadonlySet<string>;
}

/** Пункты модерации — одни и те же в меню плитки участника и плитки его экрана (единый список, без второго меню). */
export function moderationItems(p: PView, a: TileActions | undefined, only?: "screen"): MenuItem[] {
  if (!a || p.local) return [];
  const blocked = !!a.shareBlocked?.has(p.identity);
  const share: MenuItem[] = [
    { id: "stopshare", label: "Остановить показ экрана", icon: "screenStop", hidden: !(a.onStopShare && p.screen), onSelect: () => a.onStopShare?.(p, false) },
    { id: "blockshare", label: "Остановить и запретить показ", icon: "screenStop", danger: true, hidden: !(a.onStopShare && !p.leader && !blocked && (p.screen || !only)),
      confirm: `Запретить участнику «${p.name}» показывать экран до конца встречи? Снять запрет можно в этом же меню.`, onSelect: () => a.onStopShare?.(p, true) },
    { id: "allowshare", label: "Разрешить показ экрана", icon: "screen", hidden: !(a.onAllowShare && blocked), onSelect: () => a.onAllowShare?.(p) },
  ];
  if (only === "screen") return share;
  return [
    { id: "floor", label: p.floor ? "Забрать слово" : "Дать слово", icon: "hand", hidden: !(a.presentation && a.onFloor && !p.leader), onSelect: () => a.onFloor?.(p, !p.floor) },
    { id: "hand", label: "Снять поднятую руку", icon: "hand", hidden: !(a.onLowerHand && p.hand), onSelect: () => a.onLowerHand?.(p) },
    { id: "mute", label: "Выключить микрофон", icon: "micOff", hidden: !(a.onMute && p.mic), onSelect: () => a.onMute?.(p) },
    { id: "stopcam", label: "Выключить камеру", icon: "videoOff", hidden: !(a.onStopCamera && p.cam), onSelect: () => a.onStopCamera?.(p) },
    ...share,
    { id: "kick", label: "Удалить из встречи", icon: "userx", danger: true, hidden: !(a.onKick && !p.leader), confirm: `Удалить «${p.name}» из встречи?`, onSelect: () => a.onKick?.(p) },
  ];
}

/** Полный экран и «картинка в картинке» для конкретной плитки (видео не переносится — браузер разворачивает тот же элемент). */
export function toggleFullscreen(el: Element | null | undefined) {
  if (!el) return;
  if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
  else void (el as HTMLElement).requestFullscreen?.().catch(() => undefined);
}
export const pipSupported = () => typeof document !== "undefined" && !!(document as Document & { pictureInPictureEnabled?: boolean }).pictureInPictureEnabled;
export function togglePip(video: HTMLVideoElement | null | undefined) {
  if (!video) return;
  const d = document as Document & { pictureInPictureElement?: Element | null; exitPictureInPicture?: () => Promise<void> };
  if (d.pictureInPictureElement === video) void d.exitPictureInPicture?.().catch(() => undefined);
  else void (video as HTMLVideoElement & { requestPictureInPicture?: () => Promise<unknown> }).requestPictureInPicture?.().catch(() => undefined);
}

export function VideoTile({ p, source, className = "video", onSize }: {
  p: Participant; source: Track.Source; className?: string; onSize?: (w: number, h: number) => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const track = p.getTrackPublication(source)?.track;
  useEffect(() => {
    const el = ref.current;
    if (!el || !track) return;
    track.attach(el);
    const report = () => onSize?.(el.videoWidth, el.videoHeight);
    el.addEventListener("resize", report);
    el.addEventListener("loadedmetadata", report);
    return () => { el.removeEventListener("resize", report); el.removeEventListener("loadedmetadata", report); track.detach(el); };
  }, [track, onSize]);
  return track ? <video ref={ref} autoPlay playsInline muted={p.isLocal} className={className} /> : null;
}

/** Состояние устройства — текстом и цветом, а не только иконкой: видно издалека и без подсказок. */
/** Индикатор микрофона: контейнер фиксированного размера (28×28), внутри меняется только состояние — размер строки при речи не меняется. */
/** Значок качества связи на плитке: полоски как у мобильной сети, «нет связи» — перечёркнутый. Подробности — по наведению или нажатию; приём у этого браузера
 *  считается только тогда (один вызов getStats по дорожкам участника), фоновой нагрузки нет. */
function NetBars({ p, own }: { p: PView; own?: { rttMs?: number; lossPct?: number } | null }) {
  const [recv, setRecv] = useState<RecvStats | null>(null);
  const [open, setOpen] = useState<{ right: number; bottom: number } | null>(null);
  const ref = useRef<HTMLSpanElement>(null);
  const { net: s } = p;
  // подсказка — в document.body: плитка обрезает содержимое (overflow: hidden), а ячейки сцены сдвигаются transform, поэтому fixed внутри них не помогает
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => { if (!(e instanceof KeyboardEvent) || e.key === "Escape") setOpen(null); };
    const t = setTimeout(() => document.addEventListener("click", close), 0);
    document.addEventListener("keydown", close);
    window.addEventListener("resize", close);
    return () => { clearTimeout(t); document.removeEventListener("click", close); document.removeEventListener("keydown", close); window.removeEventListener("resize", close); };
  }, [open]);
  const toggle = () => setOpen((o) => {
    if (o) return null;
    const r = ref.current?.getBoundingClientRect();
    return r ? { right: Math.max(8, window.innerWidth - r.right), bottom: window.innerHeight - r.top + 6 } : null;
  });
  const probe = async () => {
    if (p.local) return;
    try {
      let lost = 0, got = 0, jitter = 0, n = 0;
      for (const pub of p.participant.trackPublications.values()) {
        const t = pub.track as unknown as { getReceiverStats?: () => Promise<{ packetsLost?: number; packetsReceived?: number; jitter?: number } | undefined> } | undefined;
        const st = await t?.getReceiverStats?.();
        if (!st) continue;
        lost += st.packetsLost ?? 0; got += st.packetsReceived ?? 0; jitter += (st.jitter ?? 0) * 1000; n++;
      }
      setRecv(n ? { lossPct: got + lost > 0 ? (lost / (got + lost)) * 100 : 0, jitterMs: jitter / n } : null);
    } catch { setRecv(null); }
  };
  const text = netDetail(s, recv, p.local ? own ?? null : null);
  const lvl = s?.lost ? -1 : s?.level ?? 0;
  const tone = lvl === -1 ? "lost" : lvl >= 3 ? "ok" : lvl === 2 ? "warn" : lvl === 1 ? "bad" : "none";
  return (
    <span ref={ref} className={`tile-net net-${tone}`} title={open ? undefined : text} role="img" aria-label={netLabel(s)} tabIndex={0}
          onMouseEnter={() => void probe()} onFocus={() => void probe()}
          onClick={(e) => { e.stopPropagation(); void probe(); toggle(); }} onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter" || e.key === " ") { e.preventDefault(); void probe(); toggle(); } }}>
      <svg viewBox="0 0 16 14" width="16" height="14" aria-hidden>
        {[0, 1, 2, 3].map((i) => <rect key={i} x={i * 4} y={11 - i * 3} width="3" height={3 + i * 3} rx="0.7" className={lvl > i ? "on" : "off"} />)}
        {lvl === -1 && <path d="M1 1 15 13" className="cut" />}
      </svg>
      {open && createPortal(<span className="tile-net-pop" role="status" style={{ right: open.right, bottom: open.bottom }}>{text}</span>, document.body)}
    </span>
  );
}

function MicIndicator({ on, speaking, name }: { on: boolean; speaking: boolean; name: string }) {
  const text = on ? (speaking ? "говорит" : "микрофон включён") : "без звука";
  return (
    <span className={`mic-ind ${on ? "on" : "off"} ${on && speaking ? "speaking" : ""}`} role="img" aria-label={`${name}: ${text}`} title={text}>
      <i className="mic-ring" aria-hidden />
      <Icon name={on ? "mic" : "micOff"} size={15} />
    </span>
  );
}

function State({ on, onText, offText, kind }: { on: boolean; onText: string; offText: string; kind: "mic" | "cam" }) {
  return <span className={`state ${kind} ${on ? "on" : "off"}`} title={on ? onText : offText}><span aria-hidden>{kind === "mic" ? (on ? "🎙" : "🔇") : on ? "📷" : "🚫"}</span> {on ? onText : offText}</span>;
}

export function ParticipantTile({ p, compact, actions, onCard, meetingId, avatarUrl, localMuted, onLocalMute, stageItems, onOpen, own }: {
  /** Свои замеры (для своей плитки): задержка и потери исходящего потока. */
  own?: { rttMs?: number; lossPct?: number } | null;
  p: PView; compact?: boolean; actions?: TileActions; onCard?: (p: PView) => void; meetingId?: string; avatarUrl?: string; localMuted?: boolean; onLocalMute?: (identity: string) => void;
  /** Пункты сцены (крупно, закрепить, показать всем…) — от владельца раскладки. */
  stageItems?: () => MenuItem[];
  /** Двойной клик / Alt+Enter: открыть крупно или вернуть. */
  onOpen?: () => void;
}) {
  const [avFailed, setAvFailed] = useState(false);
  const { onContextMenu, node: ctxNode, openAt } = useContextMenu();
  const [flash, setFlash] = useState("");
  const say = (t: string) => { setFlash(t); window.setTimeout(() => setFlash(""), 2200); };
  // Одно меню на всё: правая кнопка и «⋯» открывают один и тот же список (недоступное этому пользователю не показывается; права проверяет сервер).
  const items = (): MenuItem[] => [
    { id: "card", label: "Открыть карточку", icon: "user", hidden: !onCard || p.local, onSelect: () => onCard?.(p) },
    ...(stageItems?.() ?? []),
    { id: "lmute", label: localMuted ? "Включить звук для себя" : "Заглушить для себя", icon: localMuted ? "mic" : "micOff", hidden: p.local || !onLocalMute, onSelect: () => onLocalMute?.(p.identity) },
    { id: "mention", label: "Упомянуть в чате", icon: "chat", hidden: p.local, onSelect: () => window.dispatchEvent(new CustomEvent("pg:mention", { detail: p.name })) },
    { id: "name", label: "Копировать ФИО", icon: "copy", onSelect: () => void copyText(p.name).then((ok) => say(ok ? "ФИО скопировано" : "Не удалось скопировать")) },
    { id: "mail", label: "Копировать e-mail", icon: "copy", hidden: !meetingId || p.local,
      onSelect: () => void api.participantCard(meetingId!, p.identity).then((c) => (c.email ? copyText(c.email).then((ok) => say(ok ? "E-mail скопирован" : "Не удалось скопировать")) : say("E-mail не указан"))).catch(() => say("Карточка недоступна")) },
    ...moderationItems(p, actions),
  ];
  const initials = p.name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("") || "?";
  const openMenu = (e: React.MouseEvent) => {
    e.stopPropagation();
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    openAt(r.left, r.bottom + 4, items());
  };
  const manageable = !!actions && !p.local && moderationItems(p, actions).some((i) => !i.hidden);
  return (
    <div onContextMenu={onContextMenu(items)} className={`tile ${p.speaking ? "speaking" : ""} ${compact ? "compact" : ""} ${p.floor ? "has-floor" : ""} ${manageable ? "manageable" : ""}`} title={p.name}
         onClick={onCard ? () => onCard(p) : undefined} onDoubleClick={onOpen ? (e) => { e.stopPropagation(); onOpen(); } : undefined}
         role={onCard ? "button" : undefined} tabIndex={onCard || onOpen ? 0 : undefined}
         onKeyDown={(e) => {
           if (e.target !== e.currentTarget) return;
           if (onOpen && e.key === "Enter" && e.altKey) { e.preventDefault(); onOpen(); }
           else if (onCard && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onCard(p); }
         }}>
      {localMuted && <span className="tile-lmute" title="Вы заглушили этого участника только для себя — остальные его слышат" role="img" aria-label="Заглушён для вас"><Icon name="micOff" size={14} /></span>}
      {p.hand && <span className="tile-hand" title={p.handOrder ? `Поднял руку (в очереди: ${p.handOrder})` : "Поднял руку"} role="img" aria-label="Поднята рука"><Icon name="hand" size={16} />{p.handOrder ? <b>{p.handOrder}</b> : null}</span>}
      <VideoTile p={p.participant} source={Track.Source.Camera} />
      {!p.cam && <div className="avatar" aria-hidden>{avatarUrl && !avFailed ? <img src={avatarUrl} alt="" draggable={false} onError={() => setAvFailed(true)} /> : initials}</div>}
      {(p.floor || p.leader) && (
        <span className={`tile-role ${p.floor ? "floor" : "leader"}`} title={p.floor ? "Участнику дано слово" : "Руководитель комнаты"}>
          {p.floor ? <><Icon name="hand" size={14} /> Слово</> : "Руководитель"}
        </span>
      )}
      <button type="button" className="tile-more" onClick={openMenu} onDoubleClick={(e) => e.stopPropagation()} title={`Действия: ${p.name}`} aria-label={`Действия с участником ${p.name}`} aria-haspopup="menu">
        <Icon name="more" size={18} />
      </button>
      {ctxNode}
      {flash && <span className="tile-flash" role="status">{flash}</span>}
      <div className="tile-foot">
        <span className="tile-name">{p.name}{p.local ? " (вы)" : ""}</span>
        <MicIndicator on={p.mic} speaking={p.speaking} name={p.name} />
        <NetBars p={p} own={own} />
        {!compact && <State kind="cam" on={p.cam} onText="камера" offText="камера выкл." />}
        {p.screen && <span className="state screen on" title="Показывает экран">🖥 экран</span>}
      </div>
    </div>
  );
}

/**
 * Главный элемент комнаты при показе экрана: максимально большая «сцена», полноэкранный режим, «вписать/заполнить» и масштабирование
 * как в просмотрщиках изображений: колесо мыши — приблизить/отдалить к точке под курсором, перетаскивание — сдвиг, «щипок» на сенсорном
 * экране, клавиши + − 0 и стрелки. Отдалить меньше исходного вида нельзя, приблизить — до предела из screenZoom.ts.
 */
/** Управление чужим экраном из панели сцены: запрос, ожидание ответа, ввод мыши и клавиатуры, пока разрешено. */
export interface ScreenControl { phase: "asking" | "active" | null; busy: boolean; request(): void; release(): void; input(e: RcInput): void }

export function ScreenStage({ p, big = true, items, onOpen, control }: {
  p: PView;
  control?: ScreenControl;
  /** Крупно (масштаб, панель управления) или в ленте/сетке (только подпись; клик — открыть крупно). Видео при смене не пересоздаётся. */
  big?: boolean;
  /** Пункты меню плитки экрана (правая кнопка и «⋯»). */
  items?: () => MenuItem[];
  onOpen?: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);          // область изображения: жесты, размер для масштаба
  const stageEl = useRef<HTMLDivElement>(null);      // вся сцена с панелью: она уходит на полный экран
  const { onContextMenu, node: ctxNode, openAt } = useContextMenu();
  const bigRef = useRef(big);
  bigRef.current = big;
  const [vsize, setVsize] = useState<Size>({ w: 0, h: 0 });
  const [stage, setStage] = useState<Size>({ w: 0, h: 0 });
  const [fill, setFill] = useState(false);
  const [view, setView] = useState<View>(IDENTITY);
  const [panning, setPanning] = useState(false);
  /** «На весь экран» там, где браузер не умеет разворачивать элемент (iPhone: Safari и приложение с главного экрана) — сцена поверх страницы. */
  const [max, setMax] = useState(false);
  const onSize = useCallback((w: number, h: number) => setVsize((o) => (o.w === w && o.h === h ? o : { w, h })), []);
  const size = vsize.w && vsize.h ? `${vsize.w}×${vsize.h}` : "";
  // актуальные значения для обработчиков событий (колесо вешается один раз, как не-passive слушатель)
  const geo = useRef({ view, stage, vsize, fill });
  geo.current = { view, stage, vsize, fill };
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const pinch = useRef(0);
  /** Идёт жест над изображением (два пальца или сдвиг приближенного): события не уходят выше — иначе сцена приняла бы их за свайп и сменила главный элемент. */
  const gesture = useRef(false);
  const prevStage = useRef<Size>({ w: 0, h: 0 });
  const driving = big && control?.phase === "active";
  const drivingRef = useRef(driving);
  drivingRef.current = driving;
  const controlRef = useRef(control);
  controlRef.current = control;
  const lastMove = useRef<{ t: number; timer: ReturnType<typeof setTimeout> | null; x: number; y: number }>({ t: 0, timer: null, x: -1, y: -1 });
  const held = useRef({ buttons: new Set<0 | 1 | 2>(), keys: new Set<string>() });
  // управление началось — исходный вид «вписать» (точки пересчитываются по картинке без полей); закончилось — отпустить всё, что держали
  useEffect(() => {
    if (driving) { setView(IDENTITY); setFill(false); return; }
    const h = held.current, c = controlRef.current;
    if (c) { for (const k of h.keys) c.input({ t: "k", c: k, d: false }); }
    h.keys.clear(); h.buttons.clear();
  }, [driving]);
  const point = (e: { clientX: number; clientY: number }) => {
    const v = box.current?.querySelector("video");
    return v ? videoPoint(e.clientX, e.clientY, v.getBoundingClientRect(), v.videoWidth, v.videoHeight) : null;
  };
  /** Движение — не чаще раза в 25 мс (последняя точка не теряется): канал не забивается, курсор у показывающего не отстаёт. */
  const sendMove = (pt: { x: number; y: number }) => {
    const m = lastMove.current;
    m.x = pt.x; m.y = pt.y;
    if (m.timer) return;
    const wait = 25 - (performance.now() - m.t);
    const fire = () => { m.timer = null; m.t = performance.now(); controlRef.current?.input({ t: "m", x: m.x, y: m.y }); };
    if (wait <= 0) fire(); else m.timer = setTimeout(fire, wait);
  };
  const rcButton = (e: React.PointerEvent) => (e.button === 1 ? 1 : e.button === 2 ? 2 : e.button === 0 ? 0 : null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setStage((o) => (o.w === el.clientWidth && o.h === el.clientHeight ? o : { w: el.clientWidth, h: el.clientHeight }));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [max]);
  // изменился размер сцены (поворот, полный экран) — в центре остаётся та же точка изображения; изменился кадр или режим — сдвиг пересчитывается
  useEffect(() => {
    const from = prevStage.current;
    prevStage.current = stage;
    setView((v) => (from.w && (from.w !== stage.w || from.h !== stage.h) ? rescaleView(v, from, stage, vsize, fill) : clampView(v, stage, vsize, fill)));
  }, [stage, vsize, fill]);
  useEffect(() => { if (!big) { setView(IDENTITY); setFill(false); setMax(false); } }, [big]);         // в ленте — всегда исходный вид
  useEffect(() => {
    if (!max) return;
    document.body.classList.add("screen-max-open");          // страница под сценой не прокручивается
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setMax(false); };
    window.addEventListener("keydown", esc);
    return () => { document.body.classList.remove("screen-max-open"); window.removeEventListener("keydown", esc); };
  }, [max]);

  const local = useCallback((e: { clientX: number; clientY: number }) => {
    const r = box.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }, []);
  const zoomBy = useCallback((factor: number, at?: { x: number; y: number }) => {
    const g = geo.current;
    const c = at ?? { x: g.stage.w / 2, y: g.stage.h / 2 };
    setView(zoomAt(g.view, factor, c.x, c.y, g.stage, g.vsize, g.fill));
  }, []);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!bigRef.current) return;     // в ленте колесо прокручивает ленту
      e.preventDefault();   // колесо над экраном — приближение, а не прокрутка страницы
      if (drivingRef.current) {        // управление: колесо прокручивает у показывающего
        const dy = wheelUnits(e.deltaY, e.deltaMode), dx = -wheelUnits(e.deltaX, e.deltaMode);
        if (dx || dy) controlRef.current?.input({ t: "w", dx, dy });
        return;
      }
      zoomBy(wheelFactor(e.deltaY, e.deltaMode, e.ctrlKey), local(e));
    };
    // iPhone: «щипок» над демонстрацией приближает её, а не всю страницу (Safari не всегда соблюдает touch-action)
    const noPageZoom = (e: Event) => { if (bigRef.current) e.preventDefault(); };
    const noTwoFinger = (e: TouchEvent) => { if (bigRef.current && e.touches.length > 1) e.preventDefault(); };
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("gesturestart", noPageZoom);
    el.addEventListener("gesturechange", noPageZoom);
    el.addEventListener("touchmove", noTwoFinger, { passive: false });
    return () => {
      el.removeEventListener("wheel", onWheel); el.removeEventListener("gesturestart", noPageZoom); el.removeEventListener("gesturechange", noPageZoom);
      el.removeEventListener("touchmove", noTwoFinger);
    };
  }, [zoomBy, local, max]);

  const onPointerDown = (e: React.PointerEvent) => {
    if (driving) {
      const b = rcButton(e), pt = point(e);
      if (b === null || !pt) return;
      e.stopPropagation();
      try { box.current?.setPointerCapture(e.pointerId); } catch { /* без захвата: отпускание вне сцены придёт при следующем нажатии */ }
      held.current.buttons.add(b);
      control!.input({ t: "b", b, d: true, ...pt });
      return;
    }
    if (!big || (e.pointerType === "mouse" && e.button !== 0 && e.button !== 1)) return;
    pointers.current.set(e.pointerId, local(e));
    if (pointers.current.size >= 2 || geo.current.view.s > 1) gesture.current = true;
    try { box.current?.setPointerCapture(e.pointerId); } catch { /* указатель уже отпущен — жест продолжается без захвата */ }
    if (gesture.current) e.stopPropagation();
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = Math.hypot(a.x - b.x, a.y - b.y);
    }
    if (geo.current.view.s > 1) setPanning(true);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    if (driving) { const pt = point(e); if (pt) sendMove(pt); return; }
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    const cur = local(e);
    pointers.current.set(e.pointerId, cur);
    const g = geo.current;
    if (pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (pinch.current > 0 && dist > 0) zoomBy(dist / pinch.current, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
      pinch.current = dist;
    } else if (g.view.s > 1) {
      setView(panBy(g.view, cur.x - prev.x, cur.y - prev.y, g.stage, g.vsize, g.fill));
    }
  };
  const onPointerUp = (e: React.PointerEvent) => {
    if (driving) {
      const b = rcButton(e);
      if (b === null || !held.current.buttons.delete(b)) return;
      e.stopPropagation();
      const pt = point(e) ?? { x: Math.min(1, Math.max(0, lastMove.current.x)), y: Math.min(1, Math.max(0, lastMove.current.y)) };
      control!.input({ t: "b", b, d: false, ...pt });
      return;
    }
    pointers.current.delete(e.pointerId);
    pinch.current = 0;
    if (gesture.current) e.stopPropagation();
    if (pointers.current.size === 0) { setPanning(false); gesture.current = false; }
  };
  /** Клавиши, пока фокус на сцене, уходят показывающему (по физической клавише: раскладку применяет его компьютер). */
  const onKey = (down: boolean) => (e: React.KeyboardEvent) => {
    if (!driving || !e.code || e.nativeEvent.isComposing) return false;
    e.preventDefault(); e.stopPropagation();
    if (down) held.current.keys.add(e.code); else if (!held.current.keys.delete(e.code)) return true;
    control!.input({ t: "k", c: e.code, d: down });
    return true;
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (onKey(true)(e)) return;
    if (!big) { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && onOpen) { e.preventDefault(); onOpen(); } return; }
    const g = geo.current, step = 60;
    const pan = (dx: number, dy: number) => setView(panBy(g.view, dx, dy, g.stage, g.vsize, g.fill));
    if (e.key === "+" || e.key === "=") zoomBy(1.25);
    else if (e.key === "-" || e.key === "_") zoomBy(0.8);
    else if (e.key === "0") setView(IDENTITY);
    else if (e.key === "ArrowLeft" && g.view.s > 1) pan(step, 0);
    else if (e.key === "ArrowRight" && g.view.s > 1) pan(-step, 0);
    else if (e.key === "ArrowUp" && g.view.s > 1) pan(0, step);
    else if (e.key === "ArrowDown" && g.view.s > 1) pan(0, -step);
    else return;
    e.preventDefault();
  };

  const fullscreen = () => {
    if (max) { setMax(false); return; }
    if (nativeFullscreen()) toggleFullscreen(stageEl.current);
    else setMax(true);
  };
  const openMenu = (e: React.MouseEvent) => { e.stopPropagation(); const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); if (items) openAt(r.left, r.bottom + 4, items()); };
  const title = p.local ? "Вы показываете экран" : `Экран: ${p.name}`;
  const zoomed = view.s > 1;
  const zoomStyle = zoomed ? { width: stage.w * view.s, height: stage.h * view.s, transform: `translate(${view.x}px, ${view.y}px)` } : undefined;
  const more = (cls: string) => items && (
    <button type="button" className={`tile-more ${cls}`} onClick={openMenu} onDoubleClick={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}
            title={`Действия: ${title}`} aria-label={`Действия: ${title}`} aria-haspopup="menu"><Icon name="more" size={18} /></button>
  );
  const scene = (
    <div className={`screen-stage ${big ? "big" : "small"} ${fill ? "fill" : ""} ${zoomed ? "zoomed" : ""} ${panning ? "panning" : ""} ${max ? "max" : ""}`} ref={stageEl} tabIndex={0} data-identity={p.identity}
         onContextMenu={driving ? (e) => e.preventDefault() : items ? onContextMenu(items) : undefined}
         onClick={!big && onOpen ? () => onOpen() : undefined}
         onKeyDown={onKeyDown} onKeyUp={onKey(false)} onBlur={() => { const c = controlRef.current; if (driving && c) { for (const k of held.current.keys) c.input({ t: "k", c: k, d: false }); held.current.keys.clear(); } }}
         data-control={driving ? "active" : undefined}
         role={max ? "dialog" : big ? undefined : "button"} aria-modal={max || undefined}
         aria-label={big ? `${title}. Колесо мыши или два пальца — масштаб, перетаскивание — сдвиг, клавиши плюс, минус и ноль — масштаб` : `${title}. Enter — открыть крупно`}>
      <div className="screen-view" ref={box}
           onDoubleClick={() => { if (big && !driving) fullscreen(); }}
           onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp}>
        <div className="screen-zoom" style={zoomStyle}>
          <VideoTile p={p.participant} source={Track.Source.ScreenShare} className="screen-video" onSize={onSize} />
        </div>
      </div>
      {big && zoomed && (
        <div className="zoom-badge" role="group" aria-label="Масштаб">
          <button className="btn mini" onClick={() => zoomBy(0.8)} title="Отдалить (−)" aria-label="Отдалить">−</button>
          <button className="btn mini" onClick={() => setView(IDENTITY)} title="Вернуть исходный вид (0)">{percent(view)} · сбросить</button>
          <button className="btn mini" onClick={() => zoomBy(1.25)} title="Приблизить (+)" aria-label="Приблизить">+</button>
        </div>
      )}
      {big ? (
        <div className="screen-bar">
          <span className="sb-title">{title}{size && <span className="muted sb-size"> · {size}</span>}
            {driving ? <span className="sb-driving"> · вы управляете: мышь и клавиатура уходят показывающему</span>
              : <span className="muted hint-zoom"> · колесо мыши — приблизить, перетаскивание — сдвиг</span>}</span>
          <span className="spacer" />
          {/* на телефоне масштаб — здесь, в панели, а не поверх изображения */}
          <span className="sb-zoom" role="group" aria-label="Масштаб">
            <button className="btn mini" onClick={() => zoomBy(0.8)} disabled={!zoomed} aria-label="Отдалить">−</button>
            <button className="btn mini sb-pct" onClick={() => setView(IDENTITY)} disabled={!zoomed} aria-label={zoomed ? `Масштаб ${percent(view)}, сбросить` : "Исходный масштаб"}>{percent(view)}</button>
            <button className="btn mini" onClick={() => zoomBy(1.25)} aria-label="Приблизить">+</button>
          </span>
          {!zoomed && <button className="btn mini sb-plus" onClick={() => zoomBy(1.25)} title="Приблизить (+)" aria-label="Приблизить">+</button>}
          {control && !p.local && (control.phase === "active"
            ? <button className="btn mini sb-control on" onClick={control.release} title="Вернуть управление показывающему">Прекратить управление</button>
            : control.phase === "asking"
              ? <button className="btn mini sb-control" onClick={control.release} title="Отменить запрос">Ждём ответа… · отменить</button>
              : <button className="btn mini sb-control" onClick={control.request} disabled={control.busy}
                        title={control.busy ? "Вы уже управляете другим экраном или ждёте ответа" : "Попросить показывающего разрешить управлять его экраном мышью и клавиатурой"}>Запросить управление</button>)}
          <button className="btn mini" onClick={() => setFill((f) => !f)} disabled={driving} title="Вписать / заполнить окно">{fill ? "Вписать" : "Заполнить"}</button>
          <button className="btn mini" onClick={fullscreen} title={max ? "Вернуть в окно встречи (Esc)" : "Полный экран (или двойной клик)"} aria-label={max ? "Свернуть" : "На весь экран"}>
            {max ? "Свернуть" : <>⛶<span className="sb-long"> На весь экран</span></>}</button>
          {more("sb-more")}
        </div>
      ) : <div className="screen-label"><Icon name="screen" size={14} /> {p.local ? "Ваш экран" : p.name}</div>}
      {more("st-more")}
      {ctxNode}
    </div>
  );
  return max ? createPortal(scene, document.body) : scene;
}

/** Разворачивает ли браузер на весь экран произвольный элемент. На iPhone (Safari и приложение с главного экрана) — нет: там сцена разворачивается поверх страницы. */
function nativeFullscreen(): boolean {
  const d = document as Document & { webkitFullscreenEnabled?: boolean };
  return !!(d.fullscreenEnabled ?? d.webkitFullscreenEnabled) && typeof HTMLElement.prototype.requestFullscreen === "function";
}
