import type { Room, UpcomingMeeting } from "./api";

export type RoomFilter = "all" | "upcoming" | "permanent" | "live" | "onair" | "free";
const normalize = (s: string) => s.toLowerCase().replace(/ё/g, "е");

/** Счётчики и выдача берутся из одной области поиска. Сервер уже исключил недоступные комнаты. */
export function roomDirectory(rooms: Room[], upcoming: UpcomingMeeting[], mineOnly: boolean,
                              q: string, filter: RoomFilter, pins: Set<string>) {
  const words = normalize(q).split(/\s+/).filter(Boolean);
  const matches = (s: string) => {
    const text = normalize(s);
    return words.every(w => text.includes(w));
  };
  const catalog = rooms.filter(r => matches(r.name + " " + (r.description ?? "")));
  const agenda = upcoming.filter(m => (!mineOnly || m.mine) && matches(m.name + " " + (m.organizer ?? "")));
  const busy = catalog.filter(r => r.active_meeting).length;
  const counts: Record<RoomFilter, number> = {
    all: catalog.length + agenda.length, upcoming: agenda.length, permanent: catalog.length,
    live: busy + agenda.filter(m => m.live).length, onair: catalog.filter(r => r.live).length, free: catalog.length - busy,
  };
  const withAgenda = filter === "all" || filter === "live" || filter === "upcoming";
  const meetings = !withAgenda ? [] : filter === "live" ? agenda.filter(m => m.live) : agenda;
  const shown = catalog.filter(r => {
    switch (filter) {
      case "upcoming": return false;
      case "live": return !!r.active_meeting;
      case "onair": return !!r.live;
      case "free": return !r.active_meeting;
      default: return true;
    }
  });
  // Сохраняем порядок сервера внутри каждой группы. Не добавляем комнаты из локального хранилища.
  if (pins.size) shown.sort((a, b) => Number(pins.has(b.id)) - Number(pins.has(a.id)));
  return { shown, meetings, counts, withAgenda };
}

export function readPins(key: string): Set<string> {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (Array.isArray(ids)) return new Set(ids.filter(id => typeof id === "string"));
  } catch { /* Хранилище недоступно. Закрепление работает до ухода со страницы. */ }
  return new Set();
}
