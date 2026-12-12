import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { placeMenu } from "../menuPlace";

/** Список остаётся в порядке табуляции у кнопки, но позиционируется по окну, вне прокрутки таблицы или доски. */
export default function Menu({ label, children, className = "btn", title }: { label: ReactNode; children: ReactNode; className?: string; title?: string }) {
  const [open, setOpen] = useState<"first" | "last" | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const choices = () => Array.from(panel.current?.querySelectorAll<HTMLElement>("button:enabled, a[href]") ?? []);
  const close = () => {
    setOpen(null);
    trigger.current?.focus({ preventScroll: true });
  };

  useLayoutEffect(() => {
    const pop = panel.current;
    if (!open || !trigger.current || !pop) return;
    const r = trigger.current.getBoundingClientRect();
    const w = document.documentElement.clientWidth, h = window.innerHeight;
    const above = r.bottom + pop.offsetHeight + 12 > h && r.top > h - r.bottom;
    const x = Math.min(r.left, w - pop.offsetWidth - 8);
    const pos = placeMenu(x, above ? r.top - 4 : r.bottom + 4, pop.offsetWidth, pop.offsetHeight, w, h, 8, above);
    pop.style.left = `${pos.left}px`;
    pop.style.top = `${pos.top}px`;
    const items = choices();
    const item = open === "last" ? items[items.length - 1] : items[0];
    item?.focus({ preventScroll: true });
    if (open === "last") pop.scrollTop = pop.scrollHeight;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const dismiss = () => setOpen(null);
    const outside = (e: Event) => {
      if (!trigger.current?.parentElement?.contains(e.target as Node)) dismiss();
    };
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", outside, true);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", outside, true);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  return (
    <div className="menu" onKeyDown={(e) => {
      if (open && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      e.preventDefault();
      if (!open) { setOpen(e.key === "ArrowDown" ? "first" : "last"); return; }
      const items = choices();
      if (!items.length) return;
      const i = items.indexOf(e.target as HTMLElement);
      items[(i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
    }}>
      <button ref={trigger} type="button" className={className} aria-expanded={!!open} title={title} aria-label={label ? undefined : title}
              onClick={() => setOpen(open ? null : "first")}>{label} <span aria-hidden>▾</span></button>
      {open && <div ref={panel} className="menu-pop" role="group" aria-label={title ?? (typeof label === "string" ? label : undefined)}
        style={{ position: "fixed", zIndex: 2000, width: "max-content", minWidth: "min(220px, 100vw - 16px)",
          maxWidth: "min(320px, 100vw - 16px)", maxHeight: "calc(100dvh - 16px)", overflowY: "auto", whiteSpace: "normal" }}
        onClick={close}>{children}</div>}
    </div>
  );
}
