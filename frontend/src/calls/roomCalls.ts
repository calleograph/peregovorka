import { http } from "../api";
import type { PeopleResult, Person } from "../chat/chatApi";

export interface RoomCall {
  id: string; meeting_id: string; room_name: string; caller_id: string; caller_name: string; recipient_id: string; recipient_name: string;
  status: "pending" | "accepted" | "declined" | "expired" | "cancelled"; expires_at: string;
}

export const callsApi = {
  people: (meeting: string, q: string) => http.request<PeopleResult>("GET", `/meetings/${meeting}/calls/people?q=${encodeURIComponent(q)}`),
  invite: (meeting: string, person: Person) => http.request<RoomCall>("POST", `/meetings/${meeting}/calls`, { id: person.id, ref: person.ref, login: person.login }),
  pending: () => http.request<{ items: RoomCall[] }>("GET", "/calls"),
  get: (id: string) => http.request<RoomCall>("GET", `/calls/${id}`),
  accept: (id: string) => http.request<RoomCall & { join_url: string }>("POST", `/calls/${id}/accept`),
  decline: (id: string) => http.request<RoomCall>("POST", `/calls/${id}/decline`),
  cancel: (id: string) => http.request<RoomCall>("POST", `/calls/${id}/cancel`),
};

const events = new EventTarget();
export function publishRoomCall(call: RoomCall) { events.dispatchEvent(new CustomEvent("call", { detail: call })); }
export function onRoomCall(fn: (call: RoomCall) => void) {
  const handler = (ev: Event) => fn((ev as CustomEvent<RoomCall>).detail);
  events.addEventListener("call", handler);
  return () => events.removeEventListener("call", handler);
}
export function userChannelReady() { events.dispatchEvent(new Event("ready")); }
export function onUserChannelReady(fn: () => void) {
  events.addEventListener("ready", fn);
  return () => events.removeEventListener("ready", fn);
}
export const isRinging = (c: RoomCall, now = Date.now()) => c.status === "pending" && Date.parse(c.expires_at) > now;
export function callRoomPath(joinUrl: string, meetingId: string, origin: string): string {
  const url = new URL(joinUrl, origin);
  if (url.origin !== origin || !/^\/rooms\/[^/]+$/.test(url.pathname)) throw new Error("Сервер вернул неверный адрес переговорки.");
  const query = new URLSearchParams({ meeting_id: meetingId, as: "speaker" });
  return url.pathname + "?" + query.toString();
}
