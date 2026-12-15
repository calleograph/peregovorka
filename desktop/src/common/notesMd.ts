// Заметки к выпуску (раздел desktop/CHANGELOG.md) → блоки для показа в «Обновлениях». Подмножество Markdown, которое пишется в журнале:
// абзацы, заголовки «#», списки «- »/«* »/«1. », **жирный**, `код`, [текст](адрес) — ссылка показывается текстом. HTML не создаётся: оболочка строит узлы сама.
export type Inline = { t: "text" | "b" | "code"; s: string };
export type Block = { t: "p" | "h"; c: Inline[] } | { t: "ul"; items: Inline[][] };

const TOKEN = /\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\([^)\s]+\)/g;

export function inline(s: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of s.matchAll(TOKEN)) {
    if (m.index! > last) out.push({ t: "text", s: s.slice(last, m.index) });
    if (m[1] !== undefined) out.push({ t: "b", s: m[1].replace(/`/g, "") });
    else if (m[2] !== undefined) out.push({ t: "code", s: m[2] });
    else out.push({ t: "text", s: m[3] });
    last = m.index! + m[0].length;
  }
  if (last < s.length) out.push({ t: "text", s: s.slice(last) });
  return out;
}

const ITEM = /^\s*(?:[-*]|\d+\.)\s+/;

export function blocks(md: string): Block[] {
  const out: Block[] = [];
  let para: string[] = [];
  const flush = () => { if (para.length) out.push({ t: "p", c: inline(para.join(" ")) }); para = []; };
  for (const raw of md.replace(/\r/g, "").split("\n")) {
    const line = raw.trim();
    if (!line) { flush(); continue; }
    const head = /^#{1,6}\s+(.*)$/.exec(line);
    if (head) { flush(); out.push({ t: "h", c: inline(head[1]) }); continue; }
    if (ITEM.test(raw)) {
      flush();
      const prev = out[out.length - 1];
      const item = inline(raw.replace(ITEM, ""));
      if (prev?.t === "ul") prev.items.push(item); else out.push({ t: "ul", items: [item] });
      continue;
    }
    const prev = out[out.length - 1];
    if (!para.length && prev?.t === "ul" && /^\s/.test(raw)) { prev.items[prev.items.length - 1].push({ t: "text", s: " " }, ...inline(line)); continue; }   // продолжение пункта списка
    para.push(line);
  }
  flush();
  return out;
}
