// Клиент REST API. Сессия — HttpOnly cookie (JS её не видит); CSRF-токен хранится только в памяти.

export interface SigningAgent { id: string; name: string; host: string; version: string; info: Record<string, string>; created_at: string; last_seen_at: string | null; online: boolean; revoked: boolean }
export interface SigningCheck { code_signing?: boolean; has_private_key?: boolean; chain_ok?: boolean; can_sign?: boolean; key_exportable?: boolean; trusted_on_node?: boolean; time_valid?: boolean;
  self_signed?: boolean; chain_status?: string }
export interface SigningCert { id: string; agent_id: string; kind: "self" | "corporate"; thumbprint: string; sha256: string; subject: string; issuer: string; serial: string;
  not_before: string; not_after: string; days_left: number; key_alg: string; sig_alg: string; check: SigningCheck; checked_at: string | null; active: boolean; state: string; has_cer: boolean; retired: boolean }
export interface SigningFile { name: string; size: number; sha256: string; signature: { status: string; thumbprint: string; subject: string; timestamp: string } | null }
export interface SigningJob { id: string; kind: "create_cert" | "register_cert" | "check_cert" | "build"; status: "queued" | "running" | "done" | "failed" | "cancelled"; agent_id: string;
  cert_id: string | null; params: Record<string, unknown>; progress: string; error: string | null; created_by: string; created_at: string; started_at: string | null; finished_at: string | null; files: SigningFile[] }
export interface SigningChannel { feed_url: string; pubkeys: string; client_url: string; published: { version: string; file: string; sha256: string; published_at: string; by: string } | null }
export interface SigningOverview { agents: SigningAgent[]; certs: SigningCert[]; jobs: SigningJob[]; channel: SigningChannel }
export interface BuildRequest { cert_id: string; version: string; org_name: string; server_url: string; types: string[]; update_policy: string; autostart: string; allow_add: boolean }
export interface User { id: string; sam_account_name: string; display_name: string; is_admin: boolean }
import { readUpload, confirmUpload, withRetry } from "./uploadVerify";
import { solveCaptcha, type CaptchaChallenge } from "./captcha";
import { askCaptcha, captchaNote, isImageChallenge, type CaptchaAnswer } from "./captchaPrompt";
export interface Me { user: User; csrf_token: string; local?: boolean; must_change_password?: boolean; must_enroll_totp?: boolean }
export interface TotpChallenge { totp_required: true; challenge: string }
/** Пароль принят, вход подтверждает MULTIFACTOR (src/mfa.ts). */
export interface MfaChallenge { multifactor_required: true; challenge: string; url: string; expires_in: number }
export interface MfaInfo { login: string; device: string; ip: string; at: number }
export interface MfaCheck { ok: boolean; steps: BitrixStep[]; ms: number }
export interface MfaTest { challenge: string; url: string; identity: string; display_name: string; covered: boolean }
export interface TotpStatus { multifactor?: boolean; available: boolean; policy: string; enabled: boolean; required: boolean; backup_left: number; enabled_at: string | null }
export interface ActiveMeeting { id: string; started_at: string; participants: number }
/** std — буквы названия, но своего цвета; hue — оттенок плитки 0–359 (null — по названию). */
export interface RoomIconInfo { kind: "library" | "image" | "std"; key: string | null; url: string | null; hue?: number | null }
/** «Предстоящие встречи»: конференция из календаря Outlook или временная комната (GET /rooms/upcoming). Время — моменты UTC; отсчёт считает браузер. */
export interface UpcomingMeeting {
  id: string; slug: string; name: string; kind: "scheduled" | "temporary" | "peer";
  start: string; end: string | null; opens_at: string | null; recurring: boolean; organizer: string | null; cancelled: boolean;
  live: { started_at: string; participants: number } | null; last_ended_at: string | null;
  /** names — первые имена (null: список этому пользователю не показывается); can_list — можно открыть полный список */
  invitees: { count: number; names: string[] | null; can_list: boolean };
  mine: boolean; can_join: boolean; can_manage: boolean; has_password: boolean; url: string;
  /** гостевая ссылка временной комнаты — только тому, кто управляет встречей и если гостевой вход включён */
  guest_token: string | null;
  /** гостевой ссылки ещё нет, но этот человек вправе её выпустить (сервер выпускает одну и повторно отдаёт её же) */
  guest_issuable?: boolean;
  /** сверка с календарём: последнее подтверждённое состояние и его время (error — календарь недоступен, показано прежнее) */
  sync: { state: "ok" | "error" | "missing"; at: string | null } | null;
}
export interface UpcomingList { server_time: string; items: UpcomingMeeting[] }
export interface Invitee { name: string | null; email: string | null; optional: boolean; employee: boolean }

export interface Room {
  icon?: RoomIconInfo | null;
  id: string; slug: string; name: string; description: string | null; max_participants: number;
  has_password: boolean; transcription_enabled: boolean; record_audio: boolean;
  camera_allowed: boolean; screen_share_allowed: boolean; active_meeting: ActiveMeeting | null;
  board_allowed?: boolean; board_access?: string; room_type?: "regular" | "presentation" | "peer" | "broadcast"; auto_record?: boolean; encrypt_storage?: boolean; e2ee_mode?: "off" | "full" | "trusted";
  /** temporary — временная переговорка (создана пользователем на одну встречу); lifecycle: active → grace_period → closed. */
  lifetime?: "permanent" | "temporary"; lifecycle?: "active" | "grace_period" | "closed"; auto_close_at?: string | null; created_by_name?: string | null;
  /** Только в списке комнат: вошедший — руководитель/администратор; секрет гостевой ссылки отдаётся только им и только при включённом гостевом входе. */
  can_manage?: boolean; guest_token?: string | null;
  mute_on_join?: boolean;
  /** Группа комнат на главной (GET /room-groups); null — без группы. */
  group_id?: string | null;
  /** Трансляция: разрешена в комнате; идёт сейчас (метка «ЭФИР»); зрителей по их плееру. */
  live_enabled?: boolean; live?: boolean; live_viewers?: number;
}

export interface LiveAdminStatus {
  enabled: boolean; service_installed: boolean; livekit_ok: boolean; livekit_error: string | null; running: number; max_concurrent: number; viewers: number;
  active: { room: string; status: string; since: string; quality: string; viewers: number; hls: boolean; hls_ready: boolean; by: string | null }[];
  egress_cpu_load: number | null; max_cpu_load: number; destinations: Record<string, number>; recordings_running: number; cdn: { enabled: boolean; base_url: string };
  hls_bytes: number; free_bytes: number | null; secret_ok: boolean; failed: { room: string; error: string | null; at: string }[]; warnings: string[]; now: string;
  checks?: MediaCheck[];
}
/** Действие с дополнительным компонентом сервера (выполняет помощник обновлений на хосте по белому списку). */
export interface ComponentOp { id: string; label: string; title: string; consequences: string[]; interrupts_calls: boolean; danger: boolean; primary?: boolean }
export interface ServerComponent { id: "video" | "sip" | "livekit" | "web"; title: string; what: string; doc: string; state: "ok" | "off" | "error" | "starting" | "unknown"; enabled: boolean; message: string; note?: string | null; failure?: ComponentFailure; ops: ComponentOp[] }
/** Причина сбоя установки (без секретов): код, этап, пробованные источники и выдержка вывода docker. */
export interface ComponentFailure { code: string; stage: string; image: string; tried: string; details: string; ts: number | null }
export interface ComponentsInfo {
  helper: { available: boolean; privileged: boolean; state: string; message: string; fix: string | null; busy: boolean; busy_with: string | null;
    last: { op: string; title: string; result: string | null; running: boolean; step_name: string | null; started_at: number | null; finished_at: number | null; exit_code: number | null } | null };
  facts_ts: number | null; free_gb: number | null; items: ServerComponent[];
}
/** Проверка по цепочке зависимостей: ok · error (неисправность) · off (возможность выключена) · skipped (проверить пока нельзя) · info. */
export interface MediaCheck {
  id: string; title: string; status: "ok" | "error" | "off" | "skipped" | "info"; message: string; doc: string | null;
  action: ({ kind: "component"; component: ServerComponent["id"] } & Omit<ComponentOp, "id" | "primary"> & { op: string }) | { kind: "repair"; repair: string; label: string } | { kind: "anchor"; label: string; target: string } | null;
}
/** Трансляции. Состояние эфира комнаты: видно всем участникам; ссылки и площадки получают только те, кто может управлять. */
export interface LiveState {
  enabled: boolean; available: boolean; live: boolean; status: "idle" | "starting" | "live" | "ending" | "ended" | "failed"; since: string | null;
  quality: string; record: boolean; own_hls: boolean; viewers: number; error: string | null; hls_ready: boolean; limit: number; can_start: boolean;
  can_control?: boolean; can_edit?: boolean; links?: LiveRoomSettings; destinations?: LiveDestination[];
  /** Когда идущий эфир упрётся в предел длительности (Администрирование → Трансляции); ведущий может продлить на час. */
  ends_at?: string | null;
}
export interface LiveRoomSettings {
  enabled: boolean; start: "manual" | "auto"; quality: "360p" | "720p" | "1080p" | "1440p"; record: boolean; own_hls: boolean; title: string; starts_at: string | null;
  password_enabled: boolean; has_password: boolean; speaker_password_set: boolean; view_path: string | null; stream_path: string | null;
  cdn: boolean; cdn_available: boolean; replay: boolean; download: boolean; link_days: number; link_days_max: number; broadcasts: LiveBroadcast[];
  state: LiveState; global: { enabled: boolean; direct_viewers_warn: number; max_concurrent: number }; is_broadcast_room: boolean;
  destinations: LiveDestination[]; platforms: { id: string; name: string }[]; max_destinations: number; allow_private_destinations: boolean;
}
/** Один эфир комнаты для организатора: своя ссылка, параметры доступа к записи, срок, запись. */
export interface LiveBroadcast {
  id: string; status: "live" | "ending" | "ended" | "failed"; title: string | null; quality?: "360p" | "720p" | "1080p" | "1440p"; started_at: string | null; ended_at: string | null; view_path: string | null;
  replay: boolean; download: boolean; link_days: number; access_until: string | null; revoked_at: string | null; access: "off" | "open" | "expired" | "revoked";
  password: boolean; meeting_id: string; peak_viewers: number; error: string | null;
  recording: { id: string; status: "ready" | "processing" | "failed"; file_state: string; duration_s: number | null; size_bytes: number } | null;
}
export interface LiveStartOptions { title?: string; replay?: boolean; download?: boolean; link_days?: number; quality?: "360p" | "720p" | "1080p" | "1440p" }
export interface LivePatchBody {
  live_download?: boolean; live_link_days?: number;
  live_cdn?: boolean; live_replay?: boolean; live_enabled?: boolean; live_start?: "manual" | "auto"; live_quality?: "360p" | "720p" | "1080p" | "1440p"; live_record?: boolean; live_own_hls?: boolean;
  live_title?: string; live_starts_at?: string | null; live_password_enabled?: boolean; clear_starts_at?: boolean;
}
export interface LiveViewerInfo {
  title: string; starts_at: string | null; status: "waiting" | "starting" | "live" | "ended"; password_required: boolean; own_hls: boolean;
  ended_at: string | null; quality: string; available: boolean; now: string; replay?: boolean; kind?: "broadcast" | "room";
  /** Запись эфира для зрителя: off — не открыта; preparing/slow — готовится; ready; expired — срок ссылки истёк; revoked — доступ закрыт; deleted; failed. */
  replay_state?: "off" | "live" | "preparing" | "slow" | "ready" | "expired" | "revoked" | "deleted" | "failed"; download?: boolean; access_until?: string | null;
}
export interface LiveReplay { url: string; download_url?: string | null; duration_s: number | null; expires_at: number; pass?: string }
export type LiveDestStatus = "idle" | "connecting" | "live" | "failed" | "finished";
export interface LiveDestination {
  id: string; platform: "rutube" | "vk" | "youtube" | "twitch" | "custom"; platform_name: string; name: string; server_url: string; channel: string | null; watch_url: string | null;
  enabled: boolean; has_key: boolean; status: LiveDestStatus; last_ok_at: string | null; last_error: string | null;
}
export interface CdnSettings { cdn_nodes_enabled: boolean; cdn_origin_url: string; cdn_origin_tls_verify: boolean; cdn_fallback_origin: boolean; cdn_key_gen: number }
export interface CdnCalc { viewers: number; video_kbps: number; streams: number; per_viewer_mbit: number; egress_gbps: number; cpu_cores: number; ram_gb: number; disk_gb: number; traffic_tb_per_hour: number; link_viewers?: number; name?: string }
export interface CdnStage { name: string; title: string; status: "start" | "ok" | "fail"; msg: string; at: string }
export interface CdnAssessment { ok: boolean; blockers: string[]; notes: { level: string; text: string }[]; viewers: number; by_cpu: number; by_ram: number; by_link: number | null; link_mbit: number | null; video_kbps: number; cache_gb: number }
export interface CdnStats { conn?: number; viewers?: number; per_stream?: Record<string, number>; cpu_pct?: number; mem_total?: number; mem_avail?: number; out_mbit?: number; origin_mbit?: number;
  req_rate?: number; hit_ratio?: number | null; hit_ratio_now?: number | null; net_tx_mbit?: number; disk?: { cache_bytes: number; cache_max_gb: number; fs_avail: number } | null; nginx?: string; denied?: Record<string, number> }
export interface CdnNode {
  id: string; name: string; public_name: string; region: string | null; weight: number; capacity: number | null; enabled: boolean;
  state: "new" | "checked" | "installing" | "ready" | "error" | "removing"; health: "unknown" | "up" | "down";
  ssh: { host: string; port: number; user: string; fingerprint: string }; tls_mode: "acme" | "files" | "selfsigned";
  facts: Record<string, unknown> | null; assessment: CdnAssessment | null; stages: CdnStage[]; last_error: string | null;
  last_check_at: string | null; last_ok_at: string | null; installed_at: string | null; version: string | null; generation: string | null; stats: CdnStats; busy: boolean; outdated: boolean;
}
export interface CdnOverview { settings: CdnSettings; origin_effective: string; keys: string[]; node_version: string; mode: "origin" | "external" | "nodes" | "fallback"; nodes: CdnNode[]; nodes_up: number; profiles: CdnCalc[] }
export interface CdnCreds { password?: string; private_key?: string; tls_cert_pem?: string; tls_key_pem?: string }
export interface CdnNodeIn extends CdnCreds { name: string; public_name: string; region?: string; ssh_host: string; ssh_port: number; ssh_user: string; host_key: string; fingerprint: string;
  tls_mode: "acme" | "files" | "selfsigned"; acme_email?: string; quality: "720p" | "1080p" | "1440p"; manual?: boolean }
