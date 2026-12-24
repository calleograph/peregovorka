import type { StorageMigration } from "./api";

export const STATE_TITLE: Record<StorageMigration["state"], string> = {
  scanning: "Идёт оценка", ready: "Оценка готова", copying: "Копирование", attention: "Нужно решение", verifying: "Сверка", switching: "Переключение",
  switched: "Перенесено, источник сохранён", cleaning: "Очистка лишних копий", cleaned: "Завершено", waiting: "Ждём хранилище", failed: "Ошибка", cancelled: "Отменено",
};
export const LIVE: StorageMigration["state"][] = ["scanning", "copying", "verifying", "switching", "cleaning", "waiting"];
export const isLive = (j: StorageMigration) => LIVE.includes(j.state);
export const isOpen = (j: StorageMigration) => isLive(j) || j.state === "ready" || j.state === "attention";

export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  if (seconds < 60) return "меньше минуты";
  const h = Math.floor(seconds / 3600), m = Math.round((seconds % 3600) / 60);
  return h ? `${h} ч ${m} мин` : `${m} мин`;
}

/** Чем закончится перенос для лишних копий: исходные файлы после переключения или скопированное до отмены. */
export function leftoverNote(j: StorageMigration): string | null {
  const day = j.clean_at && new Date(j.clean_at).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
  if (j.state === "switched") {
    const head = `Система работает на «${j.target}», новые файлы пишутся туда. Проверьте встречи и записи.`;
    return day ? `${head} Перенесённые файлы удалятся с «${j.source}» ${day}.` : `${head} Файлы на «${j.source}» останутся, пока вы их не очистите.`;
  }
  return j.state === "cancelled" && day ? `Скопированное до отмены лежит на «${j.target}»: повторный перенос его использует. ${day} лишние копии удалятся, исходные файлы останутся.` : null;
}

const SETTLED = 64 << 20;

/** Осталось времени. В начале идут мелкие файлы, и скорость по ним ничего не значит: пока скопировано мало, берём замер скорости из оценки. */
export function remaining(j: StorageMigration): number | null {
  const speed = j.bytes_done < SETTLED ? (j.estimate?.speed_bps ?? j.speed_bps) : j.speed_bps;
  return speed ? Math.max(0, (j.bytes_total - j.bytes_done) / speed) : null;
}

export const enoughSpace = (j: StorageMigration): boolean => j.estimate?.target_free == null || j.estimate.target_free >= j.bytes_total;
