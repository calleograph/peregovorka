import { PROJECT_URL } from "./projectUrl";

/** Текущий выпуск приложения для Windows. Строку с версией переписывает скрипт выпуска клиента (desktop/scripts/release.mjs), тест сверяет её с desktop/package.json. */
export const DESKTOP_VERSION = "1.9.0";
export const DESKTOP_SETUP_URL = `${PROJECT_URL}/releases/download/desktop-v${DESKTOP_VERSION}/Peregovorka-Setup-${DESKTOP_VERSION}.exe`;
/** Приложение для macOS: страница вики с выбором образа (Apple Silicon или Intel), первым запуском и разрешениями — образы не нотаризованы Apple, без инструкции не обойтись. */
export const DESKTOP_MAC_URL = `${PROJECT_URL}/wiki/Как-установить-приложение-для-macOS`;
/** Страница установки приложения для Linux (репозиторий APT Peregovorka на GitHub Pages): команда установки, пакет .deb, обновление через apt. */
export const DESKTOP_LINUX_URL = "https://calleograph.github.io/peregovorka-apt/";
