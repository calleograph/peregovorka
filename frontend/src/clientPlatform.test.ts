import { describe, expect, it } from "vitest";
import { clientPlatform } from "./clientInfo";

const UA = {
  win: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
  mac: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
  linux: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
  android: "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36",
  iphone: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
  cros: "Mozilla/5.0 (X11; CrOS x86_64 15000.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
};

describe("clientPlatform — какое приложение подсветить в подвале", () => {
  it("узнаёт систему по строке браузера", () => {
    expect(clientPlatform({ userAgent: UA.win })).toBe("windows");
    expect(clientPlatform({ userAgent: UA.mac, maxTouchPoints: 0 })).toBe("macos");
    expect(clientPlatform({ userAgent: UA.linux })).toBe("linux");
    expect(clientPlatform({ userAgent: UA.android })).toBe("android");          // в строке Android есть и «Linux»
    expect(clientPlatform({ userAgent: UA.iphone })).toBe("iphone");
  });
  it("iPad с iPadOS представляется Mac — выдаёт его сенсорный экран", () => {
    expect(clientPlatform({ userAgent: UA.mac, maxTouchPoints: 5 })).toBe("iphone");
  });
  it("Client Hints важнее строки браузера; ChromeOS и само приложение — без подсветки", () => {
    expect(clientPlatform({ userAgent: UA.linux, userAgentData: { platform: "Windows" } })).toBe("windows");
    expect(clientPlatform({ userAgent: UA.cros, userAgentData: { platform: "Chrome OS" } })).toBeNull();
    expect(clientPlatform({ userAgent: `${UA.win} PeregovorkaDesktop/1.9.0` })).toBeNull();
  });
});