/** base — адрес CDN (пусто — этот сервер); node — свой узел CDN, origin_path — запасной путь к этому серверу, если узел перестанет отвечать. */
export interface DiagFinding { code: string; level: number; component: string; stage: string; text: string; cause: string; kind: string; since: number }
export interface DiagService { st?: string; ms?: number | null; err?: string | null; cpu?: number | null; cores?: number | null; mem?: number | null; lag_ms?: number | null; conns?: number; ops?: number; queue?: number | null; load?: number | null; jobs?: number | null; accept?: boolean | null; upload_ms?: number | null; in_kbps?: number | null; out_kbps?: number | null; loss_in?: number | null; loss_out?: number | null; nack_s?: number | null; pli_s?: number | null }
export interface DiagNow {
  t: number; status: string; quality: string; egress_status?: string; viewer_count?: number; findings?: DiagFinding[]; stages?: { id: string; name: string; lv: -1 | 0 | 1 | 2; val: string | null }[];
  host?: { cpu?: number | null; cores?: number[]; cpus?: number; load?: number[] | null; mem?: { total?: number; avail?: number; free?: number; used_pct?: number | null; avail_pct?: number | null };
    disk?: { free?: number; total?: number; used_pct?: number | null; rd_bps?: number; wr_bps?: number; util?: number; await_ms?: number }; net?: { scope?: string; if?: string; rx_bps?: number; tx_bps?: number; err_s?: number; drop_s?: number; peak_bps?: number; cap_bps?: number | null } };
  svc?: Record<string, DiagService>; media?: { res?: string; fps?: number; vkbps?: number; akbps?: number | null; av_ms?: number; gaps?: number; vcodec?: string; acodec?: string };
  hls?: { ll?: boolean; dur_s?: number | null; interval_s?: number | null; ready_s?: number | null; age_s?: number | null; bytes?: number; kbps?: number | null } | null; rtmp?: { id: string; name: string; status: string; error?: string | null; retries?: number | null; flips?: number }[];
  source?: { known?: boolean; list?: { id: string; name: string; tracks: { kind: string; src: string; w?: number | null; h?: number | null; muted?: boolean }[] }[] };
  cdn?: { name: string; state: string; viewers?: number | null; mbit?: number | null; hit?: number | null }[];
  viewers?: { reporting?: number; bad?: number; stalls?: number; lat?: number | null; lag?: number | null; lat_p95?: number | null; seg_ms?: number | null; seg_ms_p95?: number | null; buf?: number | null; est?: number | null;
    worst: { id: string; lv: number; why: string; ua?: string | null; seg_ms?: number | null; buf?: number | null }[]; publishers?: { src?: string; res?: string; fps?: number | null; kbps?: number | null; loss?: number | null; limit?: string; rtt?: number | null; scr?: string | null; cap?: string | null; tgt?: number | null; avail?: number | null; lay?: number | null; lim_p?: number | null; enc?: string | null; lad?: number | null }[] };
}
export type DiagSample = (number | null)[];
export interface DiagState { stages?: DiagEvent[]; bid: string | null; status: string; quality?: string; enabled: boolean; started_at?: string; ended_at?: string | null; now: DiagNow | null; ring: DiagSample[]; keys: string[]; events?: DiagEvent[] }
export interface DiagEvent { id: number; at: string; component: string; level: string; code: string; message: string; cause?: string | null; kind?: string | null; details?: Record<string, unknown> | null }
export interface DiagSummary { version?: string; res?: string | null; mode?: { hls?: boolean; rtmp?: number; cdn?: boolean }; cpu?: { avg: number; max: number } | null; tx_mbit?: { avg: number; max: number } | null; egress_cores?: { avg: number; max: number } | null; video_kbps?: { avg: number; max: number } | null; seg_ready_s?: { avg: number; max: number } | null; latency_s?: { avg: number; max: number } | null; stalls?: number; events?: Record<string, number> }
export interface DiagHistoryItem { id: string; room: string; title: string | null; status: string; quality: string; started_at: string; ended_at: string | null; peak_viewers: number; summary: DiagSummary | null }
export interface LiveAccess { base?: string; path: string; expires_at: number; refresh_in: number; vid: string; pass?: string; node?: string; origin_path?: string; ll_soon?: boolean; audio_path?: string; low_path?: string; low_wait?: boolean; low_need_kbps?: number; need_kbps?: number; rtc?: { url: string; token: string; rt: string } }
export interface RoomRef { id: string; slug: string; name: string; canonical: boolean; lifetime: "permanent" | "temporary"; lifecycle: "active" | "grace_period" | "closed"; room?: Room; live_watch?: string | null }
export interface TempRoomPolicy { enabled: boolean; max_per_user: number; active_mine: number; can_create: boolean; grace_minutes: number }
export interface ClientConfig {
  screen_profile: string; screen_eco_kbps?: number; screen_share_audio: boolean; one_sharer_at_a_time: boolean; max_sharers?: number;
  /** Высота захвата показа экрана (1440 — в комнате трансляции с качеством 2K). */
  screen_max_height?: number;
  camera_quality?: string;               // качество камеры по умолчанию в комнате: auto | high | medium | low | min | off
  /** Комната трансляции: подготовка до «Выйти в эфир», вопросы зрителей. */
  broadcast?: boolean;
  /** Руководитель комнаты или администратор: может выключать микрофоны участников. */
  can_moderate?: boolean; mute_on_join?: boolean; welcome_message?: string | null;
  /** Гость (вход по ссылке без AD): без административных функций, без показа экрана и стенограммы. */
  is_guest?: boolean;
  /** Руководитель комнаты или администратор: «Настройки комнаты», участники встречи, слово. */
  can_manage?: boolean;
  /** Может переключать запись и транскрибацию. */
  can_control?: boolean;
  /** Презентационная комната: участники — слушатели, пока им не «дали слово». */
  presentation?: boolean;
  /** Что можно публиковать сейчас: microphone | camera | screen_share | screen_share_audio. */
  sources?: string[];
  /** Вам дано слово. */
  floor?: boolean;
  can_edit_board?: boolean;
  /** Видна ли доска (при «только у руководителей» остальные её не видят) и действующий уровень: everyone | speakers | leaders | private. */
  can_view_board?: boolean; board_access?: string;
  /** Комната допускает запись аудио (кнопка «Начать запись»). */
  recording_allowed?: boolean;
  /** Забытая встреча с одним человеком (Администрирование → Общие): standard | careful | off. */
  idle_end?: "standard" | "careful" | "off";
  idle_minutes?: number;
  /** Вложения в чат включены. */
  attachments?: boolean;
}
export interface JoinInfo {
  meeting_id: string; room: Room; livekit_url: string; livekit_room: string; token: string; identity: string;
  recording: boolean; transcription?: boolean; asr_ready: boolean; client: ClientConfig;
  e2ee?: { key: string; mode: "full" | "trusted" } | null;     // ключ сквозного шифрования встречи (если у комнаты включено E2EE)
  started_at?: string | null;     // начало встречи — счётчик длительности в шапке
}
/** Ответ на вход гостя: то же, что у сотрудника, плюс сессия гостя (хранится только в этой вкладке). */
export interface GuestJoinInfo extends JoinInfo { guest_token: string; guest_id: string; display_name: string }
export interface GuestRoomInfo { room_name: string; description: string | null; meeting_active: boolean; has_password: boolean; camera_allowed: boolean; presentation?: boolean }
export interface ChatAttachment { id: string; name: string; mime: string; size: number; kind: "image" | "file"; missing?: boolean }
export interface ChatMessage {
  id: number; meeting_id: string; created_at: string; author_type: "user" | "guest" | "system"; author_id: string | null; author_name: string; text: string;
  attachments?: ChatAttachment[];
  /** Реакции участников (сотрудники и гости): значок, число, кто поставил. */
  reactions?: { emoji: string; count: number; user_ids: string[]; names: string[] }[];
}
export interface FloorState { presentation: boolean; floor: string[]; leaders: string[] }
/** Патч draw.io (diffSync), разосланный сервером. `from` — идентификатор вкладки-автора (чтобы не применять собственную правку повторно). */
export interface WhiteboardPatch { seq: number; patch: unknown; checksum: string | null; from: string; by: string }
export interface WhiteboardState {
  xml: string | null; seq: number; patches: WhiteboardPatch[]; active: boolean; used: boolean; shapes: number; updated_at: string | null; updated_by: string | null;
}
export type ProtocolKind = "summary" | "protocol";
export interface Timing {
  requested_at: string | null; started_at: string | null; llm_started_at: string | null; llm_finished_at: string | null; finished_at: string | null;
  queue_s: number | null; prepare_s: number | null; llm_s: number | null; total_s: number | null;
}
export interface Generation {
  model: string | null; model_title: string | null; api_type: string | null; anonymized?: boolean | null; anonymize_choice?: string | null; anonymizer_profile?: string | null; anonymized_replaced?: number | null; anonymized_categories?: Record<string, number> | null; llm_profile: string | null; llm_source: string | null;
  llm_once: string | null; chunks: number | null; llm_calls: number | null; retries: number | null; length_hits: number | null; finish: Record<string, number> | null;
  max_tokens: number | null; limit_note: string | null; input_chars: number | null; output_chars: number | null; prompt_tokens: number | null;
  completion_tokens: number | null; structured: boolean | null; failed: boolean | null; error_code: string | null;
}
export interface ProtocolItem {
  id: string; meeting_id: string; kind: ProtocolKind | string; status: "pending" | "running" | "ready" | "failed" | "timeout" | "cancelled"; error: string | null;
  created_by: string | null; created_at: string; updated_at: string; model: string | null; location: string | null;
  title: string | null; edited_at: string | null; edited_by: string | null; content?: string | null; instruction?: string | null;
  /** Править документ может администратор, руководитель комнаты и организатор встречи; остальные участники — только читать. */
  can_edit?: boolean;
  /** Предупреждения при формировании: например, модель не смогла полностью обработать стенограмму (truncated). */
  warnings?: string[]; truncated?: boolean;
  /** Секунды суток начала встречи (часовой пояс меток [ЧЧ:ММ:СС] в документе): по нему метка источника превращается в переход к реплике. */
  time_base?: number | null;
  /** Техническая диагностика формирования — только администратору. */
  diagnostics?: Record<string, unknown> | null;
  /** Времена этапов (ISO) и длительности в секундах: нажатие → начало обработки → начало работы модели → готово; очередь, подготовка, модель, всего. */
  timing?: Timing;
  /** Как создан документ: модель, локальная ли, тип API, части, повторы, причины остановки. */
  generation?: Generation;
  /** Выгруженный файл удалён из хранилища (по сверке): ссылки `location` нет; сам текст остаётся в системе. */
  file_state?: "ok" | "missing" | "archived";
  /** Ход идущего задания (пока оно выполняется): прошедшее время, предел, этап (prepare | analysis | assemble) и обработанные фрагменты. */
  live?: JobLive | null;
  /** Остановка по времени: сколько фрагментов обработано. Резюме с неполным охватом: сколько стенограммы учтено. */
  progress?: { done: number; total: number } | null; coverage?: { done: number; total: number; percent: number } | null; limit_s?: number | null;
  run_started_at?: string | null;
}
export interface JobLive { elapsed_s: number; limit_s: number; target_s: number; stage?: "prepare" | "analysis" | "assemble"; done?: number; total?: number }
export interface ProtocolTemplate { id: string; name: string; kind: "any" | ProtocolKind; instruction: string; scope: "global" | "user"; can_edit: boolean }
export interface AdminUser {
  id: string; sam_account_name: string; display_name: string; email: string | null; is_active: boolean; is_admin: boolean;
  last_login_at: string | null; ad_guid: string; totp_enabled?: boolean;
}
export interface DirHit { kind: "group" | "user"; ref: string; name: string; sam?: string; email?: string; description?: string }
export type SettingsGroup = "video" | "live" | "chats" | "autoupdate" | "auth_security" | "multifactor" | "captcha" | "login_protection" | "net_trust" | "ip_access" | "waf" | "security_log" | "profile_policy" | "outlook" | "sip_policy" | "privacy" | "access" | "mail_policy" | "storage_sync" | "storage" | "audio_storage" | "chat_files" | "anonymizer" | "llm" | "protocol" | "screen" | "general" | "asr" | "journal" | "bitrix24" | "api" | "site";
export interface BitrixLookup { ok: boolean; message: string; fields?: Record<string, string>; external_id?: string | null; has_photo?: boolean }
export interface BitrixStep { name: string; ok: boolean; message: string }
export interface BitrixDiagnose { ok: boolean; who: string | null; scopes: string[] | null; steps: BitrixStep[]; will_use: Record<string, boolean>; ms: number }
export interface BitrixUserSync { ok: boolean; message: string; applied?: boolean; match?: string; portal?: Record<string, string>; changed?: Record<string, { from: string | null; to: string }>; avatar?: string }
export interface BitrixSync { status: string; processed: number; result: Record<string, number> }
export interface PublicApiKey { id: string; key: string; key_id: string; label: string | null; state: "active" | "expired" | "revoked"; expires_at: string | null; revoked_at: string | null; last_used_at: string | null; last_used_ip: string | null; created_at: string }
export interface PublicApiClient { id: string; name: string; description: string | null; enabled: boolean; scopes: string[]; rooms: string[] | null; ip_allowlist: string[] | null; created_by: string | null; created_at: string; updated_at: string; keys: PublicApiKey[] }
export interface PublicApiClientIn { name: string; description: string | null; enabled: boolean; scopes: string[]; rooms: string[] | null; ip_allowlist: string[] | null }
export interface PublicApiIssued extends PublicApiKey { secret: string; note: string }
export interface WebhookEndpointItem { id: string; name: string; url: string; enabled: boolean; status: "active" | "degraded" | "disabled"; events: string[]; rooms: string[] | null; consecutive_failures: number;
  last_success_at: string | null; last_failure_at: string | null; last_error: string | null; disabled_reason: string | null; secret_set: boolean; previous_secret_until: string | null; created_by: string | null; created_at: string }
export interface WebhookEndpointIn { name: string; url: string; enabled: boolean; events: string[]; rooms: string[] | null }
export interface WebhookIssued extends WebhookEndpointItem { secret: string; note: string }
export interface WebhookDeliveryItem { id: string; event_id: string; event_type: string; status: "pending" | "delivered" | "failed"; attempts: number; manual_retries: number; next_attempt_at: string | null; last_status: number | null;
  last_error: string | null; attempt_log: { at: string; status: number | null; ms: number; error: string | null }[]; created_at: string; delivered_at: string | null }
export interface PublicApiLogRow { id: number; at: string; client_id: string | null; key_id: string | null; method: string; path: string; status: number; ms: number; ip: string | null; request_id: string | null; error_code: string | null }
export type SettingsValues = Record<string, string | number | boolean | null>;
export interface TestResult { ok: boolean; message: string; ms: number }
export interface TimingStat { n: number; avg: number; p95: number; max: number }
/** Пункт центра внимания «Обзора» (backend: services/attention.py). */
export interface AttentionItem {
  id: string; level: "critical" | "warning" | "info"; component: string; title: string; impact: string; action: string; tab: string; anchor: string | null;
  fix: { kind: "repair"; repair: string; label: string; confirm: string } | null; doc: string | null;
}
export interface AttentionInfo { items: AttentionItem[]; counts: Record<"critical" | "warning" | "info", number>; checked_at: number }
export interface SystemStatus {
  version: string; commit: string; built_at?: string; public_url: string; master_key_ok: boolean; disk_free_bytes: number | null;
  checks: Record<string, { ok: boolean; error?: string; [k: string]: unknown }>; counts: Record<string, number>;
  host?: { cpus?: number; load1?: number; load5?: number; load15?: number; mem_total?: number; mem_available?: number };
  kernel?: { ok: boolean; note: string; params: Record<string, { value: number | null; recommended: number; ok: boolean | null }> };
  timings?: Record<string, TimingStat | null>;
  versions?: { livekit_server: string; livekit_python_sdk_asr: string | null };
  live?: { users_online: number };
  recording_export?: { failed: number };
  realtime?: {
    active_meetings: number; users_online: number; counters: Record<string, number>; rooms_per_join: number;
    client: { samples: number; rtt_ms: number | null; packet_loss_pct: number | null; bitrate_out_kbps: number | null; bitrate_in_kbps: number | null };
    recording: { recorder_queue: number | null; recorder_dropped: number | null; recorder_written_mb: number | null };
  };
}
export interface AuditRow { id: number; at: string; actor: string; action: string; target_type: string; target_id: string; details: unknown; ip: string | null; actor_type?: string; result?: string; user_agent?: string | null; session_id?: string | null; request_id?: string | null; signed?: boolean }
export interface AutoBackupRun { id: string; kind: "backup" | "verify"; trigger: string; actor: string | null; status: "running" | "ok" | "failed"; started_at: string; finished_at: string | null; file_name: string | null; size_bytes: number | null; sha256: string | null; message: string | null }
export interface AutoBackupStatus {
  settings: { enabled: boolean; profile_id: string; time: string; every_days: number; keep: number; stale_hours: number; archive_key_set: boolean };
  stale: boolean; last_ok: AutoBackupRun | null; runs: AutoBackupRun[];
}
export type AuditFilter = { q?: string; actor?: string; action?: string; result?: string; actor_type?: string; object_type?: string; ip?: string; since?: string; until?: string }
export interface AuditVerify { signed: boolean; checked: number; ok: number; unsigned: number; bad: number[]; gaps: number[][]; intact?: boolean; note: string }
export interface RecordingRow {
  id: string; meeting_id: string; room: string; identity: string; kind?: string; path: string; size_bytes: number; duration_s: number | null; created_at: string;
  export_status?: string; export_location?: string | null; export_error?: string | null; file_state?: "ok" | "missing" | "deleting" | "archived";
  delete_error?: string | null; delete_next_at?: string | null;
}
/** Запись из блока «Записи»: общая (mix_audio / mix_video) или файл участника (только администратору). */
export interface MediaItem {
  id: string; kind: "mix_audio" | "mix_video" | "participant"; mime: string | null; status: "ready" | "processing" | "failed"; phase?: "recording" | "finalizing" | "saving" | "ready" | "failed" | "missing" | "deleting" | "archived"; delete_error?: string | null; delete_next_at?: string | null; error: string | null; size_bytes: number; duration_s: number | null;
  has_video: boolean; started_at: string | null; created_at: string; file_state?: "ok" | "missing" | "archived"; can_download: boolean; name?: string; identity?: string | null;
}
export interface ConfigInfo {
  included: { name: string; title: string; count: number; note: string }[]; settings_groups: { name: string; title: string }[]; hashed: { what: string; count: number; how: string }[];
  files: { name: string; title: string }[]; excluded: { name: string; reason: string }[]; environment: string; schema: number; format: number; password_length: number;
}
export interface ConfigHeader { app_version: string | null; created_at: string | null; schema: number; format: number; size_bytes: number }
export interface ConfigPreview {
  manifest: { app_version: string | null; created_at: string | null; schema: number; source_url: string | null }; compat: { ok: boolean; notes: string[] };
  components: { tables: { name: string; title: string; count: number }[]; settings: { name: string; title: string; fields: number }[]; files: { name: string; title: string }[] };
  warnings: { kind: string; title: string; where: string; value: string | null; note: string }[]; notes: string[]; hashed: { what: string; count: number; how: string }[];
  conflicts: string[]; replace: Record<string, number>; excluded: Record<string, string>; manifest_warnings: string[]; target_clean: boolean; needs_ack: boolean;
}
export interface ConfigCheck { component: string; item: string; status: "restored" | "needs_attention" | "failed"; message: string }
export interface ConfigReport {
  ok: boolean; applied: { tables: Record<string, number>; settings: Record<string, number>; files: string[]; replaced: string[] }; files_problems: string[]; refresh_problems: string[];
  checks: ConfigCheck[]; summary: { restored: number; needs_attention: number; failed: number };
}
export interface WaveformData { status: "ready" | "processing" | "failed"; bucket_ms?: number; peaks?: string; error?: string | null }
export interface SubtitleCue { id: number; start: number; end: number; speaker: string; text: string }
export interface SubtitleData { available: boolean; reason: string | null; message: string | null; scope: "meeting" | "participant"; segments: SubtitleCue[] }
/** Видеозапись встречи (LiveKit Egress): видна всем участникам; управляют руководители. */
export interface VideoState { enabled: boolean; mode: "off" | "manual" | "auto"; quality: "720p" | "1080p"; recording: boolean; since: string | null; fragments: number; can_start: boolean; can_control: boolean }
export interface VideoStatus { enabled: boolean; livekit_ok: boolean; livekit_error: string | null; running: number; max_concurrent: number; files: { ready: number; failed: number; bytes: number };
  quota_gb: number; min_free_gb: number; free_bytes: number | null; warnings: string[]; checks?: MediaCheck[] }
export interface MeetingMedia { mixes: MediaItem[]; participants: MediaItem[]; recording_mode: "audio" | "audio_video" | "off" }
export interface MeetingRecording { id: string; identity: string | null; size_bytes: number; duration_s: number | null; name: string; export_status: string; export_error: string | null; file_state?: "ok" | "missing" | "archived" }
export interface Participant {
  user_id: string | null; guest_id?: string | null; participant_type?: "user" | "guest" | "phone"; role?: "organizer" | "leader" | null; display_name: string; joined_at: string; left_at: string | null; online: boolean;
  /** Почта гостя — только организатору, руководителям и администраторам. */
  email?: string | null; materials_consent?: boolean;
}
/** Вопрос зрителя эфира. author/email — в ленте ведущих (почта — только руководителям и организатору). */
export interface LiveQuestion { id: string; text: string; status: "new" | "done" | "hidden"; at: string; handled_at?: string | null; seen?: boolean; author?: string; email?: string | null; materials_consent?: boolean }
export interface LiveQuestionFeed { items: LiveQuestion[]; counts: { new: number; done: number; hidden: number }; can_moderate: boolean; contacts: boolean }
export interface LiveViewerReg { viewer: string; display_name: string; email: string | null; materials_consent: boolean }
/** Память комнаты (эволюция обсуждений): сквозные темы, их события по встречам, наблюдения. */
export type MemoryKind = "mention" | "proposal" | "decision" | "task" | "question";
export interface MemoryEvent {
  id: string; thread: string; meeting: string; kind: MemoryKind; text: string; at: string; speaker: string | null; assignee: string | null; deadline: string | null;
  quote: string | null; sec: number | null; segment_id: number | null; source_gone: boolean; topic_id: string; ref?: string;
}
export interface MemoryThread {
  id: string; title: string; ai_title: string; summary: string | null; category: string; state: string; state_title: string; user_state: string | null;
  author: string | null; author_is_user: boolean; note: string | null; first_at: string; last_at: string; meetings: string[];
  counts: { decision: number; task: number; proposal: number; question: number };
}
export interface MemoryObservation {
  key: string; kind: string; tone: "attention" | "info" | "good"; thread: string; title: string; why: string; evidence: string[]; action: string; confidence: string; at: string;
  feedback: "useful" | null;
}
export interface RoomMemoryState {
  room: { id: string; name: string }; enabled: boolean; keep: boolean; can_manage: boolean; status: "idle" | "running" | "failed"; error: string | null; updated_at: string | null;
  coverage: { meetings: number; with_transcript: number; with_map: number; in_memory: number; without_map: number; partial_view: boolean; events_truncated?: boolean };
  threads: MemoryThread[]; events: MemoryEvent[]; meetings: Record<string, { started_at: string; ended_at: string | null }>;
  observations: MemoryObservation[]; dismissed: number; states: Record<string, string>;
}
export interface MemoryAnswer { events: MemoryEvent[]; answer: string | null; basis: "ai" | "search"; note?: string; anonymized?: boolean }

export interface Meeting {
  room_icon?: RoomIconInfo | null;
  id: string; room_id: string; room_name: string; started_at: string; ended_at: string | null;
  end_reason: string | null; transcription_enabled: boolean; participants: Participant[];
  segments: number; recordings: number; protocols: number;
  /** Сообщений в чате встречи; доска «использовалась», если whiteboard_shapes > 0. */
  chat_messages?: number; whiteboard_shapes?: number; guests?: number; can_send_materials?: boolean; can_generate?: boolean; can_manage_access?: boolean; access_temporary?: boolean;
}
export interface Segment {
  id: number; uid: string; meeting_id: string; user_id: string | null; guest_id?: string | null; display_name: string; identity: string;
  started_at: string; ended_at: string; text: string; language: string | null;
}
/** Карта разговора: ответ сервера (данные карты — проверенный JSON, показывает окно /mapview). */
export interface MapState {
  status: "none" | "pending" | "running" | "ready" | "failed";
  finished: boolean; can_edit: boolean; can_generate?: boolean;
  plan: { ready: boolean; reason: string | null; model: string | null; profile: string; local: boolean; source: string; anonymize_default?: boolean; anonymize_required?: boolean; anonymize_can_off?: boolean; anonymize_available?: boolean; anonymize_last?: "" | "on" | "off" };
  categories: { id: string; label: string }[];
  data?: unknown; meta?: Record<string, unknown> | null; error?: string | null; created_by?: string | null; updated_at?: string;
  /** Идёт пересоздание, показана прежняя карта. */
  stale?: boolean; can_restore?: boolean;
  /** Модели для выбора при формировании (только руководителям комнаты и администраторам). */
  llm_choices?: { key: string; label: string; local: boolean }[];
}
export interface MapTopicEdit { title?: string; category?: string | null; note?: string }
export interface AclEntry { subject_type: "group" | "user"; subject_ref: string; display_name?: string | null }
/** Группа комнат на главной: подразделение, отдел. role — ваша роль в ней (owner — владелец, operator — оператор). members — только владельцам и администратору. */
export interface RoomGroup {
  id: string; name: string; description: string | null; sort_order: number; icon: RoomIconInfo | null;
  role: "owner" | "operator" | null; can_edit: boolean; can_create: boolean; can_owners: boolean;
  members?: (AclEntry & { role: "owner" | "operator" })[];
  /** Вход в комнаты группы: allow — кто может входить (пусто — не ограничивает), deny — кому закрыто. */
  access?: (AclEntry & { effect: "allow" | "deny" })[];
}
export type HistoryAccess = "admin" | "participants";
/** inherit — как в общих настройках; on — всегда обезличивать; off — не обезличивать (текст идёт в LLM как есть). */
export type AnonymizeMode = "inherit" | "on" | "off";
export interface Forecast { low_s: number; high_s: number; text: string; basis: "history" | "estimate"; samples: number; chunks: number; note: string }
export interface LlmChoiceOnce { key: string; label: string }
export interface ProtocolPlan {
  llm_ready: boolean; llm_profile: string; anonymize: boolean; anonymizer_profile: string | null; anonymizer_ready: boolean;
  /** Режим этого документа: anonymize_default — по настройкам комнаты и сервера; anonymize_last — выбор для прошлого документа этого вида; can_off — можно ли снять обезличивание. */
  anonymize_default?: boolean; anonymize_required?: boolean; anonymize_available?: boolean; anonymize_can_off?: boolean; anonymize_last?: "" | "on" | "off";
  forecast?: Forecast; max_output_tokens?: number | null; max_output_note?: string; job_limit_s?: number; llm_api_type?: string; llm_source?: string; once?: boolean;
  /** anonymize — материалы будут обезличены (профиль anonymizer_profile); пароли и ключи скрываются всегда. warnings — что помешает формированию. */
  llm_model?: string | null; warnings?: string[]; input_chars?: number | null;
}

