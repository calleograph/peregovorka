import { expect, it, vi } from "vitest";
import { api } from "./api";
import { reportEvent } from "./clientEvents";

it("диагностика скрывает параметры доступа и не передаёт вложенные объекты за пределом обхода", () => {
  const send = vi.spyOn(api, "clientEvent").mockImplementation(() => {});
  try {
    const detail = "timeout?access_token=test-value";
    reportEvent("device_error", { reason: detail, detail, data: { list: [detail], nested: [[[[{ detail }]]]] } });
    expect(send).toHaveBeenCalledOnce();
    const body = JSON.stringify(send.mock.calls[0][0]);
    expect(body).toContain("timeout");
    expect(body).not.toContain("test-value");
  } finally {
    send.mockRestore();
  }
});
