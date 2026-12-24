/** Вход с подтверждением через MULTIFACTOR на стороне страницы. `challenge` знает только окно, где вводили пароль: он лежит в sessionStorage этой вкладки и переживает уход на страницу
 *  MULTIFACTOR и возврат. Приложения Windows и Android чужой адрес открывают в браузере системы, а сами остаются на месте и ждут — тем же кодом. */
export interface MfaPending { challenge: string; url: string; until: number; path: string }
export type MfaReturn = { code?: string; error?: string; test?: boolean };

const KEY = "pg:mfa";
export const MFA_PATH = "/mfa";

export function readPending(now = Date.now()): MfaPending | null {
  try {
    const p = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as MfaPending | null;
    if (p && typeof p.challenge === "string" && safeUrl(p.url) && p.until > now) return p;
    sessionStorage.removeItem(KEY);
  } catch { /* хранилище закрыто: вход возможен, пока вкладка не ушла со страницы */ }
  return null;
}
export function savePending(p: MfaPending | null): void {
  try { if (p) sessionStorage.setItem(KEY, JSON.stringify(p)); else sessionStorage.removeItem(KEY); } catch { /* см. выше */ }
}
export const safeUrl = (u: unknown): boolean => typeof u === "string" && u.startsWith("https://");

/** Что пришло после «#» с адреса возврата. */
export function parseReturn(hash: string): MfaReturn {
  const h = hash.replace(/^#/, "");
  if (h === "test") return { test: true };
  const q = new URLSearchParams(h);
  return { ...(q.get("code") ? { code: q.get("code")! } : {}), ...(q.get("error") ? { error: q.get("error")! } : {}) };
}

const ERRORS: Record<string, string> = {
  mfa_expired: "Время подтверждения истекло. Войдите заново.",
  mfa_used: "Это подтверждение уже использовано. Войдите заново.",
  mfa_denied: "Вход не подтверждён в MULTIFACTOR. Войдите заново.",
  mfa_unavailable: "Служба MULTIFACTOR не отвечает, проверить подтверждение не удалось. Повторите вход через минуту.",
};
export const mfaError = (code: string): string => ERRORS[code] ?? "Ответ MULTIFACTOR не прошёл проверку. Войдите заново; если повторится — обратитесь к администратору.";
