// Микрофон, динамики и камера, которые пользователь выбрал сам, запоминаются в браузере (и в приложении) между встречами,
// перезапусками и переподключением гарнитуры. Идентификатор устройства у Chromium постоянен для адреса сайта; если он сменился —
// ищем по названию. В приложении более поздняя правка «Настроек → Звук и видео» важнее выбора, сделанного до неё.
import { desktopMediaCached, pickByLabel } from "./desktopMedia";

export type DeviceKind = "audioinput" | "audiooutput" | "videoinput";
type Saved = { id: string; label: string; base?: string };
type Device = { deviceId: string; label: string; kind?: string };

const KEY = "pg.devices";

function load(): Partial<Record<DeviceKind, Saved>> {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "{}") as unknown;
    return v && typeof v === "object" ? v as Partial<Record<DeviceKind, Saved>> : {};
  } catch { return {}; }
}

/** Устройство, заданное в настройках приложения (undefined — не приложение; "" — системное по умолчанию). */
function appLabel(kind: DeviceKind): string | undefined {
  const m = desktopMediaCached();
  if (!m) return undefined;
  return kind === "audioinput" ? m.mic : kind === "audiooutput" ? m.speaker : m.camera;
}

/** Запомнить выбор пользователя. Без списка устройств название берётся из enumerateDevices. */
export async function rememberDevice(kind: DeviceKind, id: string, list?: Device[]): Promise<void> {
  if (!id) return;
  const all = list ?? await navigator.mediaDevices?.enumerateDevices().catch(() => []) ?? [];
  const label = all.find((d) => d.deviceId === id && (!d.kind || d.kind === kind))?.label ?? "";
  try { localStorage.setItem(KEY, JSON.stringify({ ...load(), [kind]: { id, label, base: appLabel(kind) } })); } catch { /* приватный режим */ }
}

/** Устройство, которое нужно выбрать из списка: запомненное, иначе из настроек приложения; undefined — системное по умолчанию. */
export function preferredDevice(kind: DeviceKind, list: Device[]): string | undefined {
  const own = list.filter((d) => d.deviceId && (!d.kind || d.kind === kind));
  const saved = load()[kind];
  const app = appLabel(kind);
  if (saved && (app === undefined || app === (saved.base ?? ""))) {
    const hit = own.find((d) => d.deviceId === saved.id) ?? (saved.label ? own.find((d) => d.label === saved.label) : undefined);
    if (hit) return hit.deviceId;          // не подключено — пока как в настройках приложения или системное; вернёмся, когда подключат
  }
  return app ? pickByLabel(own, app)?.deviceId : undefined;
}

/** Все три вида сразу — для входа без экрана проверки оборудования. */
export async function preferredDevices(): Promise<Partial<Record<DeviceKind, string>>> {
  const all = await navigator.mediaDevices?.enumerateDevices().catch(() => []) ?? [];
  return { audioinput: preferredDevice("audioinput", all), audiooutput: preferredDevice("audiooutput", all), videoinput: preferredDevice("videoinput", all) };
}