export interface JournalRow {
  id: number; at: string; level: "debug" | "info" | "warn" | "error"; category: string; event: string; user: string | null; room: string | null;
  meeting_id: string | null; ip: string | null; client: string | null; message: string | null; data: Record<string, unknown> | null; request_id?: string | null;
}
export type JournalOp = "eq" | "ne" | "contains" | "not_contains" | "starts" | "gte";
export interface JournalFilter { field: string; op: JournalOp; value: string | string[] }
export interface JournalQuery { filters: JournalFilter[]; q?: string; range?: string; since?: string; until?: string }
export interface JournalPage { items: JournalRow[]; next_cursor: number | null }
export interface JournalFacets { levels: string[]; categories: string[]; events: string[]; users: string[]; rooms: string[]; clients: string[] }
export interface JournalStats {
  total: number; last_24h: number; errors_24h: number; warns_24h: number; by_category_24h: Record<string, number>; oldest: string | null;
  size_bytes: number; avg_bytes_per_event: number; audit: { total: number; size_bytes: number | null }; retention_days: number; keep_local: boolean;
  external: { enabled: boolean; mode: string; ok: boolean | null; at: string | null; error: string | null; files: number }; queue_dropped: number; written_since_start: number;
}
export type RoomType = "regular" | "presentation" | "broadcast";
export interface StorageProfile {
  id: string; name: string; kind: "local" | "smb"; config: Record<string, string>; secret_set: boolean; used_by: string[]; address: string;
  /** Для хранилища-папки: на том поставлена метка (запись в отключённый том блокируется). */
  volume_marked?: boolean;
  external_volume?: boolean; host_path?: string | null; volume?: { state: "attached" | "unreachable" | "detached"; free?: number | null; total?: number | null; fstype?: string } | null;
  volume_mount?: { mountpoint: string; fstype: string; source: string } | null;
}
export interface StorageVolume {
  id: "local" | "external"; title: string; kind: string; address: string; state: "ok" | "unavailable" | "not_configured"; error?: string;
  total: number | null; free: number | null; used_percent: number | null; files: Record<string, { count: number; bytes: number }>;
  measured_at: string; last_ok_at: string | null; stale: boolean;
  /** Сумма размеров файлов по базе и фактически занятое место файлов на диске (null — не считается: SMB); расхождение — осиротевшие или недокопированные файлы. */
  db_bytes: number; disk_bytes: number | null; disk_files: number | null; scan_truncated: boolean; mismatch: boolean;
}
export interface StorageStats {
  measured_at: string | null; refreshing: boolean; note?: string; volumes: StorageVolume[];
  other?: { title: string; count: number; bytes: number; note: string };
  sync?: { at: string | null; status: string; orphans: number; missing: number } | null;
}
export interface TransferJob {
  id: string; direction: "to_external" | "to_local"; scope: "all" | "meeting"; meeting_id: string | null; state: "queued" | "running" | "done" | "failed" | "cancelled";
  total: number; done: number; skipped: number; failed: number; pending: number; cleanup_pending: number; bytes_total: number; bytes_done: number; error: string | null;
  created_by: string; created_at: string; started_at: string | null; finished_at: string | null;
}
export interface StorageMigration {
  id: string; state: "scanning" | "ready" | "copying" | "attention" | "verifying" | "switching" | "switched" | "cleaning" | "cleaned" | "waiting" | "failed" | "cancelled";
  source: string; target: string; source_id: string; target_id: string; mode: "full" | "selected"; groups: string[]; total: number; done: number; failed: number;
  bytes_total: number; bytes_done: number; percent: number; speed_bps: number | null; error: string | null; switched_at: string | null; created_at: string; finished_at: string | null;
  /** Когда лишние копии удалятся сами; null — очистка по сроку не запланирована. undo — удалялись копии отменённого переноса, а не исходные файлы. */
  clean_at: string | null; undo: boolean;
  created_by: string; resume_state: string | null;
  estimate: { categories: { key: string; title: string; files: number; bytes: number }[]; target_free: number | null; speed_bps: number | null; seconds: number | null; not_in_profiles: string } | null;
  report: { moved_files: number; moved_bytes: number; freed_bytes: number; removed_files: number; gone_files: number; kept: { reason: string; files: number }[] } | null;
}
export interface StorageMigrationDetail extends StorageMigration { events: { t: string; level: string; text: string }[]; problems: { path: string; state: string; error: string | null }[] }
export interface TransferDetail extends TransferJob { problems: { recording_id: string; state: string; error: string | null }[] }
/** Настройки комнаты для её руководителя («Настройки комнаты»): без системных полей (хранилища, LLM, сроки хранения). */
export interface RoomManage {
  icon?: RoomIconInfo | null;
  group_id?: string | null;
  id: string; slug: string; name: string; description: string | null; is_enabled: boolean; max_participants: number; has_password: boolean;
  camera_allowed: boolean; screen_share_allowed: boolean; camera_quality?: string; board_allowed: boolean; board_access?: string; board_level?: string; room_type: RoomType; auto_record: boolean; encrypt_storage?: boolean; e2ee_mode?: "off" | "full" | "trusted"; record_audio: boolean; recording_mode?: "audio" | "audio_video" | "off"; video_mode?: "off" | "manual" | "auto"; video_quality?: "720p" | "1080p"; video_enabled?: boolean;
  transcription_enabled: boolean; mute_on_join: boolean; mask_profanity?: boolean; idle_end_minutes?: number; welcome_message: string | null; guest_access_enabled: boolean; guest_token: string | null; auto_map_mode?: "inherit" | "on" | "off";
  lifetime?: "permanent" | "temporary"; lifecycle?: "active" | "grace_period" | "closed";
  acl: AclEntry[]; moderators: AclEntry[]; deny?: AclEntry[]; active_meeting_id: string | null; can_edit_system_fields: boolean; needs_rejoin?: boolean;
  mail_delivery?: MailDeliverySpec | null;
  protocol_instructions?: string | null;
  /** Сроки хранения задаёт администратор (руководителю — для сведения); обезличивание руководитель включает сам в пределах, заданных администратором. */
  retention?: { text_days: number | null; audio_days: number | null; video_days?: number | null; custom?: Record<"text" | "audio" | "video", boolean>;
    server?: Record<"text" | "audio" | "video", number | null>; history_access: string; anonymize_mode: string; anonymize_profile?: string;
    privacy?: { enabled: boolean; required: boolean; allowed: PrivacyProfile[]; default: PrivacyProfile; titles: Record<string, string>; effective: boolean; effective_profile: PrivacyProfile } | null } | null;
  llm?: LlmChoice | null; llm_effective?: LlmEffective | null; llm_options?: LlmOptions | null;
  /** Модель для краткого резюме — отдельная цепочка «система → комната → встреча». */
  llm_summary?: LlmChoice | null; llm_summary_effective?: LlmEffective | null;
  sip?: RoomSip | null; sip_options?: SipOptions | null;
}
/** Выбор языковой модели: inherit — системная по умолчанию; profile — подключение по API; off — отключена. */
export interface LlmChoice { mode: "inherit" | "profile" | "off"; profile_id: string | null }
export type PrivacyProfile = "basic" | "strict" | "custom";
export type PrivacyAction = "keep" | "mask" | "pseudonym";
export interface PrivacyCatalog {
  categories: { id: string; title: string; mandatory: boolean }[]; actions: PrivacyAction[]; profile_titles: Record<PrivacyProfile, string>;
  profiles: Record<"basic" | "strict", { title: string; person_format: "short" | "role"; org_scope: "legal" | "all"; actions: Record<string, PrivacyAction> }>;
  rules: { id: string; category: string; title: string }[]; secret_rules: string[]; formats: string[]; nlp: { ready: boolean; engine: string; note: string | null };
}
export interface PrivacyReplacement { start: number; end: number; category: string; rule: string; original: string; replacement: string; evidence?: string }
export interface PrivacyLabResult {
  source: string; text: string; ms: number; profile: PrivacyProfile; stats: Record<string, number>; warnings: string[]; replacements: PrivacyReplacement[];
  candidates?: { start: number; end: number; original: string; reason: string }[];
  info: { format?: string; pages?: number; note?: string };
}
export interface LlmEffective { name: string; source: "system" | "room" | "meeting"; available: boolean; reason: string | null; note: string | null }
export interface LlmOptions {
  system: { name: string; provider: "external" | "off"; model: string | null };
  system_summary?: { name: string; provider: "external" | "off"; model: string | null };
  profiles: { id: string; name: string; model: string; is_default: boolean }[];
  on_missing: "system" | "unavailable";
}
export interface RoomSip {
  mode: "off" | "default" | "profile"; profile_id: string | null; extension: string | null; allow_inbound: boolean; allow_outbound: boolean; contacts: { name: string; number: string }[];
}
export interface SipOptions { server_enabled: boolean; profiles: { id: string; name: string; direction: string; is_default: boolean; synced: boolean }[]; default: string | null }
export interface MeetingSettings {
  ended: boolean;
  delivery: { effective: MailDeliverySpec; room: MailDeliverySpec; override: boolean };
  llm: { effective: LlmEffective; room: LlmChoice; override: LlmChoice | null };
  llm_summary: { effective: LlmEffective; room: LlmChoice; override: LlmChoice | null };
  llm_options: LlmOptions;
}
export interface PhoneState {
  can_call: boolean; reason: string | null; profile: string | null; contacts: { name: string; number: string }[]; extension: string | null; allow_inbound: boolean;
  active_meeting_id: string | null; phones: { guest_id: string; display_name: string }[]; allowed_prefixes: string[];
}
export interface SipProfile {
  id: string; name: string; enabled: boolean; is_default: boolean; direction: "outbound" | "inbound" | "both"; host: string; port: number; transport: "udp" | "tcp" | "tls";
  username: string; realm: string; caller_id: string; allowed_numbers: string[]; inbound_numbers: string[]; allowed_addresses: string[]; codecs: string[];
  media_encryption: "disable" | "allow" | "require"; ring_timeout_s: number; secret_set: boolean; synced: boolean; rooms_using?: number;
  last_check: { ok: boolean; message?: string; test_call?: boolean; stages?: DiagStage[] } | null; last_check_at: string | null; sync?: { ok: boolean | null; message: string };
}
export interface SipStatus {
  enabled_on_server: boolean; ports: { signaling_port: number; rtp_start: number; rtp_end: number; media_ip: string | null; allowed_cidrs: string[] };
  service: { running: boolean | null; detail: string }; livekit: { ok: boolean | null; detail: string }; redis: { ok: boolean | null; detail: string };
  trunks: { profiles: number; enabled: number; synced: number; in_livekit?: number; missing?: string[] };
  last_check: { profile: string; result: { ok: boolean; message?: string }; at: string | null } | null; active_trunk: string | null; codecs_supported: string[];
}
export type ProfileKind = "llm";
export interface LdapProfile {
  id: string; name: string; enabled: boolean; host: string; port: number; protocol: "ldaps" | "starttls"; base_dn: string; upn_suffix: string; netbios_domain: string;
  timeout_s: number; bind_dn: string; secret_set: boolean; login_attribute: string; display_name_attribute: string; email_attribute: string;
  use_for_users: boolean; use_for_admins: boolean; position: number; uri: string;
}
export interface DiagStage { stage: string; ok: boolean | null; message: string; ms?: number }
export interface OutlookTls { host: string; port: number; state: string; issuer?: string | null; subject?: string | null; not_after?: string | null; days_left?: number | null; mode: string; client_check_url: string }
export interface OutlookCenterInfo {
  enabled: boolean; reason?: string; base: string; version: string; manifest_url: string; package_url: string; addin_id: string; mail_kind: string;
  compat: { basic_functions: string[]; advanced_functions: string[]; notes: string[]; environments: { id: string; title: string; mailbox_api: string; basic: boolean | null; send_tracking: boolean; server_sync: string[]; verified: boolean; note: string }[] };
  tls: { host: string; port: number; state: string; ok: boolean | null; issuer?: string | null; subject?: string | null; not_after?: string | null; days_left?: number | null; message: string; fix?: { where: string; text: string } | null;
         chain?: { role: string; subject: string; issuer: string; not_after: string; sha256: string }[] } | null;
  downloads: { chain: boolean; fullchain: boolean };
}
export interface OutlookCheck { key: string; title: string; ok: boolean | null; message: string; /** адрес для проверки из браузера: с сервера внешний адрес недоступен */ client_check?: string; tls?: OutlookTls & { chain_complete?: boolean | null; has_fullchain?: boolean; fix?: { where: string; text: string } | null } }
export interface OutlookConference {
  id: string; name: string; organizer: string | null; organizer_email: string | null; start: string; end: string; recurring: boolean; state: string; url: string;
  sync_state: string | null; sync_error: string | null; synced_at: string | null; tracked: boolean; created_at: string;
}
export interface SipSummaryItem { key: string; title: string; ok: boolean | null; text: string; detail: string }
export interface DiagResult { ok: boolean; stages: DiagStage[]; stage?: string; message?: string; summary?: SipSummaryItem[] }
export interface SipGuide {
  profile: { id?: string; name?: string } | null; params: { key: string; value: string; note: string }[];
  network: { src: string; dst: string; proto: string; port: string; purpose: string; scope: "pbx" | "internal"; required: boolean }[];
  ask: string[]; checklist: string[]; text: string; tls_note: string;
  diagram: { nodes: { id: string; label: string }[]; links: { from: string; to: string; label: string; firewall: boolean }[] };
}
export interface SipCallRow {
  id: string; started_at: string; direction: "in" | "out" | "test"; room: string | null; initiator: string | null; number: string; profile: string | null;
  result: "dialing" | "answered" | "failed" | "denied"; sip_status: number | null; reason: string | null; duration_s: number | null; end_reason: string | null; tech_id: string | null; ended: boolean;
}
export interface CaCert {
  id: string; label: string; subject: string; issuer: string; serial: string; sha256: string; not_before: string; not_after: string; is_ca: boolean; self_signed: boolean;
  expired: boolean; added_by: string | null; created_at: string | null; source: "web" | "file"; type?: string;
}
export interface CaInfo { subject: string; issuer: string; serial: string; sha256: string; not_before: string; not_after: string; is_ca: boolean; self_signed: boolean; expired: boolean; not_yet_valid: boolean; type: string }
export interface LocalAdminInfo { exists: boolean; username?: string; is_active?: boolean; must_change_password?: boolean; last_login_at?: string | null; password_changed_at?: string | null; recovery: string }
export interface AccessStatus { restricted: boolean; user_groups: number; admin_groups: number; env_user_group: boolean; env_admin_group: boolean }
export interface AccessCheck {
  found: boolean; message?: string; login?: string; display_name?: string; source?: string; account_disabled?: boolean; restricted?: boolean;
  would_log_in?: boolean; reason?: string; allowed_via?: string[]; admin?: boolean; admin_via?: string[]; groups_total?: number;
}
export interface ProfileField { name: "display_name" | "email" | "title" | "department" | "phone"; value: string | null; source: "ad" | "bitrix" | "local"; manual: boolean; manual_at: string | null; ad_value: string | null; editable: boolean }
export interface OutlookPublic { name: string; state: "waiting" | "open" | "live" | "ended" | "cancelled"; start: string | null; end: string | null; opens_at: string | null; recurring: boolean; early_minutes: number; server_time: string; slug: string; guests: boolean }
export interface PeerPolicy { enabled: boolean; create_on_link: boolean; max_per_user: number; active_mine: number; can_create: boolean; ttl_hours: number }
export interface PeerRoom { id: string; slug: string; name: string; created: boolean; lifecycle: string; access: "link" | "invited"; owner: boolean; link: string; expires_at: string | null; invited: { name: string | null; ref: string }[] }
export interface CryptoStatus {
  ready: boolean; master_key_set: boolean; algorithm: string;
  keys: { id: number; active: boolean; created_at: string; retired_at: string | null }[];
  counts: { meeting_chat_messages: { total: number; sealed: number }; transcript_segments: { total: number; sealed: number }; rooms_encrypted: number };
  job: { state?: "running" | "done" | "failed"; done?: number; skipped?: number; sealed?: number; error?: string; by?: string };
}
export interface Profile {
  fields?: ProfileField[]; restorable?: boolean;
  id: string; display_name: string; login: string; email: string | null; title: string | null; department: string | null; phone: string | null;
  source: "ad" | "local"; avatar_url: string | null; synced_at: string | null; is_admin: boolean;
}
export interface ParticipantCard {
  identity: string; name: string; guest: boolean; card: "full" | "minimal";
  title?: string | null; department?: string | null; avatar_url?: string | null; email?: string | null; phone?: string | null; login?: string | null;
}
export interface StageState { items: { type: "camera" | "screen" | "board"; identity?: string }[]; by: string | null; at: number | null }
export interface LegalPublic { kind: string; title: string; content_md: string; version: number; published_at: string | null; require_consent: boolean }
export interface LegalAdminDoc { kind: string; label: string; title: string; draft_md: string; content_md: string; version: number; published: boolean; require_consent: boolean; published_at: string | null; updated_at: string; updated_by: string | null; has_changes: boolean }
export interface LegalRevisionRow { version: number; title: string; content_md: string; published_at: string; published_by: string | null; unpublished_at: string | null }
export interface HandInfo { identity: string; name: string; at: number }
export interface LlmChoices {
  local: { id: string; title: string; installed: boolean }[];
  external: { id: string; name: string; model: string; type: string | null; secret_set: boolean; virtual: boolean; host: string }[];
  tasks: Record<"protocol" | "summary" | "map", { mode: "local" | "external" | "off"; profile_id: string | null; same_as_protocol: boolean }>;
  on_missing: "system" | "unavailable"; limits: Record<string, number | null>;
}
export interface LlmDiagnose {
  ok: boolean;
  config: { provider: string; type: string; model: string; host: string; max_output_tokens: number; context_window: number | null; temperature: number | string;
    capabilities: { system: boolean; json: boolean; temperature: boolean }; timeout_s: number };
  tests: { name: string; ok: boolean; message: string; ms: number }[];
}
export interface EffectiveModel {
  label?: string; profile_id?: string | null; context_window?: number | null;
  enabled: boolean; local: boolean; name: string; model: string | null; api_type: string | null; max_output_tokens: number | null; max_output_note: string;
  ready: boolean; problem: string | null;
}
export interface EffectiveModels { protocol: EffectiveModel; summary: EffectiveModel; map: EffectiveModel; rooms_with_own_model: { protocol: number; summary: number; map: number } }
export interface ModelStat {
  model: string; local: boolean; profile: string; title: string; kind: string; documents: number; ok: number; failed: number; truncated: number; length_hits: number;
  retries: number; avg_s: number | null; median_s: number | null; avg_input_chars: number | null; avg_output_chars: number | null; tokens_per_s: number | null; last: string | null; archived?: boolean;
}
export interface SetupStep { id: string; title: string; done: boolean; page: string }
export interface SetupCheck { id: string; title: string; status: "ok" | "warn" | "fail" | "todo"; detail: string; page: string }
export interface SetupSummary { ok: number; warn: number; fail: number; todo: number; total: number; attention: number }
/** Чек-лист: steps — что настроено; checks — результат последней проверки состояния (пусто, пока проверку не запускали); summary — итог по обоим спискам. */
export interface SetupStatus { completed: boolean; skipped: string[]; steps: SetupStep[]; show: boolean; checks: SetupCheck[]; last_check_at: string | null; summary: SetupSummary }
export interface MailProfile {
  id: string; name: string; host: string; port: number; security: "none" | "starttls" | "ssl"; auth_type: "none" | "login" | "ntlm"; username: string; secret_set: boolean;
  from_address: string; from_name: string; timeout_s: number; verify_cert: boolean; is_active: boolean;
}
export interface MailMessageRow {
  id: string; created_at: string; sent_at: string | null; state: "queued" | "sending" | "sent" | "failed"; attempts: number; max_attempts: number; next_attempt_at: string;
  recipient: string; recipient_name: string | null; room: string | null; meeting_id: string | null; subject: string; kinds: string[]; trigger: string;
  requested_by: string | null; last_error: string | null; delivery: string | null;
}
export interface MailTemplate { id: string; name: string; subject: string; body: string; signature: string; materials: string[]; is_default: boolean }
export interface DeliveryTemplate { id: string; name: string; is_default: boolean; subject: string; body: string; materials: string[] }
export interface DeliveryLogRow {
  id: string; batch_id: string | null; at: string; sent_at: string | null; by: string | null; trigger: string; recipient: string; name: string | null; state: string; attempts: number;
  error: string | null; kinds: string[]; template: string | null; formats: string[] | null; delivery: string | null; subject: string;
}
export interface AccessState {
  history_access: string; ended: boolean; note: string; leaders: string[];
  grants: { user_id: string; display_name: string; sam_account_name: string; email: string | null; granted_by: string | null; created_at: string }[];
  participants: { user_id: string; display_name: string; sam_account_name: string }[];
}
export interface RoomJournalEvent { at: string; kind: string; action: string; title: string; actor: string | null; meeting_id: string | null; result: string | null; details: Record<string, unknown> }
export interface RoomJournal { items: RoomJournalEvent[]; total: number; kinds: Record<string, string> | string[]; meetings: { id: string; started_at: string }[] }
export type PerMode = "none" | "leader" | "owner" | "organizer" | "all" | "selected" | "emails";
export interface PerMaterial { mode: PerMode; users: { ref: string; name: string; email: string }[] }
export interface MailDeliverySpec {
  per_material?: Record<string, PerMaterial>; converted_from_legacy?: boolean;
  enabled: boolean; archive?: boolean; materials: string[]; template_id?: string | null; formats?: string[]; if_missing?: "send" | "skip";
  recipients: { leaders: boolean; owner?: boolean; organizer?: boolean; participants: boolean; users: { ref: string; name: string; email: string }[]; emails: string[] };
}
export interface DeliveryRecipient { email: string; name: string; source: string; problem: string | null }
export interface DeliveryMaterialInfo { kind: string; label: string; describe?: string; available?: boolean; reason?: string | null }
export interface DeliveryPlan {
  materials: DeliveryMaterialInfo[]; recipients: DeliveryRecipient[]; mail_configured: boolean; allowed_domains: string[]; max_attachment_mb?: number; preselected?: string[] | null;
  available_kinds?: DeliveryMaterialInfo[]; selected?: string[]; attach_format?: string;
  templates?: DeliveryTemplate[]; template_id?: string | null; formats?: string[]; selected_formats?: string[];
}
export interface SyncRun {
  id: string; trigger: string; actor: string | null; status: "running" | "ok" | "partial" | "unavailable" | "failed"; started_at: string; finished_at: string | null;
  checked: number; missing: number; restored: number; orphans: number; unavailable: number;
  details?: { per_kind?: Record<string, Record<string, number>>; missing?: { kind: string; name: string; dir: string }[]; orphans?: { storage: string; path: string }[];
    unavailable_backends?: Record<string, string>; folder_errors?: Record<string, { count: number; error: string }>; labels?: Record<string, string>; suspicious?: Record<string, string>; orphan_scan_skipped?: boolean };
}
export interface ArchiveBatch { id: string; created_at: string | null; actor: string | null; count: number; undone_at: string | null; undone_by: string | null; profile: string }
export interface ArchiveOverview { archived: number; retired: { id: string; name: string; kind: string; address: string; archived: number }[]; batches: ArchiveBatch[] }
export interface ArchivePreview {
  profile: { id: string; name: string; kind: string; address: string }; count: number; by_kind: Record<string, number>; states: Record<string, number>;
  skipped: Record<string, number>; archived: number; period: { from: string | null; to: string | null }; token: string; reachable: boolean; error: string | null;
}
export interface SyncOverview { settings: { enabled: boolean; interval_hours: number; batch_size: number; guard_percent: number }; runs: SyncRun[]; running: SyncRun | null; last: SyncRun | null }
export interface ApiProfile { id: string; kind: ProfileKind; name: string; config: Record<string, unknown>; secret_set: boolean; is_default: boolean; virtual: boolean }
export interface RoomAdmin {
  icon?: RoomIconInfo | null;
  id: string; slug: string; name: string; description: string | null; is_enabled: boolean; max_participants: number;
  has_password: boolean; transcription_enabled: boolean; record_audio: boolean; camera_allowed: boolean;
  screen_share_allowed: boolean; text_retention_days: number | null; audio_retention_days: number | null; video_retention_days?: number | null;
  text_retention_custom?: boolean; audio_retention_custom?: boolean; video_retention_custom?: boolean;
  protocol_instructions: string | null; history_access: HistoryAccess; acl: AclEntry[]; deny?: AclEntry[]; active_meeting_id: string | null;
  /** Только в списке комнат: люди в идущей встрече и технические подключения (null — LiveKit не ответил). */
  active_people?: number; active_connections?: number | null;
  anonymize_mode: AnonymizeMode; llm_profile_id: string | null; anonymize_profile?: string;
  mute_on_join: boolean; mask_profanity?: boolean; idle_end_minutes?: number; welcome_message: string | null; moderators: AclEntry[];
  guest_access_enabled: boolean; guest_token: string | null;
  room_type: RoomType; auto_record: boolean; encrypt_storage?: boolean; e2ee_mode?: "off" | "full" | "trusted"; board_allowed: boolean; board_access?: string;
  slug_history?: string[]; lifetime?: "permanent" | "temporary"; lifecycle?: "active" | "grace_period" | "closed"; closed_at?: string | null; created_by_name?: string | null;
}
export interface Grant { user_id: string; display_name: string; sam_account_name: string; granted_by: string | null; created_at: string }
/** Сбои микрофона по виду клиента (браузер или приложение) за период: из журнала событий. */
export interface MicByClientRow { client: string; joins: number; users: number; problems_per_100_joins: number | null; [event: string]: string | number | null }
export interface ClientEventRow { ts: number; event: string; user: string; meeting_id: string | null; reason: string | null; detail: string | null }
export interface ClientMetricRow { ts: number; user: string; [k: string]: unknown }
export interface DiagnosticsReport {
  generated_at: string; verdict: string[]; [k: string]: unknown;
}

