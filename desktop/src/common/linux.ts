// Linux: чистые правила интеграции с рабочим столом (проверяются тестами без Electron).
import type { Autostart } from "./policy";

/** Сеанс Wayland: захват экрана — только через системное окно выбора (XDG Desktop Portal + PipeWire), миниатюр всех окон приложению не дают. */
export function waylandSession(env: Record<string, string | undefined>, platform: string): boolean {
  return platform === "linux" && (env.XDG_SESSION_TYPE === "wayland" || !!env.WAYLAND_DISPLAY) && env.ELECTRON_OZONE_PLATFORM_HINT !== "x11";
}

/** Автозапуск по стандарту XDG (~/.config/autostart/peregovorka.desktop читают GNOME, KDE, Xfce, Cinnamon, MATE); «в трей» — с ключом --hidden. */
export function autostartEntry(mode: Autostart): string | null {
  if (mode === "off") return null;
  return ["[Desktop Entry]", "Type=Application", "Name=Peregovorka", "Comment=Видеовстречи и чаты организации",
    `Exec=peregovorka${mode === "tray" ? " --hidden" : ""}`, "Icon=peregovorka", "Terminal=false", "X-GNOME-Autostart-enabled=true", ""].join("\n");
}

/** macOS: агент запуска ~/Library/LaunchAgents/<label>.plist. Пункт входа (setLoginItemSettings) в macOS не передаёт ключей, а «свёрнутым» нужен --hidden. */
export function launchAgentPlist(mode: Autostart, exe: string, label: string): string | null {
  if (mode === "off") return null;
  const x = (v: string) => v.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const args = [exe, ...(mode === "tray" ? ["--hidden"] : [])].map((a) => `    <string>${x(a)}</string>`);
  return ['<?xml version="1.0" encoding="UTF-8"?>', '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
    '<plist version="1.0">', "<dict>", "  <key>Label</key>", `  <string>${x(label)}</string>`, "  <key>ProgramArguments</key>", "  <array>", ...args, "  </array>",
    "  <key>RunAtLoad</key>", "  <true/>", "</dict>", "</plist>", ""].join("\n");
}
