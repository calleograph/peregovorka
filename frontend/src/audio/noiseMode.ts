import type { LocalAudioTrack } from "livekit-client";
import { RnnoiseProcessor, rnnoiseSupported } from "./rnnoise";

/** Режимы шумоподавления: выкл — без шумоподавления; стандартный — шумоподавление браузера; усиленный — RNNoise на устройстве (браузерное при этом выключается, чтобы не обрабатывать дважды). */
export type NoiseMode = "off" | "standard" | "enhanced";
export const NOISE_MODES: NoiseMode[] = ["off", "standard", "enhanced"];
export const NOISE_LABEL: Record<NoiseMode, string> = { off: "Выключено", standard: "Стандартное", enhanced: "Усиленное" };
export const NOISE_HINT: Record<NoiseMode, string> = {
  off: "Шумоподавление выключено. Эхоподавление и автоусиление настраиваются отдельно.",
  standard: "Шумоподавление браузера ослабляет шум вентилятора и другие фоновые звуки.",
  enhanced: "RNNoise и шумовой затвор ослабляют фоновый шум и короткие щелчки прямо на вашем устройстве. При сбое включается стандартное шумоподавление.",
};

export const isNoiseMode = (v: unknown): v is NoiseMode => v === "off" || v === "standard" || v === "enhanced";

/** Включать ли шумоподавление браузера при захвате: в «усиленном» режиме — нет (иначе двойная обработка искажает речь). */
export const browserNoiseSuppression = (m: NoiseMode): boolean => m === "standard";

/** Старые настройки хранили только флаг «шумоподавление включено»: выбор пользователя сохраняется. Если выбора нет — режим по умолчанию («усиленный»; не запустится на устройстве — само вернётся к стандартному). */
export const migrateNoiseMode = (stored: { noiseMode?: unknown; noiseSuppression?: unknown }): NoiseMode =>
  isNoiseMode(stored.noiseMode) ? stored.noiseMode : stored.noiseSuppression === false ? "off" : stored.noiseSuppression === true ? "standard" : "enhanced";

export interface NoiseResult { mode: NoiseMode; fellBack: boolean; reason?: string }

/** Вызывается последовательно для текущей публикации. setCapture применяет все настройки исходного микрофона. */
export async function applyNoiseMode(
  track: LocalAudioTrack, mode: NoiseMode,
  setCapture: (browserNs: boolean) => Promise<void>, onLateFailure: (reason: string) => void,
  isCurrent: () => boolean = () => true,
): Promise<NoiseResult | null> {
  const current = () => isCurrent() && !track.isStopped;
  if (!current()) return null;

  if (track.getProcessor()) await track.stopProcessor();
  if (!current()) return null;
  if (mode !== "enhanced") {
    await setCapture(browserNoiseSuppression(mode));
    return current() ? { mode, fellBack: false } : null;
  }

  let processor: RnnoiseProcessor | undefined;
  let error: unknown;
  try {
    if (!rnnoiseSupported()) throw new Error("not_supported");
    await setCapture(false);
    if (!current()) return null;
    processor = new RnnoiseProcessor(current);
    processor.onError = (reason) => { if (current()) onLateFailure(reason); };
    await track.setProcessor(processor);
    if (current()) return { mode, fellBack: false };
  } catch (e) {
    error = e;
  }

  if (processor) {
    if (track.getProcessor() === processor && !track.isStopped) await track.stopProcessor();
    else await processor.destroy();
  }
  if (!current()) return null;
  await setCapture(true);
  return current() ? { mode: "standard", fellBack: true, reason: error instanceof Error ? error.message : String(error) } : null;
}
