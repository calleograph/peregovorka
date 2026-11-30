import { useEffect, useState } from "react";
import { chatApi, type PeopleResult } from "./chatApi";

/** Общий поиск по уже известным сотрудникам и корпоративному каталогу. */
export function usePeopleSearch(query: string, search = chatApi.people) {
  const text = query.trim();
  const [result, setResult] = useState<{ text: string; data: PeopleResult | null; error: string } | null>(null);
  useEffect(() => {
    if (text.length < 2) return;
    let current = true;
    const timer = window.setTimeout(async () => {
      try {
        const data = await search(text);
        if (current) setResult({ text, data, error: "" });
      } catch (error) {
        if (current) setResult({ text, data: null, error: (error as Error).message });
      }
    }, 200);
    return () => { current = false; window.clearTimeout(timer); };
  }, [text, search]);
  const visible = text.length >= 2 && result?.text === text ? result : null;
  return { res: visible?.data ?? null, busy: text.length >= 2 && !visible, error: visible?.error ?? "" };
}
