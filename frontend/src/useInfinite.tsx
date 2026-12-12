import { useCallback, useEffect, useRef, useState, type DependencyList } from "react";

export interface Page<T> { rows: T[]; more: boolean }

/**
 * «Бесконечная лента» вместо постраничных кнопок: первая порция грузится сразу, следующие — когда конец списка приближается к экрану.
 * `load(offset, last)` возвращает очередную порцию и признак «есть ещё»; при смене `deps` (фильтры, поиск) список начинается заново.
 * Устаревшие ответы (пока пользователь менял фильтр) отбрасываются.
 */
export function useInfinite<T>(load: (offset: number, last: T | undefined) => Promise<Page<T>>, deps: DependencyList) {
  const [items, setItems] = useState<T[]>([]);
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");
  const gen = useRef(0);
  const state = useRef({ items: [] as T[], loading: false, done: false, failed: false });
  const loadRef = useRef(load);
  loadRef.current = load;

  const more = useCallback(async () => {
    const s = state.current;
    if (s.loading || s.done || s.failed) return;
    const g = gen.current;
    s.loading = true;
    setError("");
    setLoading(true);
    try {
      const page = await loadRef.current(s.items.length, s.items[s.items.length - 1]);
      if (g !== gen.current) return;
      s.items = [...s.items, ...page.rows];
      s.done = !page.more || page.rows.length === 0;
      setItems(s.items);
      setDone(s.done);
    } catch (e) {
      if (g === gen.current) { setError((e as Error).message || "Не удалось загрузить список"); s.failed = true; }
    } finally {
      if (g === gen.current) { s.loading = false; setLoading(false); }
    }
  }, []);

  const retry = useCallback(() => {
    state.current.failed = false;
    void more();
  }, [more]);

  const reload = useCallback(() => {
    gen.current += 1;
    state.current = { items: [], loading: false, done: false, failed: false };
    setItems([]); setDone(false); setError(""); setLoading(false);
    void more();
  }, [more]);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { reload(); }, [reload, ...deps]);

  const observer = useRef<IntersectionObserver | null>(null);
  // После каждой порции заново проверяем видимость конца списка с учётом прокрутки всех предков.
  const sentinel = useCallback((node: HTMLElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!node || typeof IntersectionObserver === "undefined") return;
    observer.current = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) void more(); }, { rootMargin: "600px 0px" });
    observer.current.observe(node);
  }, [more, items]);

  /** Убрать строки из списка локально (после удаления на сервере), не перезагружая ленту. */
  const remove = useCallback((pred: (t: T) => boolean) => {
    state.current.items = state.current.items.filter((t) => !pred(t));
    setItems(state.current.items);
  }, []);

  /** Добавить новые строки в начало ленты (автообновление), не трогая уже загруженное. */
  const prepend = useCallback((rows: T[]) => {
    if (!rows.length) return;
    state.current.items = [...rows, ...state.current.items];
    setItems(state.current.items);
  }, []);

  return { items, loading, done, error, sentinel, reload, retry, remove, prepend };
}

/** Подпись под списком: идёт загрузка / всё показано / ошибка. Вместе с `sentinel` образует «конец ленты». */
export function ListFooter<T>({ list, empty, count = list.items.length }: {
  list: ReturnType<typeof useInfinite<T>>; empty: string; count?: number;
}) {
  return (
    <div ref={list.sentinel} className="list-footer muted small" aria-live="polite">
      {list.error ? <>
        <span className="field-err">{list.error}</span>{" "}
        <button type="button" className="btn" onClick={list.retry}>Повторить загрузку</button>
      </> : list.loading ? "Загрузка…" : list.done ? (count === 0 ? empty : `Показано всё: ${count}`) : " "}
    </div>
  );
}
