import { expect, test } from "vitest";
import { failureDetails, httpError } from "./api";
import { multifactorFields } from "./pages/admin/fields";
import { changedSettings } from "./pages/admin/SettingsForm";

const saved = { enabled: false, api_url: "https://api.multifactor.ru", api_key: "", identity: "login", netbios: "", scope: "selected", members: [], local_admin: false };
const base = JSON.stringify([saved, []]);

test("сохраняются только изменённые поля: нетронутый адрес не уходит в запросе и не останавливается WAF", () => {
  expect(changedSettings(multifactorFields, { ...saved, api_key: "k" } as never, [], { api_secret: "s" }, base)).toEqual({ api_key: "k", api_secret: "s" });
  expect(changedSettings(multifactorFields, saved as never, [], {}, base)).toEqual({});
  const members = [{ subject_type: "user", subject_ref: "g", display_name: "Иванов" }];
  expect(changedSettings(multifactorFields, { ...saved, members, enabled: true } as never, [], {}, base)).toEqual({ enabled: true, members });
});

test("заголовки и обнулённые значения", () => {
  const fields = [{ name: "days", label: "", type: "number" as const }, { name: "h", label: "", type: "headers" as const }];
  const b = JSON.stringify([{ days: 5 }, []]);
  expect(changedSettings(fields, { days: null } as never, [], {}, b)).toEqual({ days: null });
  expect(Object.keys(changedSettings(fields, { days: 5 } as never, [{ name: "X-A", value: "1", secret: false } as never], {}, b))).toContain("extra_headers");
});

test("403 без пояснения — ответ не нашего сервера", () => {
  expect(httpError(403)).toContain("WAF");
  expect(httpError(500)).toBe("Ошибка 500");
});

test("подробности отказа: путь без параметров и номер из страницы прокси", () => {
  const t = failureDetails("PUT", "/admin/settings/multifactor?secret=1", "Forbidden\nTransaction ID: 01a2a974-b6a6-72d6-80c4-ce479b646e48", null);
  expect(t).toContain("PUT /api/v1/admin/settings/multifactor,");
  expect(t).toContain("номер отказа 01a2a974-b6a6-72d6-80c4-ce479b646e48");
  expect(t).not.toContain("secret");
});