export type AsrModelStatus = "active" | "available" | "loading" | "missing" | "error" | "unsupported";
export interface AsrModel {
  id: string; title: string; runtime: string; quant: string; family: string; device: string; description: string; files: string[];
  present: boolean; missing: string[]; size_bytes: number; status: AsrModelStatus; error: string | null; load_ms: number | null;
  active: boolean; runtime_available: boolean;
}
export interface AsrModels {
  reachable: boolean; desired: string; active_id: string | null; loading_id?: string | null; device?: string; ready?: boolean; error?: string;
  threads?: { intra?: number; interop?: number }; test_audio_s?: number | null; models: AsrModel[];
  live?: { avg_infer_ms: number | null; avg_queue_ms: number | null; rtf: number | null; processed: number | null; dropped: number | null; queue_depth: number | null };
}
export interface AsrTestResult {
  ok: boolean; error?: string; skipped?: boolean; model_id: string; title: string; runtime: string; quant?: string; device?: string; audio_s?: number;
  load_ms?: number | null; inference_ms?: number; audio_duration_ms?: number; rtf?: number; cpu_s?: number; cpu_cores_avg?: number | null;
  ram_mb?: number | null; ram_delta_mb?: number | null; text?: string; reference?: string; wer?: number; cer?: number; repeat?: number; during_meeting?: boolean;
  punctuation?: { ref_marks: number; hyp_marks: number; precision: number; recall: number; f1: number };
}
export interface AsrCompare { ok: boolean; error?: string; audio_s?: number; reference?: string; results: AsrTestResult[]; summary: string[]; note?: string }

export interface UpdaterState {
  available: boolean; heartbeat_age_s: number | null; state: string | null; action?: string; repair_id?: string; request_id?: string; step_no?: number; step_total?: number; step_name?: string;
  started_at?: number; finished_at?: number; exit_code?: number | null; result?: string; request_pending?: boolean; project?: string; by?: string; ping_id?: string; ping_at?: number;
  docker_op?: DockerMaintenanceOp | null; docker_recovery_supported?: boolean | null;
  /** Результат прежнего запуска из веб-интерфейса, после которого уже было успешное обновление: текущим не считается. */
  stale?: boolean;
}
export interface UpdateAttempt {
  at: number; started: number; result: "ok" | "failed"; stage: string; from_version: string; to_version: string; from_commit: string; to_commit: string; source: "cli" | "web"; by: string; has_changes?: boolean;
}
export interface RemoteCommit { sha: string; date: string; subject: string }
export interface RemoteInfo {
  checked_at: number; age_s?: number; ok: boolean; error: string; branch: string; current: string; remote: string; behind: number; ahead: number;
  ff_possible: boolean; local_changes: number; current_version?: string; remote_version?: string; changelog?: string; migrations_changed: number; env_example_changed: boolean; commits: RemoteCommit[];
}
/** Итог обновления раздельно: обновление ПО · развёртывание · работоспособность · проверка интеграций (LDAP и т. п.). */
export interface UpdateOutcome {
  update: string; deployment: string; health: string; integrations: string; integration_issues: string; health_reason?: string; needs_attention: boolean;
}
/** Помощник обновлений на сервере (служба от root). problem: not_installed — не запущен; no_privileges — запущен без прав (служба прежней версии). */
export type HelperState = "ok" | "manual_process" | "wrong_user" | "unresponsive" | "installed_inactive" | "failed" | "stale_unit" | "not_installed";
/** Состояние помощника: не просто «есть/нет». fix — точная команда; details — факты проверки на сервере (служба, процесс, пользователь). */
export interface HelperInfo { state: HelperState; available: boolean; privileged: boolean; uid: number | null; message: string; fix: string | null; details?: Record<string, unknown> | null; heartbeat_age_s?: number | null; problem: null | string }
export interface RepairItem { id: string; title: string; meaning: string; fix: string; kind: "helper" | "backend" | "manual"; fixable: boolean; command?: string; state?: string }
export interface RepairsInfo {
  items: RepairItem[]; checked_at: number | null; age_s?: number | null; helper: HelperInfo; busy: boolean;
  current: { repair_id: string | null; state: string | null; result: string | null; finished_at: number | null } | null;
}
export interface LegacyLdap {
  present: boolean; migrated: boolean; active: boolean; needs_import: boolean; uris: string[]; base_dn: string; bind_dn: string; password_set: boolean;
  ca_file: string | null; ca_file_readable: boolean; admin_group_dn: string | null; access_group_dn: string | null; last_error: string | null;
}
export type DockerMaintenanceOp = "diagnose" | "prune" | "recover";
export interface DockerDiagnostics {
  checked_at: number;
  docker_state: string;
  containerd_state: string;
  docker_available: boolean;
  filesystems: { id: "data" | "docker" | "containerd"; path: string | null; mount: string | null; available_bytes: number | null; required_bytes: number }[];
  containerd_bytes: number | null;
  build_cache: { docker_total_bytes: number | null; docker_reclaimable_bytes: number | null; buildx_total_bytes: number | null; buildx_reclaimable_bytes: number | null };
  mount_candidates: number | null;
  other_containers_count: number | null;
  restart_blocked_reason: string;
  cache_cleanup_available: boolean;
}
export interface UpdatesOverview {
  installed: { version: string; commit: string; built_at: string }; updater: UpdaterState; remote: RemoteInfo | null; active_meetings: number;
  outcome: UpdateOutcome | null; helper: HelperInfo;
  can_update: boolean; reasons: string[]; up_to_date: boolean; commands: Record<string, string>;
  history: UpdateAttempt[]; last_success: UpdateAttempt | null; changes?: UpdateChanges | null;
  /** согласованность установки: код на сервере ↔ работающая версия ↔ схема БД (прерванное обновление — не «актуально») */
  deploy: { code: string | null; running: string | null; schema_current: string | null; schema_head: string | null; consistent: boolean; problems: string[] };
  backups?: Record<"local" | "external" | "check", { state: "ok" | "failed" | "disabled" | "unknown"; at: number | null; last_ok: number | null }>;
  report: UpdateReport | null; docker?: DockerDiagnostics | null;
}
/** Единый отчёт последнего обновления (scripts/update.sh → report.json; секреты скрыты при записи) */
export interface UpdateReport {
  result: string; ok: boolean; cause: string; stage: string; advice: string; running: string; target: string; previous: string;
  actions: string[]; build: string[]; services: string[]; sources: string[]; text: string;
}
export interface AutoUpdateLast { at: number; result: "updated" | "no_update" | "failed" | "deferred" | "skipped" | string; from_version?: string | null; to_version?: string | null; duration_s?: number | null; error?: string; detail?: string }
export interface AutoUpdateInfo {
  settings: { enabled: boolean; time: string; window_hours: number }; phase: "idle" | "checking" | "waiting" | "running" | string; deferred: string | null;
  from_version: string | null; to_version: string | null; last: AutoUpdateLast | null; next_run_at: string | null; installed: string;
}
export interface UpdateChanges {
  installed: string | null; available: string | null; versions: string[]; empty: boolean; notes?: string; saved_at?: number; by?: string;
  groups: { id: string; title: string; items: { version: string; text: string; alerts: string[] }[] }[];
  important: { version: string; kinds: string[]; text: string }[]; facts: { kind: string; text: string }[]; alert_text: Record<string, string>;
}
export interface UpdateLog {
  offset: number; size: number; text: string; reset: boolean; state: string | null; step_no: number | null; step_total: number | null; step_name: string | null;
  exit_code: number | null; result: string | null; finished_at: number | null; available: boolean;
  action?: string | null; repair_id?: string | null; outcome?: UpdateOutcome | null;
}
export type ComponentStatus = "current" | "available" | "deferred" | "review" | "error" | "manual" | "off";
export interface ComponentRow {
  key: string; title: string; group: string; installed: string | null; pinned: string; tested: string; latest: string | null; status: ComponentStatus; note: string; checked_at: string;
  changelog: string | null; bundle: string | null; deferred: { version: string; reason: string; issue: string; recheck: string; plan?: string } | null;
  security: { state: "ok" | "advisories" | "unknown"; ids: string[]; checked_at: string | null };
}
export interface ComponentsPostcheck { release: string; checked_at: string; worst: number; components: { key: string; title: string; expected: string; running: string | null; status: "ok" | "mismatch" | "unknown"; critical: boolean }[]; notes: string[] }
export interface ComponentsInfo {
  rows: ComponentRow[]; internet: boolean; fetched_at: number | null; tested: Record<string, string>; project_latest: string | null; release: string; reviewed_at: string;
  security: { checked_at: string | null; source: string | null }; postcheck: ComponentsPostcheck | null;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public retryAfter?: number, public extra?: Record<string, unknown>) {
    super(message);
  }
}

/**
 * Идентификатор вкладки (sessionStorage): по нему сервер отличает подключения одного пользователя к одной встрече. Та же вкладка — тот же участник (в том числе после обрыва сети).
 * «Дублировать вкладку» и window.open копируют sessionStorage, и две вкладки получали бы один идентификатор — один участник LiveKit, одну из вкладок отключало бы.
 * Поэтому вкладки обмениваются приветствиями (BroadcastChannel): более поздняя вкладка с занятым идентификатором берёт новый.
 */
const CID_KEY = "pg.clientId";
const newClientId = () => (crypto.randomUUID?.() ?? `${Date.now()}${Math.random()}`).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32).padEnd(12, "0");
const bornAt = Date.now() + Math.random();          // порядок «кто раньше»: дробная часть разводит вкладки, открытые в одну миллисекунду
/** Новый идентификатор вкладки: после DUPLICATE_IDENTITY (дубликат вкладки, старая копия sessionStorage) вкладка входит снова как отдельное подключение. */
export function renewClientId(): string {
  const v = newClientId();
  try { sessionStorage.setItem(CID_KEY, v); } catch { /* без хранилища идентификатор и так случайный при каждом чтении */ }
  return v;
}
export function clientId(): string {
  try {
    let v = sessionStorage.getItem(CID_KEY);
    if (!v) { v = newClientId(); sessionStorage.setItem(CID_KEY, v); }
    return v;
  } catch { return "tab" + Math.random().toString(36).slice(2, 12).padEnd(10, "0"); }
}
try {
  if (typeof BroadcastChannel !== "undefined") {
    const ch = new BroadcastChannel("pg-client-id");
    ch.onmessage = (e: MessageEvent) => {
      const m = e.data as { t?: string; id?: string; born?: number } | null;
      if (!m || m.id !== clientId() || typeof m.born !== "number" || m.born === bornAt) return;
      if (m.t === "hello" && m.born > bornAt) ch.postMessage({ t: "taken", id: m.id, born: bornAt });            // пришла более поздняя вкладка с моим идентификатором: сообщаю, что он занят
      else if (m.t === "taken" && m.born < bornAt) { try { sessionStorage.setItem(CID_KEY, newClientId()); } catch { /* без хранилища идентификатор и так случайный */ } }   // я — копия: беру новый
    };
    ch.postMessage({ t: "hello", id: clientId(), born: bornAt });
    (ch as unknown as { unref?: () => void }).unref?.();          // не держит процесс (тесты в Node); в браузере метода нет
  }
} catch { /* старый браузер: прежнее поведение */ }

export interface SessionInfo { id: string; device: string; ip: string; created_at: number | null; last_seen: number | null; current: boolean }
export interface SessionLimitInfo { free_token: string; limit: number; sessions: SessionInfo[]; message: string }

