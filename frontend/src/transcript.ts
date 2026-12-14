import type { Segment } from "./api";

/** Добавляет сегмент без дублей (по uid) и держит список упорядоченным по времени начала. */
export function mergeSegment(list: Segment[], seg: Segment): Segment[] {
  if (list.some((s) => s.uid === seg.uid)) return list;
  const next = [...list, seg];
  next.sort((a, b) => a.started_at.localeCompare(b.started_at) || a.id - b.id);
  return next;
}

const byTime = (a: Segment, b: Segment) => a.started_at.localeCompare(b.started_at) || a.id - b.id;

/** Пакетное слияние: одна сортировка на пакет (раньше — сортировка на каждую реплику, O(n²·log n) на 2000+ реплик). */
export function mergeSegments(list: Segment[], incoming: Segment[]): Segment[] {
  const seen = new Set(list.map((s) => s.uid));
  const fresh = incoming.filter((s) => !seen.has(s.uid) && seen.add(s.uid));
  return fresh.length ? [...list, ...fresh].sort(byTime) : list;
}

type TranscriptPage = { segments: Segment[]; has_more: boolean };

/** Вся стенограмма после `afterId` постранично (сервер отдаёт до 2000 реплик за раз, по возрастанию id). Возвращает реплики и последний id. */
export async function fetchTranscript(page: (afterId: number) => Promise<TranscriptPage>, afterId = 0): Promise<{ segments: Segment[]; lastId: number }> {
  const all: Segment[] = [];
  let after = afterId;
  for (;;) {
    const p = await page(after);
    all.push(...p.segments);
    if (p.segments.length) after = Math.max(after, ...p.segments.map((s) => s.id));
    if (!p.has_more || p.segments.length === 0) return { segments: all, lastId: after };
  }
}

export function formatTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** Простой текстовый протокол: шапка со списком участников и реплики «[время] Имя: текст». */
/** Стенограмма обычным текстом, как на экране: «[время] Имя: реплика» по строке на реплику (без служебной разметки). */
export function transcriptText(segments: Segment[]): string {
  return segments.map((s) => `[${formatTime(s.started_at)}] ${s.display_name}: ${s.text}`).join("\n");
}

export function renderProtocol(roomName: string, startedAt: string, participants: string[], segments: Segment[]): string {
  const head = [
    `Переговорка: ${roomName}`,
    `Начало: ${new Date(startedAt).toLocaleString("ru-RU")}`,
    `Участвовали: ${participants.join(", ") || "—"}`,
    "",
  ];
  return head.concat(segments.map((s) => `[${formatTime(s.started_at)}] ${s.display_name}: ${s.text}`)).join("\n");
}

/** Вся накопленная транскрипция для буфера обмена: «ЧЧ:ММ:СС Имя» и на следующей строке реплика; без разметки и служебных идентификаторов. */
export function transcriptCopyText(segments: { started_at: string; display_name: string; text: string }[]): string {
  return segments.map((s) => `${formatTime(s.started_at)} ${s.display_name}\n${s.text}`).join("\n\n") + (segments.length ? "\n" : "");
}