/** Что назвать администратору WAF или прокси: запрос, время и номер отказа из их страницы. Без параметров и тела запроса. */
export const failureDetails = (method: string, path: string, body: string, requestId: string | null, at = new Date()): string => {
  const tx = /[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/i.exec(body)?.[0];
  return ` Запрос: ${method} /api/v1${path.split("?")[0]}, ${at.toLocaleTimeString("ru-RU")}${tx ? `, номер отказа ${tx}` : ""}${requestId ? `, Request ID ${requestId}` : ""}.`;
};

/** Ответ без нашего пояснения. Свои отказы Peregovorka всегда объясняет, поэтому 403 без текста — ответ WAF или прокси перед сервером. */
export const httpError = (status: number): string => status === 403
  ? "Запрос отклонил WAF или прокси перед сервером Peregovorka (403). Администратору: найдите этот запрос в журнале WAF и добавьте исключение для сработавшего правила."
  : `Ошибка ${status}`;

const parseJson = (t: string) => { try { return JSON.parse(t); } catch { return null; } };

let csrfToken = "";
export const setCsrf = (t: string) => { csrfToken = t; };

// Сессия гостя: токен хранится только в памяти вкладки и отправляется заголовком (в cookie не кладётся — иначе вход гостем
// затёр бы сессию AD в том же браузере).
let guestToken = "";
export const setGuestToken = (t: string) => { guestToken = t; };

// Сессия истекла/прекращена админом: App переключает на экран входа вместо «молчаливых» ошибок.
let onUnauthorized: (() => void) | null = null;
/** Сервер ответил 403 `access_restricted`: адрес клиента вне разрешённых подсетей. Интерфейс заменяется нейтральной страницей (без сведений о настройках). */
let restricted = false;
const restrictedListeners = new Set<() => void>();
export const isRestricted = () => restricted;
export const onRestricted = (fn: () => void) => { restrictedListeners.add(fn); return () => { restrictedListeners.delete(fn); }; };
const markRestricted = () => { if (!restricted) { restricted = true; restrictedListeners.forEach((f) => f()); } };
export const setUnauthorizedHandler = (fn: (() => void) | null) => { onUnauthorized = fn; };
/** Канал событий закрыт с кодом 4401: сеанс кончился раньше, чем об этом сказал какой-нибудь запрос. */
export const sessionExpired = (): void => onUnauthorized?.();

/** keepalive-запрос переживает выгрузку страницы (закрытие вкладки, переход). */
function keepalivePost(path: string): void {
  try {
    void fetch(`/api/v1${path}`, { method: "POST", keepalive: true, credentials: "same-origin", headers: guestToken ? { "X-Guest-Token": guestToken } : { "X-CSRF-Token": csrfToken } });
  } catch { /* страница закрывается */ }
}
/** «Выход при закрытии вкладки»: участник снимается с встречи. */
export const leaveOnUnload = (meetingId: string): void => keepalivePost(guestToken ? "/guest/session/leave" : `/meetings/${meetingId}/leave`);
/** Участник покинул страницу завершённой встречи: временный доступ к ней прекращается. grace: страницу скрыл браузер, это может быть и обновление (F5), сервер ждёт её возвращения. */
export const releaseOnUnload = (meetingId: string, grace = false): void => keepalivePost(`/meetings/${meetingId}/release${grace ? "?grace=1" : ""}`);

async function request<T>(method: string, path: string, body?: unknown, captcha?: string | CaptchaAnswer, attempt = 0, guestSession = guestToken): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", "X-Client-Id": clientId() };
  if (typeof captcha === "string" && captcha) headers["X-Captcha"] = captcha;
  else if (captcha && typeof captcha === "object") { headers["X-Captcha-Id"] = captcha.id; headers["X-Captcha-Answer"] = captcha.answer; }
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (guestSession) headers["X-Guest-Token"] = guestSession;
  else if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { method, headers, credentials: "same-origin", body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером");
  }
  if (res.status === 401 && guestSession === guestToken && !path.startsWith("/auth/")) onUnauthorized?.();
  if (res.status === 204) return undefined as T;
  const text = res.ok ? "" : await res.text().catch(() => "");
  const data = res.ok ? await res.json().catch(() => null) : parseJson(text);
  if (!res.ok) {
    const d = data?.detail;
    const code = typeof d === "object" && d ? d.code ?? "error" : "error";
    const message = typeof d === "object" && d ? d.message : typeof d === "string" ? d : httpError(res.status) + failureDetails(method, path, text, res.headers.get("X-Request-ID"));
    const ra = Number(res.headers.get("Retry-After")) || undefined;
    if (res.status === 403 && code === "access_restricted") markRestricted();
    if (res.status === 428 && code === "captcha_required" && typeof d === "object" && d?.challenge) {
      if (isImageChallenge(d.challenge)) {
        // визуальная CAPTCHA: пользователь вводит символы с картинки; после неверного ответа сервер выдаёт новую картинку (до 5 попыток подряд)
        if (attempt < 5) {
          const given = await askCaptcha(d.challenge, captchaNote(d.reason));
          if (given) return request<T>(method, path, body, given, attempt + 1, guestSession);
        }
        throw new ApiError(428, "captcha_cancelled", attempt >= 5 ? "Проверка не пройдена. Повторите попытку позже." : "Проверка «я не робот» не пройдена.", ra);
      }
      if (!captcha) {
        // вычислительная CAPTCHA (если администратор выбрал её): решаем задачу в браузере (доли секунды) и повторяем запрос один раз
        let solved = "";
        try { solved = await solveCaptcha(d.challenge as CaptchaChallenge); } catch { /* ниже — обычная ошибка */ }
        if (solved) return request<T>(method, path, body, solved, attempt + 1, guestSession);
      }
    }
    throw new ApiError(res.status, code, message ?? httpError(res.status), ra, typeof d === "object" && d ? (d as Record<string, unknown>) : undefined);
  }
  return data as T;
}

function errorFrom(res: Response, data: { detail?: unknown } | null): ApiError {
  const d = data?.detail as { code?: string; message?: string } | string | undefined;
  const code = typeof d === "object" && d ? d.code ?? "error" : "error";
  const message = typeof d === "object" && d ? d.message : typeof d === "string" ? d : httpError(res.status);
  return new ApiError(res.status, code, message ?? httpError(res.status), Number(res.headers.get("Retry-After")) || undefined);
}

function authHeaders(method: string): Record<string, string> {
  const h: Record<string, string> = {};
  if (guestToken) h["X-Guest-Token"] = guestToken;
  else if (method !== "GET" && csrfToken) h["X-CSRF-Token"] = csrfToken;
  return h;
}

/** Загрузка картинки PUT-ом (аватарка): тело — сами байты. */
async function putBlob<T>(path: string, blob: Blob, method: "PUT" | "POST" = "PUT"): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { method, headers: { ...authHeaders(method), "Content-Type": blob.type || "application/octet-stream", Accept: "application/json" }, credentials: "same-origin", body: blob });
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером");
  }
  const data = await res.json().catch(() => null);
  if (res.status === 413) throw new ApiError(413, "too_large", typeof data?.detail === "string" ? data.detail : "Файл слишком большой");
  if (!res.ok) throw errorFrom(res, data);
  return data as T;
}

/** Запросы раздела «Резервная копия конфигурации»: архив — тело запроса (байты), пароли — в заголовках (не в адресе). Ошибки сервера приходят понятным текстом. */
async function configRequest<T>(path: string, body: BodyInit | undefined, headers: Record<string, string>, asJson = true): Promise<{ data: T; res: Response }> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { method: body === undefined ? "GET" : "POST", headers: { ...authHeaders("POST"), Accept: asJson ? "application/json" : "*/*", ...headers }, credentials: "same-origin", body });
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером");
  }
  if (res.status === 401) onUnauthorized?.();
  if (!res.ok) {
    const d = await res.json().catch(() => null);
    const det = d?.detail;
    const message = typeof det === "string" ? det : det?.message ?? httpError(res.status);
    const extra = Array.isArray(det?.details) && det.details.length ? `\n${det.details.join("\n")}` : "";
    throw new ApiError(res.status, (typeof det === "object" && det?.code) || "error", message + extra, Number(res.headers.get("Retry-After")) || undefined);
  }
  return { data: (asJson ? await res.json() : (await res.blob())) as T, res };
}

/** Загрузка файла «как есть» (тело запроса — байты). Ошибки сервера (тип, размер, хранилище) приходят понятным текстом; принятое проверяется (uploadVerify.ts). */
async function uploadBytes<T extends { size?: number; sha256?: string }>(path: string, file: File): Promise<T> {
  const up = await readUpload(file);
  const res = await withRetry(async () => {
    let r: Response;
    try {
      r = await fetch(`/api/v1${path}`, { method: "POST", credentials: "same-origin", body: new Blob([up.bytes], { type: "application/octet-stream" }),
        headers: { ...authHeaders("POST"), "Content-Type": "application/octet-stream", Accept: "application/json", ...(up.sha256 ? { "X-Content-SHA256": up.sha256 } : {}) } });
    } catch {
      throw new ApiError(0, "network", "Нет связи с сервером");
    }
    const data = await r.json().catch(() => null);
    if (r.status === 413) throw new ApiError(413, "too_large", typeof data?.detail === "string" ? data.detail : "Файл слишком большой");
    if (!r.ok) throw errorFrom(r, data);
    return data as T;
  });
  confirmUpload(res, up);
  return res;
}

async function fetchBlob(path: string): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { headers: authHeaders("GET"), credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером");
  }
  if (!res.ok) throw errorFrom(res, await res.json().catch(() => null));
  return res.blob();
}

export type ExportFormat = "md" | "txt" | "docx" | "pdf" | "html";

/** Параметры запроса журнала (фильтры — JSON-строкой; пустые поля не передаются). */
export function auditParams(f: AuditFilter): string {
  return Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");
}

export function journalParams(qy: JournalQuery, beforeId?: number, limit = 100, afterId?: number): string {
  const p = new URLSearchParams({ limit: String(limit) });
  const filters = qy.filters.filter((f) => (Array.isArray(f.value) ? f.value.length > 0 : String(f.value).trim() !== ""));
  if (filters.length) p.set("filters", JSON.stringify(filters));
  if (qy.q?.trim()) p.set("q", qy.q.trim());
  if (qy.range) p.set("range", qy.range);
  if (qy.since) p.set("since", qy.since);
  if (qy.until) p.set("until", qy.until);
  if (beforeId) p.set("before_id", String(beforeId));
  if (afterId !== undefined) p.set("after_id", String(afterId));
  return p.toString();
}

import type { RestoreJobView } from "./restoreView";
export interface NetRule { id: string; direction: "in" | "out"; scope: "internet" | "internal" | "pbx" | "local"; required: "required" | "recommended" | "conditional"; proto: string; port: string; component: string; purpose: string; where: string; notes: string[] }
export interface IpDiagnostics { client_ip: string; counter_key: string; source: string; tcp_peer: string | null; web_peer: string | null; headers_accepted: boolean; chain: string[]; notes: string[]; warnings: string[];
  headers: { x_forwarded_for: string; x_real_ip: string; forwarded: string; x_pg_peer: string };
  config: { mode: string; header_name: string; trusted_proxies: string[]; proxy_hops: number; accept_from: string[] } }
export interface IpAccessEntry { id: string; cidr: string; comment: string; enabled: boolean; updated_at: string; updated_by: string }
export interface IpAccessState { enabled: boolean; active: boolean; forced_off: boolean; exempt_guests: boolean; exempt_public_api: boolean; trial_minutes: number; pending: boolean; seconds_left: number | null; confirmed_at: string | null;
  entries: IpAccessEntry[]; my_ip: string; my_ip_allowed: boolean; denied_24h: number; warnings: string[]; covered: { id: string; title: string; detail: string }[]; not_covered: { id: string; title: string; detail: string }[] }
export interface SecEvent { id: number; at: string; ip: string | null; account: string | null; kind: string; kind_title: string; result: string; reason: string | null; rule: string | null; until: string | null; component: string; details: Record<string, unknown> | null; explain?: string | null }
export interface SecBlock { ip: string; reason: string; rule: string; manual: boolean; actor: string; failures: number; level: number; since: number; until: number; failures_24h: number; recent: { at: string; kind_title: string; reason: string | null; rule: string | null }[] }
export interface CaptchaDiag { mode: string; kind: string; length: number; ttl_seconds: number; failures: number; window_minutes: number; difficulty: number; redis: boolean; redis_error: string | null; font: string | null; scopes: string[]; note: string }
export interface CaptchaTestStart { challenge: ({ kind: "image"; id: string; image: string; ttl: number; length: number } | ({ kind: "pow" } & CaptchaChallenge)); diag: CaptchaDiag }
export interface CaptchaTestVerdict { ok: boolean; reason: string; level: "ok" | "fail"; message: string }
export interface SecOverview { protection: { login_protection: boolean; captcha_mode: string; captcha_kind: string; ip_access: { enabled: boolean; active: boolean; networks: number }; waf_mode: string };
  blocked_now: number; failed_logins_24h: number; login_blocked_24h: number; captcha_shown_24h: number; captcha_passed_24h: number; denied_net_24h: number; waf_hits_24h: number; top_rules: { rule: string; count: number }[]; attention: string[] }
export interface WafRule { id: string; title: string; blurb: string; verified: boolean; mode: "inherit" | "off" | "observe" | "block"; observed_24h: number; blocked_24h: number; last_seen: string | null }
export interface WafState { mode: "off" | "observe" | "protect"; probe_threshold: number; probe_block_minutes: number; exclude_paths: string; exclude_ips: string; rules: WafRule[] }
/** Адреса сервера (backend/app/services/selfaddr.py): основной, адрес для ссылок сейчас и адреса входа, которых нет в настройках. */
export interface NetworkAddresses { configured: string; links: string; state: "ok" | "gone" | "unknown"; checked_at: number; seen: { origin: string; last_login: number }[] }
export interface NetworkInfo { addresses?: NetworkAddresses; variant: string[]; rules: NetRule[]; local_only: { proto: string; port: string; component: string; purpose: string; reachable: string; bind?: string }[]; warnings: string[]; limits: string[]; public_host: string; node_ip: string; generated_at: number }
/** Медиасоединения (ICE): режим, адреса для клиентов, проброс портов и проверки (backend/app/services/medianet.py). */
export interface MediaNetCheck { id: string; title: string; status: "ok" | "warn" | "fail" | "unknown"; detail: string; action: string }
export interface MediaNet {
  plan: { mode: "direct" | "nat-stun" | "nat-manual" | "lan"; mode_text: string; lan_ip: string; public_ip: string | null; public_source: string; setting: string;
    advertised: string[]; ports: { tcp: string; udp: string }; forward: { proto: string; external: string; target: string; why: string }[]; warnings: string[]; actions: string[] };
  checks: MediaNetCheck[]; live: boolean; stun?: { server: string; ip: string | null; port: number | null }[];
}
export interface NetworkProbe { checks: { id: string; host: string; port: number; what: string; ok: boolean; ms?: number; error?: string }[]; not_checked: { id: string; proto: string; port: string; reason: string }[]; disclaimer: string }

export const api = {
  login: (login: string, password: string) => request<Me | TotpChallenge | MfaChallenge>("POST", "/auth/login", { login, password }),
  loginMultifactor: (challenge: string, code?: string) => request<Me | { pending: true }>("POST", "/auth/login/multifactor", { challenge, code: code ?? null }),
  cancelMultifactor: (challenge: string) => request<void>("POST", "/auth/multifactor/cancel", { challenge }),
  mfaInfo: (code: string) => request<MfaInfo>("POST", "/auth/multifactor/info", { code }),
  mfaDecide: (code: string, approve: boolean) => request<void>("POST", "/auth/multifactor/decide", { code, approve }),
  freeSlot: (free_token: string, session_id: string) => request<Me>("POST", "/auth/login/free-slot", { free_token, session_id }),
  mySessions: () => request<{ items: SessionInfo[] }>("GET", "/auth/sessions"),
  endSession: (id: string) => request<void>("DELETE", `/auth/sessions/${id}`),
  endOtherSessions: () => request<{ ended: number }>("POST", "/auth/sessions/end-others"),
  loginTotp: (challenge: string, code: string) => request<Me>("POST", "/auth/login/totp", { challenge, code }),
  totp: {
    status: () => request<TotpStatus>("GET", "/auth/totp/status"),
    setup: (password: string) => request<{ secret: string; uri: string; qr_svg: string; expires_in: number }>("POST", "/auth/totp/setup", { password }),
    enable: (code: string) => request<{ backup_codes: string[] }>("POST", "/auth/totp/enable", { code }),
    disable: (password: string, code: string) => request<void>("POST", "/auth/totp/disable", { password, code }),
    regenerate: (password: string, code: string) => request<{ backup_codes: string[] }>("POST", "/auth/totp/backup-codes", { password, code }),
  },
  /** Смена пароля локального администратора (первичный/сброшенный пароль меняется при первом входе). */
  changePassword: (current_password: string, new_password: string) => request<void>("POST", "/auth/change-password", { current_password, new_password }),
  logout: () => request<void>("POST", "/auth/logout"),
  me: () => request<Me>("GET", "/auth/me"),
  rooms: () => request<Room[]>("GET", "/rooms"),
  upcoming: () => request<UpcomingList>("GET", "/rooms/upcoming"),
  invitees: (roomId: string) => request<{ items: Invitee[] }>("GET", `/rooms/${roomId}/invitees`),
  resolveRoom: (ref: string) => request<RoomRef>("GET", `/rooms/resolve/${encodeURIComponent(ref)}`),
  temporaryPolicy: () => request<TempRoomPolicy>("GET", "/rooms/temporary/policy"),
  createTemporaryRoom: (name: string) => request<Room>("POST", "/rooms/temporary", { name }),
  join: (roomId: string, password?: string, expectedMeeting?: string) => request<JoinInfo>("POST", `/rooms/${roomId}/join`, { password: password || null, ...(expectedMeeting ? { expected_meeting_id: expectedMeeting } : {}) }),
  leave: (meetingId: string) => request<void>("POST", `/meetings/${meetingId}/leave`),
  /** Руководитель комнаты: выключить микрофоны у всех участников (кроме себя) или у одного. */
  muteAll: (meetingId: string) => request<{ muted: number }>("POST", `/meetings/${meetingId}/moderation/mute-all`),
  muteOne: (meetingId: string, identity: string) => request<{ muted: number }>("POST", `/meetings/${meetingId}/moderation/mute`, { identity }),
  /** Сцена ведущего: что показано крупно всем участникам; задать может руководитель (до четырёх элементов, пустой список — очистить). */
  getStage: (meetingId: string) => request<StageState>("GET", `/meetings/${meetingId}/stage`),
  setStage: (meetingId: string, items: StageState["items"]) => request<StageState>("PUT", `/meetings/${meetingId}/stage`, { items }),
  /** Остановить показ экрана участника; block — и запретить повторный показ до конца встречи (руководитель). */
  stopShare: (meetingId: string, identity: string, block = false) => request<{ identity: string; stopped: boolean; blocked: boolean }>("POST", `/meetings/${meetingId}/moderation/stop-share`, { identity, block }),
  allowShare: (meetingId: string, identity: string) => request<{ identity: string; blocked: boolean }>("POST", `/meetings/${meetingId}/moderation/allow-share`, { identity }),
  stopCamera: (meetingId: string, identity: string) => request<{ identity: string; stopped: boolean }>("POST", `/meetings/${meetingId}/moderation/stop-camera`, { identity }),
  endMeeting: (meetingId: string) => request<void>("POST", `/meetings/${meetingId}/end`),
  /** Забытая встреча: последний оставшийся участник завершает её (сервер проверяет, что других людей нет). */
  idleEnd: (meetingId: string, quietS?: number) => request<void>("POST", `/meetings/${meetingId}/idle-end`, quietS === undefined ? undefined : { quiet_s: quietS }),
  meetings: (roomId?: string, offset = 0) => request<Meeting[]>("GET", `/meetings?limit=30&offset=${offset}${roomId ? `&room_id=${roomId}` : ""}`),
  searchMeetings: (q: string, offset: number) => request<Meeting[]>("POST", `/meetings/search?limit=30&offset=${offset}`, { q }),
  meeting: (id: string) => request<Meeting>("GET", `/meetings/${id}`),
  transcript: (id: string, afterId = 0) =>
    request<{ meeting_id: string; segments: Segment[]; has_more: boolean }>("GET", `/meetings/${id}/transcript?after_id=${afterId}&limit=2000`),
  transcriptExportUrl: (id: string, fmt: ExportFormat, masked = false) => `/api/v1/meetings/${id}/transcript/export?format=${fmt}${masked ? "&anonymize=on" : ""}`,
  version: () => request<{ version: string; commit: string }>("GET", "/version"),
  chat: (id: string, q: { beforeId?: number; afterId?: number; limit?: number } = {}) =>
    request<{ messages: ChatMessage[]; has_more: boolean; me?: string; reactions?: string[] }>("GET", `/meetings/${id}/chat?limit=${q.limit ?? 100}${q.beforeId ? `&before_id=${q.beforeId}` : ""}${q.afterId ? `&after_id=${q.afterId}` : ""}`),
  reactChat: (id: string, messageId: number, emoji: string | null) => request<{ message_id: number; reactions: NonNullable<ChatMessage["reactions"]> }>("POST", `/meetings/${id}/chat/${messageId}/reaction`, { emoji }),
  sendChat: (id: string, text: string, attachments: string[] = []) => request<ChatMessage>("POST", `/meetings/${id}/chat`, attachments.length ? { text, attachments } : { text }),
  /** Загрузка файла для сообщения: тело — сами байты, имя — в параметре (сервер очищает его и выбирает путь сам). */
  uploadAttachment: (id: string, file: File) => uploadBytes<ChatAttachment>(`/meetings/${id}/chat/attachments?name=${encodeURIComponent(file.name || "file")}`, file),
  discardAttachment: (id: string, attId: string) => request<void>("DELETE", `/meetings/${id}/chat/attachments/${attId}`),
  /** Файл вложения как Blob (с заголовками сессии — работает и для гостя; картинки показываются через object URL). */
  attachmentBlob: (id: string, attId: string, download = false) => fetchBlob(`/meetings/${id}/chat/attachments/${attId}${download ? "?download=true" : ""}`),
  chatTextUrl: (id: string) => `/api/v1/meetings/${id}/chat.txt`,
  whiteboard: (id: string) => request<WhiteboardState>("GET", `/meetings/${id}/whiteboard`),
  whiteboardPatch: (id: string, body: { patch: unknown; checksum?: string | null; client_id: string }) =>
    request<{ seq: number }>("POST", `/meetings/${id}/whiteboard/patch`, body),
  whiteboardSave: (id: string, xml: string, seq: number) =>
    request<{ saved: boolean; seq: number; shapes: number; used: boolean }>("PUT", `/meetings/${id}/whiteboard`, { xml, seq }),
  typing: (id: string, typing: boolean) => request<void>("POST", `/meetings/${id}/chat/typing`, { typing }),
  hand: (id: string, raised: boolean, identity?: string) => request<{ raised: boolean; queue: HandInfo[] }>("POST", `/meetings/${id}/hand`, { raised, ...(identity ? { identity } : {}) }),
  refreshRights: (id: string) => request<{ sources: string[]; applied: boolean }>("POST", `/meetings/${id}/permissions/refresh`, {}),
  hands: (id: string) => request<{ hands: HandInfo[] }>("GET", `/meetings/${id}/hands`),
  meetingAvatars: (id: string) => request<Record<string, string>>("GET", `/meetings/${id}/avatars`),
  participantCard: (id: string, identity: string) => request<ParticipantCard>("GET", `/meetings/${id}/participants/${encodeURIComponent(identity)}/card`),
  profile: () => request<Profile>("GET", "/profile"),
  outlookCenter: () => request<OutlookCenterInfo>("GET", "/outlook/center"),
  outlookPublic: (code: string) => request<OutlookPublic>("GET", `/outlook/public/${encodeURIComponent(code)}`),
  signing: {
    overview: () => request<SigningOverview>("GET", "/admin/signing"),
    enroll: (name: string) => request<{ code: string; expires_in: number; server: string }>("POST", "/admin/signing/enroll", { name }),
    revokeAgent: (id: string) => request<{ ok: boolean }>("DELETE", `/admin/signing/agents/${id}`),
    createCert: (agent_id: string, subject: string, years: number) => request<SigningJob>("POST", "/admin/signing/certs/create", { agent_id, subject, years }),
    registerCert: (agent_id: string, thumbprint: string) => request<SigningJob>("POST", "/admin/signing/certs/register", { agent_id, thumbprint }),
    checkCert: (id: string) => request<SigningJob>("POST", `/admin/signing/certs/${id}/check`),
    activateCert: (id: string) => request<SigningCert>("POST", `/admin/signing/certs/${id}/activate`),
    cerUrl: (id: string) => `/api/v1/admin/signing/certs/${id}/cer`,
    build: (b: BuildRequest) => request<SigningJob>("POST", "/admin/signing/builds", b),
    cancel: (id: string) => request<SigningJob>("POST", `/admin/signing/jobs/${id}/cancel`),
    fileUrl: (job: string, name: string) => `/api/v1/admin/signing/jobs/${job}/files/${encodeURIComponent(name)}`,
    channelCheck: () => request<{ version: string; released: string; notes: string; verified: boolean }>("POST", "/admin/signing/channel/check"),
    channelPublish: () => request<{ version: string; file: string; sha256: string }>("POST", "/admin/signing/channel/publish"),
    channelSave: (v: { feed_url?: string; pubkeys?: string }) => request<unknown>("PUT", "/admin/settings/desktop_channel", v),
  },
  crypto: {
    status: () => request<CryptoStatus>("GET", "/admin/crypto"),
    rotate: (password: string) => request<{ active: number }>("POST", "/admin/crypto/rotate", { password }),
    reseal: (body: { room_id?: string; rotate_all?: boolean }) => request<{ started: boolean }>("POST", "/admin/crypto/reseal", body),
  },
  peer: {
    policy: () => request<PeerPolicy>("GET", "/rooms/peer/policy"),
    create: (name: string) => request<PeerRoom>("POST", "/rooms/peer", { name }),
    open: (code: string) => request<PeerRoom>("POST", "/rooms/peer/open", { code }),
    get: (id: string) => request<PeerRoom>("GET", `/rooms/peer/${id}`),
    update: (id: string, body: { access?: "link" | "invited"; invited?: string[]; invited_add?: string[]; invited_remove?: string[]; extend_hours?: number; name?: string }) => request<PeerRoom>("PATCH", `/rooms/peer/${id}`, body),
    rotate: (id: string) => request<PeerRoom>("POST", `/rooms/peer/${id}/rotate`),
    close: (id: string) => request<void>("POST", `/rooms/peer/${id}/close`),
    users: (q: string) => request<{ id: string; name: string; login: string; department: string | null }[]>("GET", `/rooms/peer/users/search?q=${encodeURIComponent(q)}`),
  },
  refreshProfile: () => request<Profile>("POST", "/profile/refresh"),
  editProfile: (fields: Record<string, string>) => request<Profile>("PATCH", "/profile", { fields }),
  restoreProfile: (fields?: string[]) => request<Profile>("POST", "/profile/restore", { fields: fields ?? [] }),
  uploadAvatar: (blob: Blob) => putBlob<Profile>("/profile/avatar", blob),
  groups: {
    list: () => request<RoomGroup[]>("GET", "/room-groups"),
    get: (id: string) => request<RoomGroup>("GET", `/room-groups/${id}`),
    create: (b: { name: string; description?: string | null }) => request<RoomGroup>("POST", "/room-groups", b),
    patch: (id: string, b: { name?: string; description?: string | null; sort_order?: number }) => request<RoomGroup>("PATCH", `/room-groups/${id}`, b),
    remove: (id: string) => request<void>("DELETE", `/room-groups/${id}`),
    members: (id: string, b: { owners?: AclEntry[]; operators?: AclEntry[]; allow?: AclEntry[]; deny?: AclEntry[] }) => request<RoomGroup>("PUT", `/room-groups/${id}/members`, b),
    search: (id: string, kind: "group" | "user", q: string) => request<DirHit[]>("GET", `/room-groups/${id}/directory?kind=${kind}&q=${encodeURIComponent(q)}`),
    createRoom: (id: string, b: { name: string; description?: string | null; room_type?: string }) => request<{ id: string; slug: string; name: string }>("POST", `/room-groups/${id}/rooms`, b),
    deleteRoom: (id: string, roomId: string) => request<void>("DELETE", `/room-groups/${id}/rooms/${roomId}`),
    icon: (id: string) => ({
      library: (key: string) => request<{ icon: RoomIconInfo | null }>("PUT", `/room-groups/${id}/icon/library`, { key }),
      upload: (blob: Blob) => putBlob<{ icon: RoomIconInfo | null }>(`/room-groups/${id}/icon`, blob),
      reset: () => request<{ icon: RoomIconInfo | null }>("DELETE", `/room-groups/${id}/icon`),
      color: (hue: number | null) => request<{ icon: RoomIconInfo | null }>("PUT", `/room-groups/${id}/icon/color`, { hue }),
    }),
  },
  roomIcon: {
    library: (roomId: string, key: string) => request<{ icon: RoomIconInfo | null }>("PUT", `/rooms/${roomId}/icon/library`, { key }),
    upload: (roomId: string, blob: Blob) => putBlob<{ icon: RoomIconInfo | null }>(`/rooms/${roomId}/icon`, blob),
    reset: (roomId: string) => request<{ icon: RoomIconInfo | null }>("DELETE", `/rooms/${roomId}/icon`),
    color: (roomId: string, hue: number | null) => request<{ icon: RoomIconInfo | null }>("PUT", `/rooms/${roomId}/icon/color`, { hue }),
  },
  deleteAvatar: () => request<Profile>("DELETE", "/profile/avatar"),
  whiteboardFileUrl: (id: string) => `/api/v1/meetings/${id}/whiteboard.drawio`,
  adminLiveCdnCheck: () => request<{ ok: boolean; message: string; ms?: number }>("POST", "/admin/live/cdn/check"),
  cdn: {
    overview: () => request<CdnOverview>("GET", "/admin/cdn"),
    settings: (patch: Partial<CdnSettings>) => request<{ ok: boolean; applied: Record<string, string> | null }>("PUT", "/admin/cdn/settings", patch),
    hostKey: (ssh_host: string, ssh_port: number) => request<{ host_key: string; fingerprint: string; type: string }>("POST", "/admin/cdn/hostkey", { ssh_host, ssh_port }),
    add: (body: CdnNodeIn) => request<CdnNode>("POST", "/admin/cdn/nodes", body),
    node: (id: string) => request<CdnNode & { diag?: string | null }>("GET", `/admin/cdn/nodes/${id}`),
    patch: (id: string, body: { name?: string; region?: string; weight?: number; enabled?: boolean }) => request<CdnNode>("PATCH", `/admin/cdn/nodes/${id}`, body),
    preflight: (id: string, creds: CdnCreds) => request<CdnNode>("POST", `/admin/cdn/nodes/${id}/preflight`, creds),
    install: (id: string, creds: CdnCreds) => request<{ ok: boolean }>("POST", `/admin/cdn/nodes/${id}/install`, creds),
    adopt: (id: string) => request<CdnNode>("POST", `/admin/cdn/nodes/${id}/adopt`),
    test: (id: string) => request<{ ok: boolean; message: string }>("POST", `/admin/cdn/nodes/${id}/test`),
    poll: (id: string) => request<CdnNode>("POST", `/admin/cdn/nodes/${id}/poll`),
    apply: (id: string) => request<{ ok: boolean; message: string }>("POST", `/admin/cdn/nodes/${id}/apply`),
    upgrade: (id: string) => request<{ ok: boolean }>("POST", `/admin/cdn/nodes/${id}/upgrade`),
    logs: (id: string) => request<{ text: string; install?: string; error?: string }>("GET", `/admin/cdn/nodes/${id}/logs`),
    remove: (id: string, force = false) => request<{ ok: boolean; uninstalled: boolean; message: string }>("DELETE", `/admin/cdn/nodes/${id}${force ? "?force=true" : ""}`),
    rotate: () => request<{ ok: boolean; kid: string; generation: number; applied: Record<string, string> }>("POST", "/admin/cdn/keys/rotate"),
    calc: (viewers: number, quality: string, streams: number, link_mbit?: number) =>
      request<CdnCalc>("GET", `/admin/cdn/calc?viewers=${viewers}&quality=${quality}&streams=${streams}${link_mbit ? `&link_mbit=${link_mbit}` : ""}`),
  },
  adminLiveStatus: () => request<LiveAdminStatus>("GET", "/admin/live/status"),
  adminVideoStatus: () => request<VideoStatus>("GET", "/admin/video/status"),
  adminComponents: () => request<ComponentsInfo>("GET", "/admin/components"),
  adminComponentsRefresh: () => request<{ request_id: string | null }>("POST", "/admin/components/refresh"),
  adminComponentRun: (name: string, op: string) => request<{ request_id: string }>("POST", `/admin/components/${encodeURIComponent(name)}/${encodeURIComponent(op)}`, { confirm: true }),
  videoState: (meetingId: string) => request<VideoState>("GET", `/meetings/${meetingId}/video-recording`),
  setVideoRecording: (meetingId: string, enabled: boolean) => request<{ enabled: boolean }>("POST", `/meetings/${meetingId}/video-recording`, { enabled }),
  liveRoom: (roomId: string) => request<LiveRoomSettings>("GET", `/rooms/${roomId}/live`),
  patchLive: (roomId: string, body: LivePatchBody) => request<LiveRoomSettings>("PATCH", `/rooms/${roomId}/live`, body),
  setLivePassword: (roomId: string, password: string | null) => request<LiveRoomSettings>("PUT", `/rooms/${roomId}/live/password`, { password }),
  revokeLive: (roomId: string, which: "view" | "stream" | "all") => request<LiveRoomSettings>("POST", `/rooms/${roomId}/live/links/${which}/revoke`),
  addLiveDestination: (roomId: string, body: Record<string, unknown>) => request<LiveRoomSettings>("POST", `/rooms/${roomId}/live/destinations`, body),
  patchLiveDestination: (roomId: string, id: string, body: Record<string, unknown>) => request<LiveRoomSettings>("PATCH", `/rooms/${roomId}/live/destinations/${id}`, body),
  deleteLiveDestination: (roomId: string, id: string) => request<LiveRoomSettings>("DELETE", `/rooms/${roomId}/live/destinations/${id}`),
  probeLiveServer: (roomId: string, serverUrl: string) => request<{ ok: boolean; message: string }>("POST", `/rooms/${roomId}/live/destinations/probe`, { server_url: serverUrl }),
  probeLiveDestination: (roomId: string, id: string) => request<{ ok: boolean; message: string }>("POST", `/rooms/${roomId}/live/destinations/${id}/probe`),
  toggleLiveDestination: (meetingId: string, id: string, enabled: boolean) => request<LiveState>("POST", `/meetings/${meetingId}/live/destinations/${id}`, { enabled }),
  liveState: (meetingId: string) => request<LiveState>("GET", `/meetings/${meetingId}/live`),
  liveExtend: (meetingId: string) => request<{ ends_at: string }>("POST", `/meetings/${meetingId}/live/extend`),
  setLive: (meetingId: string, enabled: boolean, options?: LiveStartOptions) => request<{ enabled: boolean }>("POST", `/meetings/${meetingId}/live`, options ? { enabled, options } : { enabled }),
  patchBroadcast: (roomId: string, id: string, body: { replay?: boolean; download?: boolean; link_days?: number; revoke?: boolean; password?: string | null }) => request<LiveRoomSettings>("PATCH", `/rooms/${roomId}/live/broadcasts/${id}`, body),
  /** Страница зрителя: без входа в систему. */
  liveInfo: (token: string) => request<LiveViewerInfo>("GET", `/live/${encodeURIComponent(token)}`),
  liveAccess: (token: string, body: { password?: string; pass?: string; long?: boolean; viewer?: string; avoid?: string; want_low?: boolean }) => request<LiveAccess>("POST", `/live/${encodeURIComponent(token)}/access`, body),
  liveReplay: (token: string, body: { password?: string; pass?: string; viewer?: string }) => request<LiveReplay>("POST", `/live/${encodeURIComponent(token)}/replay`, body),
  liveViewer: (token: string, body: { display_name: string; email: string | null; materials_consent: boolean }) => request<LiveViewerReg>("POST", `/live/${encodeURIComponent(token)}/viewer`, body),
  liveAsk: (token: string, body: { viewer: string; text: string; pass?: string }) => request<LiveQuestion>("POST", `/live/${encodeURIComponent(token)}/questions`, body),
  liveMyQuestions: (token: string, viewer: string) => request<{ items: LiveQuestion[]; open: boolean }>("GET", `/live/${encodeURIComponent(token)}/questions?viewer=${encodeURIComponent(viewer)}`),
  liveQuestions: (meetingId: string) => request<LiveQuestionFeed>("GET", `/meetings/${meetingId}/live/questions`),
  liveQuestionSet: (meetingId: string, id: string, status: LiveQuestion["status"]) => request<LiveQuestion>("PATCH", `/meetings/${meetingId}/live/questions/${id}`, { status }),
  livePing: (token: string, vid: string, stats?: unknown) => request<{ viewers: number }>("POST", `/live/${encodeURIComponent(token)}/ping`, { vid, ...(stats ? { stats } : {}) }),
  liveDiag: (meetingId: string, o: { ring: boolean; events: boolean }) => request<DiagState>("GET", `/meetings/${meetingId}/live/diag?ring=${o.ring}&events=${o.events}`),
  liveDiagClient: (meetingId: string, stats: unknown) => request<void>("POST", `/meetings/${meetingId}/live/diag/client`, { stats }),
  liveDiagAccess: (token: string) => request<{ allowed: boolean; meeting_id?: string | null }>("GET", `/live/${encodeURIComponent(token)}/diag`),
  liveDiagEvents: (bid: string, q: { level?: string; component?: string }) => request<{ items: DiagEvent[] }>("GET", `/live-diag/${bid}/events?limit=300${q.level ? `&level=${q.level}` : ""}${q.component ? `&component=${q.component}` : ""}`),
  liveDiagSeries: (bid: string) => request<{ keys: string[]; points: DiagSample[] }>("GET", `/live-diag/${bid}/series`),
  liveDiagHistory: (roomId: string) => request<{ items: DiagHistoryItem[] }>("GET", `/rooms/${roomId}/live/diag/history`),
  adminLiveDiagHistory: () => request<{ items: DiagHistoryItem[] }>("GET", "/admin/live/diag/history"),
  liveDiagExportUrl: (bid: string, format: "txt" | "json" | "report") => `/api/v1/live-diag/${bid}/export?format=${format}`,
  setRecording: (meetingId: string, enabled: boolean) => request<{ enabled: boolean }>("POST", `/meetings/${meetingId}/recording`, { enabled }),
  /** «Остановить / возобновить транскрибацию»: звонок и запись аудио не затрагиваются. */
  micOwner: (meetingId: string, identity: string) => request<void>("POST", `/meetings/${meetingId}/mic-owner`, { identity }),
  setTranscription: (meetingId: string, enabled: boolean) => request<{ enabled: boolean }>("POST", `/meetings/${meetingId}/transcription`, { enabled }),
  floor: (meetingId: string) => request<FloorState>("GET", `/meetings/${meetingId}/floor`),
  /** «Дать слово» / «Забрать слово»: временное право до конца встречи. */
  setFloor: (meetingId: string, identity: string, granted: boolean) => request<{ identity: string; granted: boolean }>("POST", `/meetings/${meetingId}/moderation/floor`, { identity, granted }),
  kick: (meetingId: string, identity: string) => request<{ identity: string; removed: boolean }>("POST", `/meetings/${meetingId}/moderation/kick`, { identity }),

  /** «Настройки комнаты» для руководителя. */
  manage: {
    get: (roomId: string) => request<RoomManage>("GET", `/rooms/${roomId}/manage`),
    patch: (roomId: string, body: Record<string, unknown>) => request<RoomManage>("PATCH", `/rooms/${roomId}/manage`, body),
    guestLink: (roomId: string, action: "issue" | "rotate" | "revoke") => request<RoomManage>("POST", `/rooms/${roomId}/manage/guest-link/${action}`),
    search: (roomId: string, kind: "group" | "user", q: string) => request<DirHit[]>("GET", `/rooms/${roomId}/manage/directory?kind=${kind}&q=${encodeURIComponent(q)}`),
    /** Кому уйдёт рассылка по этим (даже несохранённым) настройкам: адреса из каталога, у кого адреса нет, что запрещено политикой. */
    meetingSettings: (meetingId: string) => request<MeetingSettings>("GET", `/meetings/${meetingId}/settings`),
    saveMeetingSettings: (meetingId: string, body: { delivery?: MailDeliverySpec | null; llm?: LlmChoice | null; llm_summary?: LlmChoice | null }) => request<MeetingSettings>("PUT", `/meetings/${meetingId}/settings`, body),
    phone: (roomId: string) => request<PhoneState>("GET", `/rooms/${roomId}/phone`),
    phoneCall: (roomId: string, body: { number?: string; contact?: number }) => request<{ guest_id: string; identity: string; display_name: string; profile: string }>("POST", `/rooms/${roomId}/phone/call`, body),
    phoneHangup: (roomId: string, guestId: string) => request<{ ok: boolean }>("POST", `/rooms/${roomId}/phone/hangup`, { guest_id: guestId }),
    deliveryPreview: (roomId: string, spec: MailDeliverySpec) =>
      request<{ recipients: DeliveryRecipient[]; by_material?: Record<string, DeliveryRecipient[]> | null; participants_by_meeting: boolean; mail_configured: boolean; allowed_domains: string[]; materials: DeliveryMaterialInfo[] }>("POST", `/rooms/${roomId}/manage/delivery-preview`, { mail_delivery: spec }),
  },
  /** Ручная отправка материалов завершённой встречи (руководитель комнаты / администратор). */
  access: {
    get: (meetingId: string) => request<AccessState>("GET", `/meetings/${meetingId}/access`),
    search: (meetingId: string, kind: "user" | "group", q: string) => request<(DirHit & { has_access?: boolean })[]>("GET", `/meetings/${meetingId}/access/search?kind=${kind}&q=${encodeURIComponent(q)}`),
    grant: (meetingId: string, h: DirHit) => request<{ ok: boolean }>("POST", `/meetings/${meetingId}/access`, { ref: h.ref, sam: h.sam, name: h.name, email: h.email }),
    groupMembers: (meetingId: string, dn: string) => request<{ count: number; too_many: boolean; max: number; sample: string[] }>("GET", `/meetings/${meetingId}/access/group-members?dn=${encodeURIComponent(dn)}`),
    grantGroup: (meetingId: string, dn: string, confirmCount: number) => request<{ ok: boolean; added: number }>("POST", `/meetings/${meetingId}/access/group`, { dn, confirm_count: confirmCount }),
    revoke: (meetingId: string, userId: string) => request<void>("DELETE", `/meetings/${meetingId}/access/${userId}`),
  },
  roomJournal: (roomId: string, p: Record<string, string>) => request<RoomJournal>("GET", `/rooms/${roomId}/journal?${new URLSearchParams(p).toString()}`),
  delivery: {
    preview: (meetingId: string) => request<DeliveryPlan>("GET", `/meetings/${meetingId}/delivery`),
    send: (meetingId: string, kinds: string[], emails: string[], extra: { template_id?: string | null; subject?: string; body?: string; formats?: string[]; names?: Record<string, string> } = {}) =>
      request<{ batch_id: string; queued: number; skipped: { name: string; email: string; reason: string }[]; kinds: string[]; unavailable: string[] }>("POST", `/meetings/${meetingId}/delivery/send`, { kinds, emails, ...extra }),
    log: (meetingId: string) => request<DeliveryLogRow[]>("GET", `/meetings/${meetingId}/delivery/log`),
  },
  mailTemplateNames: () => request<{ items: { id: string; name: string; is_default: boolean }[]; formats: string[] }>("GET", "/mail-templates"),
  mailTemplates: {
    list: () => request<{ items: MailTemplate[]; variables: { name: string; describe: string }[]; materials: { kind: string; label: string }[] }>("GET", "/admin/mail/templates"),
    create: (b: Partial<MailTemplate>) => request<MailTemplate>("POST", "/admin/mail/templates", b),
    update: (id: string, b: Partial<MailTemplate>) => request<MailTemplate>("PUT", `/admin/mail/templates/${id}`, b),
    remove: (id: string) => request<void>("DELETE", `/admin/mail/templates/${id}`),
  },

  roomMemory: {
    get: (roomId: string) => request<RoomMemoryState>("GET", `/rooms/${roomId}/memory`),
    settings: (roomId: string, b: { mode?: "on" | "off"; keep?: boolean }) => request<{ mode: string; keep: boolean; maps_queued: number }>("POST", `/rooms/${roomId}/memory/settings`, b),
    refresh: (roomId: string) => request<{ maps_queued: number }>("POST", `/rooms/${roomId}/memory/refresh`),
    editThread: (roomId: string, id: string, b: { title?: string; state?: string | null; author?: string; note?: string }) => request<{ ok: boolean }>("PATCH", `/rooms/${roomId}/memory/threads/${id}`, b),
    merge: (roomId: string, id: string, into: string) => request<{ into: string }>("POST", `/rooms/${roomId}/memory/threads/${id}/merge`, { into }),
    split: (roomId: string, id: string, meetingId: string, topicId: string) => request<{ thread: string }>("POST", `/rooms/${roomId}/memory/threads/${id}/split`, { meeting_id: meetingId, topic_id: topicId }),
    feedback: (roomId: string, key: string, status: "useful" | "dismissed" | null) => request<{ ok: boolean }>("POST", `/rooms/${roomId}/memory/observations/feedback`, { key, status }),
    ask: (roomId: string, question: string) => request<MemoryAnswer>("POST", `/rooms/${roomId}/memory/ask`, { question }),
  },
  conversationMap: (meetingId: string) => request<MapState>("GET", `/meetings/${meetingId}/map`),
  createMap: (meetingId: string, llmOnce?: string, anonymize?: "on" | "off") => request<{ status: string }>("POST", `/meetings/${meetingId}/map`, llmOnce || anonymize ? { ...(llmOnce ? { llm_once: llmOnce } : {}), ...(anonymize ? { anonymize } : {}) } : undefined),
  restoreMap: (meetingId: string) => request<MapState>("POST", `/meetings/${meetingId}/map/restore`),
  editMapTopic: (meetingId: string, topicId: string, patch: MapTopicEdit) => request<MapState>("PATCH", `/meetings/${meetingId}/map/topics/${encodeURIComponent(topicId)}`, patch),
  logBoardExport: (meetingId: string, format: string, pages: number) => request<void>("POST", `/meetings/${meetingId}/whiteboard/export`, { format, pages }),
  logMapExport: (meetingId: string) => request<void>("POST", `/meetings/${meetingId}/map/export`),

  protocols: (meetingId: string) => request<ProtocolItem[]>("GET", `/meetings/${meetingId}/protocols`),
  protocol: (meetingId: string, id: string) => request<ProtocolItem>("GET", `/meetings/${meetingId}/protocols/${id}`),
  defaultInstruction: (meetingId: string, kind: ProtocolKind, llm = "", anonymize = "") =>
    request<{ kind: string; instruction: string; builtin?: boolean; plan?: ProtocolPlan; can_override?: boolean; llm_choices?: LlmChoiceOnce[] }>(
      "GET", `/meetings/${meetingId}/protocols/default-instruction?kind=${kind}${llm ? `&llm=${encodeURIComponent(llm)}` : ""}${anonymize ? `&anonymize=${anonymize}` : ""}`),
  createProtocol: (meetingId: string, kind: ProtocolKind, instruction: string, llmOnce = "", anonymize = "") =>
    request<{ protocol_id: string }>("POST", `/meetings/${meetingId}/protocols`, { kind, instruction, ...(llmOnce ? { llm_once: llmOnce } : {}), ...(anonymize ? { anonymize } : {}) }),
  cancelProtocol: (meetingId: string, id: string) => request<{ protocol_id: string; status: string }>("POST", `/meetings/${meetingId}/protocols/${id}/cancel`),
  editProtocol: (meetingId: string, id: string, body: { content?: string; title?: string }) =>
    request<ProtocolItem>("PATCH", `/meetings/${meetingId}/protocols/${id}`, body),
  deleteProtocol: (meetingId: string, id: string) => request<void>("DELETE", `/meetings/${meetingId}/protocols/${id}`),
  protocolExportUrl: (meetingId: string, id: string, fmt: ExportFormat) => `/api/v1/meetings/${meetingId}/protocols/${id}/export?format=${fmt}`,

  templates: () => request<ProtocolTemplate[]>("GET", "/protocol-templates"),
  createTemplate: (body: { name: string; instruction: string; kind: string; scope: "global" | "user" }) => request<ProtocolTemplate>("POST", "/protocol-templates", body),
  updateTemplate: (id: string, body: Partial<{ name: string; instruction: string; kind: string }>) => request<ProtocolTemplate>("PUT", `/protocol-templates/${id}`, body),
  deleteTemplate: (id: string) => request<void>("DELETE", `/protocol-templates/${id}`),

  meetingRecordings: (id: string) => request<MeetingRecording[]>("GET", `/meetings/${id}/recordings`),
  mediaWaveform: (meetingId: string, recId: string) => request<WaveformData>("GET", `/meetings/${meetingId}/media/${recId}/waveform`),
  mediaSubtitles: (meetingId: string, recId: string) => request<SubtitleData>("GET", `/meetings/${meetingId}/media/${recId}/subtitles`),
  meetingMedia: (id: string) => request<MeetingMedia>("GET", `/meetings/${id}/media`),
  recordingUrl: (meetingId: string, recId: string) => `/api/v1/meetings/${meetingId}/recordings/${recId}`,
  deleteRecordings: (id: string) => request<void | { message: string }>("DELETE", `/meetings/${id}/recordings`),
  /** Убрать из учёта запись, удаление которой не завершилось (хранилище удалено из настроек или файл убран вручную). */
  forgetRecording: (meetingId: string, id: string) => request<void>("DELETE", `/meetings/${meetingId}/recordings/${id}?forget=1`),
  deleteMeeting: (id: string) => request<void>("DELETE", `/meetings/${id}`),

  // Клиентская диагностика: ошибки и метрики не должны влиять на работу, поэтому тихо игнорируются.
  // Гость в диагностику не пишет (эндпоинты для сотрудников; 401 означал бы «сессия гостя истекла»).
  clientEvent: (body: Record<string, unknown>) => { if (!guestToken) void request<void>("POST", "/client/events", body).catch(() => undefined); },
  clientMetrics: (body: Record<string, unknown>) => { if (!guestToken) void request<void>("POST", "/client/metrics", body).catch(() => undefined); },

  guest: {
    room: (token: string) => request<GuestRoomInfo>("GET", `/guest/room/${encodeURIComponent(token)}`),
    join: (token: string, contact: { display_name: string; email: string | null; materials_consent: boolean }, password?: string, acceptedDocuments: string[] = []) =>
      request<GuestJoinInfo>("POST", `/guest/room/${encodeURIComponent(token)}/join`, { ...contact, password: password || null, accepted_documents: acceptedDocuments }),
    rejoin: () => request<GuestJoinInfo>("POST", "/guest/session/rejoin"),
    leave: (session?: string) => request<void>("POST", "/guest/session/leave", undefined, undefined, 0, session),
  },

  legal: {
    doc: (kind: string) => request<LegalPublic>("GET", `/public/legal/${kind}`),
    pending: () => request<{ items: { kind: string; title: string; version: number }[] }>("GET", "/legal/pending"),
    consent: (kinds: string[]) => request<{ ok: boolean }>("POST", "/legal/consent", { kinds }),
  },
  admin: {
    site: {
      legal: () => request<{ items: LegalAdminDoc[] }>("GET", "/admin/site/legal"),
      saveLegal: (kind: string, body: { title?: string; draft_md?: string; require_consent?: boolean }) => request<LegalAdminDoc>("PUT", `/admin/site/legal/${kind}`, body),
      publish: (kind: string) => request<LegalAdminDoc>("POST", `/admin/site/legal/${kind}/publish`),
      unpublish: (kind: string) => request<LegalAdminDoc>("POST", `/admin/site/legal/${kind}/unpublish`),
      revisions: (kind: string) => request<{ items: LegalRevisionRow[] }>("GET", `/admin/site/legal/${kind}/revisions`),
      consents: (kind: string) => request<{ total: number; items: { subject_type: string; subject_name: string | null; version: number; accepted_at: string; ip: string | null }[] }>("GET", `/admin/site/legal/${kind}/consents`),
      uploadAsset: (kind: string, blob: Blob) => putBlob<{ kind: string; url: string }>(`/admin/site/assets/${kind}`, blob),
      deleteAsset: (kind: string) => request<void>("DELETE", `/admin/site/assets/${kind}`),
      reset: (group: string) => request<{ ok: boolean }>("POST", "/admin/site/reset", { group }),
      importZip: (blob: Blob) => putBlob<{ ok: boolean; assets: string[]; documents: string[] }>("/admin/site/import", blob),
    },
    rooms: (includeClosed = false) => request<RoomAdmin[]>("GET", `/admin/rooms${includeClosed ? "?include_closed=true" : ""}`),
    guestLink: (id: string, action: "rotate" | "revoke") => request<RoomAdmin>("POST", `/admin/rooms/${id}/guest-link/${action}`),
    createRoom: (body: Record<string, unknown>) => request<RoomAdmin>("POST", "/admin/rooms", body),
    roomTemplate: () => request<Pick<RoomManage, "video_enabled" | "llm_effective" | "llm_summary_effective" | "llm_options" | "sip_options">>("GET", "/admin/rooms/template"),
    patchRoom: (id: string, body: Record<string, unknown>) => request<RoomAdmin>("PATCH", `/admin/rooms/${id}`, body),
    deleteRoom: (id: string) => request<void>("DELETE", `/admin/rooms/${id}`),
    settings: (g: SettingsGroup) => request<SettingsValues>("GET", `/admin/settings/${g}`),
    privacy: {
      catalog: () => request<PrivacyCatalog>("GET", "/admin/privacy/catalog"),
      lab: (body: { text: string; profile: PrivacyProfile; participants?: string[]; draft?: Record<string, unknown> }) => request<PrivacyLabResult>("POST", "/admin/privacy/lab", body),
      labFile: (file: File, profile: PrivacyProfile, participants: string[]) =>
        putBlob<PrivacyLabResult>(`/admin/privacy/lab/file?name=${encodeURIComponent(file.name)}&profile=${profile}&participants=${encodeURIComponent(participants.join("\n"))}`, file, "POST"),
    },
    saveSettings: (g: SettingsGroup, body: SettingsValues) => request<SettingsValues>("PUT", `/admin/settings/${g}`, body),
    testSettings: (g: SettingsGroup) => request<TestResult>("POST", `/admin/settings/${g}/test`),
    users: (q = "", offset = 0) => request<AdminUser[]>("GET", `/admin/users?q=${encodeURIComponent(q)}&limit=100&offset=${offset}`),
    userSessions: (id: string) => request<{ items: SessionInfo[] }>("GET", `/admin/users/${id}/sessions`),
    endUserSessions: (id: string, pub?: string) => request<{ ended: number }>("DELETE", `/admin/users/${id}/sessions${pub ? `?pub=${encodeURIComponent(pub)}` : ""}`),
    setUserActive: (id: string, is_active: boolean) => request<{ id: string; is_active: boolean }>("PATCH", `/admin/users/${id}`, { is_active }),
    search: (kind: "group" | "user", q: string) => request<DirHit[]>("GET", `/admin/directory/search?kind=${kind}&q=${encodeURIComponent(q)}`),
    meetings: (active?: boolean, offset = 0) => request<Meeting[]>("GET", `/admin/meetings?limit=50&offset=${offset}${active === undefined ? "" : `&active=${active}`}`),
    endMeeting: (id: string) => request<void>("POST", `/admin/meetings/${id}/end`),
    grants: (id: string) => request<Grant[]>("GET", `/admin/meetings/${id}/grants`),
    addGrant: (id: string, userId: string) => request<{ ok: boolean }>("POST", `/admin/meetings/${id}/grants`, { user_id: userId }),
    removeGrant: (id: string, userId: string) => request<void>("DELETE", `/admin/meetings/${id}/grants/${userId}`),
    system: () => request<SystemStatus>("GET", "/admin/system"),
    attention: (refresh = false) => request<AttentionInfo>("GET", `/admin/attention${refresh ? "?refresh=1" : ""}`),
    audit: (offset = 0, f: AuditFilter = {}) => request<AuditRow[]>("GET", `/admin/audit?limit=100&offset=${offset}&${auditParams(f)}`),
    auditExportUrl: (format: "csv" | "json", f: AuditFilter = {}) => `/api/v1/admin/audit/export?format=${format}&${auditParams(f)}`,
    auditVerify: () => request<AuditVerify>("GET", "/admin/audit/verify"),
    recordings: (offset = 0) => request<RecordingRow[]>("GET", `/admin/recordings?limit=100&offset=${offset}`),

    journal: (qy: JournalQuery, beforeId?: number, limit = 100, afterId?: number) => request<JournalPage>("GET", `/admin/journal?${journalParams(qy, beforeId, limit, afterId)}`),
    journalFacets: () => request<JournalFacets>("GET", "/admin/journal/facets"),
    journalStats: () => request<JournalStats>("GET", "/admin/journal/stats"),
    journalDelete: (body: { ids: number[] } | ({ all_matching: true } & JournalQuery)) => request<{ deleted: number }>("POST", "/admin/journal/delete", body),
    journalPurge: () => request<{ db: number; external_days: number }>("POST", "/admin/journal/purge-now"),
    journalExportUrl: (range: "24h" | "7d" | "30d" | "all") => `/api/v1/admin/journal/export?range=${range}`,

    updates: () => request<UpdatesOverview>("GET", "/admin/updates"),
    updatesCheck: () => request<{ request_id: string }>("POST", "/admin/updates/check"),
    updatesPing: () => request<{ request_id: string }>("POST", "/admin/updates/ping"),
    updateChanges: (from: string, to: string) => request<UpdateChanges>("GET", `/admin/updates/changes?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`),
    updatesRun: (body: { confirm: true; force_build: boolean; pull: boolean; allow_docker_recovery?: boolean }) => request<{ request_id: string }>("POST", "/admin/updates/run", body),
    updatesDocker: (body: { op: DockerMaintenanceOp; confirm?: true }) => request<{ request_id: string }>("POST", "/admin/updates/docker", body),
    updatesLog: (offset: number) => request<UpdateLog>("GET", `/admin/updates/log?offset=${offset}`),
    updateComponents: (refresh = false) => request<ComponentsInfo>("GET", `/admin/updates/components${refresh ? "?refresh=true" : ""}`),

    profiles: (kind: ProfileKind) => request<ApiProfile[]>("GET", `/admin/api-profiles?kind=${kind}`),
    createProfile: (body: { kind: ProfileKind; name: string; config: Record<string, unknown>; secret?: string; make_default?: boolean }) => request<ApiProfile>("POST", "/admin/api-profiles", body),
    updateProfile: (id: string, body: { name?: string; config?: Record<string, unknown>; secret?: string | null }) => request<ApiProfile>("PATCH", `/admin/api-profiles/${id}`, body),
    deleteProfile: (id: string) => request<void>("DELETE", `/admin/api-profiles/${id}`),
    setDefaultProfile: (kind: ProfileKind, profileId: string) => request<{ ok: boolean }>("PUT", "/admin/api-profiles/default", { kind, profile_id: profileId }),
    testProfile: (kind: ProfileKind, id: string) => request<TestResult>("POST", `/admin/api-profiles/${id}/test?kind=${kind}`),
    ldapProfiles: () => request<{ items: LdapProfile[]; env: { configured: boolean; uris: string[]; base_dn: string }; errors: Record<string, string>; active: boolean; legacy: LegacyLdap; boot_errors: Record<string, string> }>("GET", "/admin/ldap-profiles"),
    ldapLegacyImport: () => request<{ profiles: string[]; ca_added: number; groups_added: number }>("POST", "/admin/ldap-legacy/import"),
    sipStatus: () => request<SipStatus>("GET", "/admin/sip/status"),
    sipProfiles: () => request<{ items: SipProfile[] }>("GET", "/admin/sip/profiles"),
    createSip: (body: Record<string, unknown>) => request<SipProfile>("POST", "/admin/sip/profiles", body),
    updateSip: (id: string, body: Record<string, unknown>) => request<SipProfile>("PATCH", `/admin/sip/profiles/${id}`, body),
    deleteSip: (id: string) => request<void>("DELETE", `/admin/sip/profiles/${id}`),
    syncSip: (id: string) => request<{ ok: boolean | null; message: string }>("POST", `/admin/sip/profiles/${id}/sync`),
    checkSip: (id: string) => request<DiagResult>("POST", `/admin/sip/profiles/${id}/check`),
    outlookStatus: () => request<{ checks: OutlookCheck[]; base: string; ok: boolean; conferences: number; enabled: boolean }>("GET", "/admin/outlook/status"),
    outlookMeetings: () => request<{ items: OutlookConference[] }>("GET", "/admin/outlook/meetings"),
    outlookEwsDetect: (url?: string) => request<{ servers: { url: string; reachable: boolean; status: number | null; schemes: string[]; recommended: string | null; message: string }[]; recommended: string | null; label: string; message: string }>("POST", "/admin/outlook/ews-detect", { url }),
    outlookSyncTest: (mailbox: string) => request<{ ok: boolean; message: string; ms: number }>("POST", "/admin/outlook/sync-test", { mailbox }),
    outlookSyncRun: () => request<{ checked: number; cancelled: number; rescheduled: number; error: number; ok: number }>("POST", "/admin/outlook/sync-run"),
    sipGuide: (profileId?: string) => request<SipGuide>("GET", `/admin/sip/guide${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`),
    sipCalls: (q: { direction?: string; result?: string; limit?: number } = {}) => request<{ items: SipCallRow[] }>("GET", `/admin/sip/calls?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]))}`),
    sipSummary: (id: string) => request<{ summary: SipSummaryItem[]; at: string | null }>("GET", `/admin/sip/profiles/${id}/summary`),
    sipConfirmAudio: (id: string, heard: boolean) => request<{ summary: SipSummaryItem[] }>("POST", `/admin/sip/profiles/${id}/confirm-audio`, { heard }),
    testCallSip: (id: string, number: string) => request<{ ok: boolean; message: string; ms: number; sip_status?: number | null; summary?: SipSummaryItem[] }>("POST", `/admin/sip/profiles/${id}/test-call`, { number }),
    localLlmTest: () => request<{ ok: boolean; message: string; ms: number }>("POST", "/admin/llm/local/test"),
    repairs: () => request<RepairsInfo>("GET", "/admin/updates/repairs"),
    repairsScan: () => request<{ request_id: string }>("POST", "/admin/updates/repairs/scan"),
    repairFix: (id: string) => request<{ request_id?: string; done?: boolean }>("POST", `/admin/updates/repairs/${encodeURIComponent(id)}/fix`),
    createLdap: (body: Record<string, unknown>) => request<LdapProfile>("POST", "/admin/ldap-profiles", body),
    updateLdap: (id: string, body: Record<string, unknown>) => request<LdapProfile>("PATCH", `/admin/ldap-profiles/${id}`, body),
    deleteLdap: (id: string) => request<void>("DELETE", `/admin/ldap-profiles/${id}`),
    moveLdap: (id: string, direction: -1 | 1) => request<{ items: LdapProfile[] }>("POST", `/admin/ldap-profiles/${id}/move`, { direction }),
    testLdap: (id: string) => request<DiagResult>("POST", `/admin/ldap-profiles/${id}/test`),
    caList: () => request<{ items: CaCert[] }>("GET", "/admin/ca"),
    caInspect: (body: { pem?: string; data_base64?: string }) => request<{ items: CaInfo[] }>("POST", "/admin/ca/inspect", body),
    caAdd: (body: { pem?: string; data_base64?: string; label?: string; confirm_non_ca?: boolean }) => request<{ added: CaInfo[]; already_present: CaInfo[] }>("POST", "/admin/ca", body),
    caDelete: (id: string) => request<void>("DELETE", `/admin/ca/${id}`),
    localAdmin: () => request<LocalAdminInfo>("GET", "/admin/local-admin"),
    autoUpdate: () => request<AutoUpdateInfo>("GET", "/admin/updates/auto"),
    autoUpdateRun: () => request<{ started: boolean }>("POST", "/admin/updates/auto/run"),
    effectiveModels: () => request<EffectiveModels>("GET", "/admin/llm/effective"),
    modelStats: (f: { days?: number; kind?: string; where?: string; archived?: boolean } = {}) =>
      request<{ documents: number; models: ModelStat[]; archived_hidden: number }>("GET", `/admin/llm/stats?days=${f.days ?? 0}&kind=${f.kind ?? ""}&where=${f.where ?? ""}&archived=${f.archived ? "true" : "false"}`),
    llmChoices: () => request<LlmChoices>("GET", "/admin/llm/choices"),
    llmDiagnose: (target: string) => request<LlmDiagnose>("POST", "/admin/llm/diagnose", { target }),
    accessStatus: () => request<AccessStatus>("GET", "/admin/access/status"),
    accessCheckUser: (login: string) => request<AccessCheck>("POST", "/admin/access/check-user", { login }),
    setupStatus: () => request<SetupStatus>("GET", "/admin/setup/status"),
    setupCheck: () => request<SetupStatus>("POST", "/admin/setup/check"),
    setupComplete: (skipped: string[]) => request<{ completed: boolean }>("POST", "/admin/setup/complete", { skipped }),
    mailProfiles: () => request<{ items: MailProfile[] }>("GET", "/admin/mail/profiles"),
    createMail: (body: Record<string, unknown>) => request<MailProfile>("POST", "/admin/mail/profiles", body),
    updateMail: (id: string, body: Record<string, unknown>) => request<MailProfile>("PATCH", `/admin/mail/profiles/${id}`, body),
    deleteMail: (id: string) => request<void>("DELETE", `/admin/mail/profiles/${id}`),
    activateMail: (id: string) => request<MailProfile>("POST", `/admin/mail/profiles/${id}/activate`),
    checkMail: (id: string) => request<DiagResult>("POST", `/admin/mail/profiles/${id}/check`),
    testMail: (id: string, to: string) => request<{ ok: boolean; message: string }>("POST", `/admin/mail/profiles/${id}/test-send`, { to }),
    mailMessages: (state = "", q = "", offset = 0) => request<{ items: MailMessageRow[]; counts: Record<string, number> }>("GET", `/admin/mail/messages?limit=100&offset=${offset}&state=${state}&q=${encodeURIComponent(q)}`),
    retryMail: (id: string) => request<MailMessageRow>("POST", `/admin/mail/messages/${id}/retry`),
    syncOverview: () => request<SyncOverview>("GET", "/admin/storage-sync"),
    syncRun: (force = false) => request<{ run_id: string }>("POST", "/admin/storage-sync/run", { force }),
    syncDetail: (id: string) => request<SyncRun>("GET", `/admin/storage-sync/runs/${id}`),
    archiveOverview: () => request<ArchiveOverview>("GET", "/admin/storage-sync/archive"),
    archivePreview: (profile_id: string) => request<ArchivePreview>("POST", "/admin/storage-sync/archive/preview", { profile_id }),
    archiveApply: (profile_id: string, token: string) => request<{ batch_id: string; count: number }>("POST", "/admin/storage-sync/archive/apply", { profile_id, token, confirm: true }),
    archiveUndo: (batch_id: string) => request<{ batch_id: string; returned: number; skipped: Record<string, number> }>("POST", "/admin/storage-sync/archive/undo", { batch_id }),
    storages: () => request<{ items: StorageProfile[]; folders: string[] }>("GET", "/admin/storages"),
    createStorage: (body: { name: string; kind: "local" | "smb"; config: Record<string, string | boolean>; secret?: string }) => request<StorageProfile>("POST", "/admin/storages", body),
    updateStorage: (id: string, body: { name?: string; config?: Record<string, string | boolean>; secret?: string | null }) => request<StorageProfile>("PATCH", `/admin/storages/${id}`, body),
    deleteStorage: (id: string) => request<void>("DELETE", `/admin/storages/${id}`),
    testStorage: (id: string) => request<TestResult>("POST", `/admin/storages/${id}/test`),
    performance: () => request<PerfData>("GET", "/admin/performance"),
    restoreOverview: () => request<{ jobs: RestoreJobView[]; limits: { max_items: number } }>("GET", "/admin/restore"),
    restoreJob: (id: string) => request<RestoreJobView>("GET", `/admin/restore/jobs/${id}`),
    restoreScan: (subpath: string, deep: boolean) => request<RestoreJobView>("POST", "/admin/restore/scan", { subpath, deep }),
    restoreCancel: (id: string) => request<{ id: string; cancelling: boolean }>("POST", `/admin/restore/jobs/${id}/cancel`),
    restoreApply: (scanId: string, items: string[]) => request<RestoreJobView>("POST", "/admin/restore/apply", { scan_id: scanId, items, confirm: true }),
    network: () => request<NetworkInfo>("GET", "/admin/network"),
    ipDiagnostics: () => request<IpDiagnostics>("GET", "/admin/security/ip-diagnostics"),
    ipAccess: () => request<IpAccessState>("GET", "/admin/security/ip-access"),
    ipAccessSettings: (body: Record<string, unknown>) => request<IpAccessState>("PUT", "/admin/security/ip-access/settings", body),
    ipAccessConfirm: () => request<IpAccessState>("POST", "/admin/security/ip-access/confirm"),
    ipAccessAdd: (body: { cidr: string; comment: string; enabled?: boolean }) => request<IpAccessState>("POST", "/admin/security/ip-access/entries", body),
    ipAccessUpdate: (id: string, body: Record<string, unknown>) => request<IpAccessState>("PATCH", `/admin/security/ip-access/entries/${id}`, body),
    ipAccessDelete: (id: string, body: Record<string, unknown> = {}) => request<IpAccessState>("DELETE", `/admin/security/ip-access/entries/${id}`, body),
    captchaTestChallenge: () => request<CaptchaTestStart>("POST", "/admin/security/captcha-test/challenge"),
    captchaTestVerify: (body: { id?: string; answer?: string; solution?: string }) => request<CaptchaTestVerdict>("POST", "/admin/security/captcha-test/verify", body),
    secOverview: () => request<SecOverview>("GET", "/admin/security/overview"),
    secEvents: (q: Record<string, string | number>) => request<{ total: number; items: SecEvent[]; kinds: { id: string; title: string }[] }>("GET", `/admin/security/events?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== "" && v != null).map(([k, v]) => [k, String(v)]))}`),
    secEventsExportUrl: (q: Record<string, string | number>, format: "csv" | "json") => `/api/v1/admin/security/events/export?${new URLSearchParams({ ...Object.fromEntries(Object.entries(q).filter(([, v]) => v !== "" && v != null).map(([k, v]) => [k, String(v)])), format })}`,
    secBlocks: () => request<{ items: SecBlock[] }>("GET", "/admin/security/blocks"),
    secUnblock: (ip: string) => request<{ ok: boolean }>("POST", "/admin/security/blocks/unblock", { ip }),
    secBlock: (body: { ip: string; minutes: number; reason: string; confirm_shared?: boolean }) => request<{ ok: boolean; until: number }>("POST", "/admin/security/blocks", body),
    secActivity: (ip: string) => request<{ ip: string; items: SecEvent[] }>("GET", `/admin/security/activity?ip=${encodeURIComponent(ip)}`),
    waf: () => request<WafState>("GET", "/admin/security/waf"),
    wafUpdate: (body: Record<string, unknown>) => request<WafState>("PUT", "/admin/security/waf", body),
    loginProtectionStatus: () => request<{ blocked_now: number }>("GET", "/admin/security/login-protection/status"),
    networkProbe: () => request<NetworkProbe>("POST", "/admin/network/probe"),
    networkMedia: () => request<MediaNet>("GET", "/admin/network/media"),
    networkMediaProbe: () => request<MediaNet>("POST", "/admin/network/media/probe"),
    resetTotp: (userId: string, password: string) => request<void>("POST", `/admin/users/${userId}/totp/reset`, { password }),
    autoBackup: () => request<AutoBackupStatus>("GET", "/admin/auto-backup"),
    autoBackupSave: (body: Partial<Omit<AutoBackupStatus["settings"], "archive_key_set">>) => request<AutoBackupStatus>("PUT", "/admin/auto-backup/settings", body),
    autoBackupKey: (password: string) => request<{ key: string }>("POST", "/admin/auto-backup/key", { password }),
    autoBackupTest: () => request<{ message: string }>("POST", "/admin/auto-backup/test"),
    autoBackupRun: () => request<AutoBackupRun>("POST", "/admin/auto-backup/run"),
    autoBackupVerify: (name?: string) => request<AutoBackupRun>("POST", "/admin/auto-backup/verify", { name: name ?? null }),
    autoBackupFiles: () => request<{ name: string; size_bytes: number | null }[]>("GET", "/admin/auto-backup/files"),
    autoBackupDownload: (name: string, password: string) =>
      configRequest<Blob>("/admin/auto-backup/download", JSON.stringify({ name, password }), { "Content-Type": "application/json" }, false).then((r) => r.data),
    configInfo: () => request<ConfigInfo>("GET", "/admin/config/info"),
    configExport: async (adminPassword: string): Promise<{ blob: Blob; password: string; filename: string }> => {
      const { data, res } = await configRequest<Blob>("/admin/config/export", JSON.stringify({ password: adminPassword }), { "Content-Type": "application/json" }, false);
      const cd = res.headers.get("Content-Disposition") ?? "";
      return { blob: data, password: res.headers.get("X-Archive-Password") ?? "", filename: /filename="([^"]+)"/.exec(cd)?.[1] ?? "peregovorka-config.pgcfg" };
    },
    configInspect: (file: Blob) => configRequest<ConfigHeader>("/admin/config/import/inspect", file, { "Content-Type": "application/octet-stream" }).then((r) => r.data),
    configPreview: (file: Blob, archivePassword: string) => configRequest<ConfigPreview>("/admin/config/import/preview", file, { "Content-Type": "application/octet-stream", "X-Archive-Password": archivePassword }).then((r) => r.data),
    configApply: (file: Blob, archivePassword: string, adminPassword: string) =>
      configRequest<ConfigReport>("/admin/config/import/apply", file, { "Content-Type": "application/octet-stream", "X-Archive-Password": archivePassword, "X-Admin-Password": adminPassword, "X-Import-Confirm": "yes" }).then((r) => r.data),
    configRecheck: () => request<{ checks: ConfigCheck[]; summary: ConfigReport["summary"] }>("POST", "/admin/config/checks"),
    storageStats: () => request<StorageStats>("GET", "/admin/storage/stats"),
    storageStatsRefresh: () => request<{ started: boolean }>("POST", "/admin/storage/stats/refresh"),
    migrations: () => request<{ items: StorageMigration[]; groups: Record<string, string> }>("GET", "/admin/storage/migrations"),
    createMigration: (body: { source_id: string; target_id: string; groups: string[] | null }) => request<StorageMigration>("POST", "/admin/storage/migrations", body),
    migration: (id: string) => request<StorageMigrationDetail>("GET", `/admin/storage/migrations/${id}`),
    startMigration: (id: string) => request<StorageMigration>("POST", `/admin/storage/migrations/${id}/start`),
    cancelMigration: (id: string) => request<StorageMigration>("POST", `/admin/storage/migrations/${id}/cancel`),
    retryMigration: (id: string, overwrite: boolean) => request<StorageMigration>("POST", `/admin/storage/migrations/${id}/retry`, { overwrite }),
    keepMigration: (id: string) => request<StorageMigration>("POST", `/admin/storage/migrations/${id}/keep`),
    cleanMigration: (id: string, confirm: string) => request<StorageMigration>("POST", `/admin/storage/migrations/${id}/clean`, { confirm }),
    transfers: () => request<TransferJob[]>("GET", "/admin/storage/transfers"),
    startTransfer: (body: { direction: TransferJob["direction"]; meeting_id?: string }) => request<TransferJob>("POST", "/admin/storage/transfers", body),
    transfer: (id: string) => request<TransferDetail>("GET", `/admin/storage/transfers/${id}`),
    cancelTransfer: (id: string) => request<TransferJob>("POST", `/admin/storage/transfers/${id}/cancel`),
    resumeTransfer: (id: string) => request<TransferJob>("POST", `/admin/storage/transfers/${id}/resume`),
    retryExports: () => request<{ exported: number; still_failed: number }>("POST", "/admin/recordings/retry-exports"),
    runRetention: () => request<Record<string, number>>("POST", "/admin/retention/run"),
    meetingDiagnostics: (meetingId: string) => request<{ meeting: { id: string; room: string; started_at: string; ended_at: string | null; end_reason: string | null }; events: ClientEventRow[]; metrics: ClientMetricRow[]; lifecycle: ClientEventRow[]; retention_note: string }>("GET", `/admin/meetings/${meetingId}/diagnostics`),
    micByClient: (days = 30) => request<{ days: number; events: string[]; rows: MicByClientRow[] }>("GET", `/admin/client-diagnostics/microphone?days=${days}`),
    clientDiagnostics: () => request<{ events: ClientEventRow[]; metrics: ClientMetricRow[]; lifecycle: ClientEventRow[] }>("GET", "/admin/client-diagnostics"),
    diagnosticsReport: () => request<DiagnosticsReport>("GET", "/admin/diagnostics/report"),
    asrModels: () => request<AsrModels>("GET", "/admin/asr/models"),
    setAsrModel: (modelId: string) => request<{ ok: boolean; desired: string; note: string }>("PUT", "/admin/asr/active", { model_id: modelId }),
    apiScopes: () => request<{ scopes: { name: string; description: string }[]; rate_classes: string[] }>("GET", "/admin/public-api/scopes"),
    apiClients: () => request<PublicApiClient[]>("GET", "/admin/public-api/clients"),
    apiCreateClient: (b: PublicApiClientIn) => request<PublicApiClient>("POST", "/admin/public-api/clients", b),
    apiUpdateClient: (id: string, b: PublicApiClientIn) => request<PublicApiClient>("PATCH", `/admin/public-api/clients/${id}`, b),
    apiDeleteClient: (id: string) => request<void>("DELETE", `/admin/public-api/clients/${id}`),
    apiCreateKey: (clientId: string, b: { label?: string | null; expires_in_days?: number | null }) => request<PublicApiIssued>("POST", `/admin/public-api/clients/${clientId}/keys`, b),
    apiRotateKey: (keyPk: string, b: { grace_hours: number; expires_in_days?: number | null }) => request<PublicApiIssued>("POST", `/admin/public-api/keys/${keyPk}/rotate`, b),
    apiRevokeKey: (keyPk: string) => request<void>("POST", `/admin/public-api/keys/${keyPk}/revoke`),
    webhookEvents: () => request<{ name: string; description: string }[]>("GET", "/admin/public-api/webhook-events"),
    webhooks: () => request<WebhookEndpointItem[]>("GET", "/admin/public-api/webhooks"),
    webhookCreate: (b: WebhookEndpointIn) => request<WebhookIssued>("POST", "/admin/public-api/webhooks", b),
    webhookUpdate: (id: string, b: WebhookEndpointIn) => request<WebhookEndpointItem>("PATCH", `/admin/public-api/webhooks/${id}`, b),
    webhookDelete: (id: string) => request<void>("DELETE", `/admin/public-api/webhooks/${id}`),
    webhookRotate: (id: string, graceHours: number) => request<WebhookIssued>("POST", `/admin/public-api/webhooks/${id}/rotate-secret`, { grace_hours: graceHours }),
    webhookEnable: (id: string) => request<WebhookEndpointItem>("POST", `/admin/public-api/webhooks/${id}/enable`),
    webhookTest: (id: string) => request<{ ok: boolean; status: number | null; error: string | null; warning?: string | null }>("POST", `/admin/public-api/webhooks/${id}/test`),
    webhookDeliveries: (id: string, status?: string) => request<WebhookDeliveryItem[]>("GET", `/admin/public-api/webhooks/${id}/deliveries${status ? `?status=${status}` : ""}`),
    webhookRetry: (deliveryId: string) => request<{ ok: boolean }>("POST", `/admin/public-api/webhooks/deliveries/${deliveryId}/retry`),
    apiLog: (p: { client_id?: string; status_from?: number; before_id?: number; limit?: number }) => {
      const q = new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]));
      return request<PublicApiLogRow[]>("GET", `/admin/public-api/log?${q}`);
    },
    bitrixLookup: (email: string) => request<BitrixLookup>("POST", "/admin/bitrix24/lookup", { email }),
    bitrixSync: () => request<BitrixSync>("POST", "/admin/bitrix24/sync"),
    mfaCheck: () => request<MfaCheck>("POST", "/admin/multifactor/check"),
    mfaTest: (login: string) => request<MfaTest>("POST", "/admin/multifactor/test", { login }),
    mfaTestStatus: (challenge: string) => request<{ status: string }>("POST", "/admin/multifactor/test/status", { challenge }),
    bitrixDiagnose: () => request<BitrixDiagnose>("POST", "/admin/bitrix24/diagnose"),
    bitrixSyncUser: (user: string, apply: boolean) => request<BitrixUserSync>("POST", "/admin/bitrix24/sync-user", { user, apply }),
    asrTest: (modelId?: string, force = false) => request<AsrTestResult>("POST", "/admin/asr/test", { model_id: modelId, force }),
    asrCompare: (force = false) => request<AsrCompare>("POST", "/admin/asr/compare", { force }),
  },
};

export interface PerfAssessment { level: "ok" | "busy" | "overloaded"; reasons: string[]; active_meetings: number }
export interface PerfData {
  ts: number;
  assessment: PerfAssessment;
  host: { cpu_pct: number | null; cpus: number; load1: number | null; load5: number | null; load15: number | null; mem_total: number | null; mem_available: number | null; mem_used_pct: number | null;
          container: { cpu_pct: number | null; mem_bytes: number | null; mem_limit: number | null } };
  rooms: { active_meetings: number; participants: number; presentations: number; audience_in_presentations: number; top: { name: string; type: string; participants: number }[] };
  livekit: { available: boolean; rooms: number | null; participants: number | null; publishers: number | null; audio_tracks: number | null; video_tracks: number | null;
             in_kbps: number | null; out_kbps: number | null; dropped_pps: number | null; metrics: boolean; error?: string };
  asr: { ok: boolean; model_ready?: boolean; pipeline_ready?: boolean; pipeline_error?: string | null; queue_depth?: number | null; active_meetings?: number | null; avg_infer_ms?: number | null; avg_queue_ms?: number | null; rtf?: number | null; dropped?: number | null;
         errors?: number | null; torch_threads?: number | null; torch_interop_threads?: number | null; recorder_queue?: number | null; recorder_dropped?: number | null };
  db?: { pools: Record<string, { size?: number; max_overflow?: number; checked_out?: number; capacity?: number; saturation?: number }>; pool_timeouts: number; db_unavailable: number; redis_unavailable?: number; long_holds: number; longest_hold_s: number;
         last_long_hold: { pool: string; held_s: number; who: string } | null; leader?: { is_leader: boolean; instance: string | null };
         postgres: { ok: boolean; connections?: number; max_connections?: number; active?: number; idle?: number; idle_in_transaction?: number; idle_in_transaction_oldest_s?: number; error?: string; note?: string } };
  jobs: { gate: { concurrency: number; running: number; waiting: number; started: number; deferred: number; deferred_seconds: number; forced: number };
          protocols_pending: number; maps_pending: number; recordings_processing: number; storage_transfers_active: number };
  events: { channels: number; subscribers: number; messages: number; delivered: number; slow_dropped: number; queued: number };
  webrtc: { samples: number; rtt_ms: number | null; packet_loss_pct: number | null; jitter_ms: number | null; bitrate_in_kbps: number | null; bitrate_out_kbps: number | null; note: string };
  kernel: { ok: boolean; note?: string; params: Record<string, { value: number | null; recommended: number; ok: boolean | null }> };
  containers: { backend: { cpu_pct: number | null; mem_bytes: number | null; mem_limit: number | null }; note: string };
}

/** Общие функции запросов для модулей вне этого файла (чаты): те же CSRF, ошибки и обработка 401, что у `api`. */
export const http = { request, uploadBytes, putBlob, fetchBlob };
