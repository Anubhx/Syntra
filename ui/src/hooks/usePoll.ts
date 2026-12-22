import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Loads data, then reloads after `delay(data)` ms (null stops). Keeps the last good data on error,
 * skips hidden tabs, never overlaps requests and drops responses for a stale `key`.
 */
export function usePoll<T>(key: string | null, load: () => Promise<T>, delay: (data: T | null) => number | null) {
  const [state, setState] = useState<{ key: string | null; data: T | null; error: Error | null }>({
    key,
    data: null,
    error: null,
  });
  const [tick, setTick] = useState(0);
  const loadRef = useRef(load);
  const delayRef = useRef(delay);
  loadRef.current = load;
  delayRef.current = delay;

  useEffect(() => {
    if (key === null) return;
    let cancelled = false;
    let timer: number | undefined;
    let last: T | null = null;

    const run = async () => {
      if (document.hidden) {
        timer = window.setTimeout(run, 2000);
        return;
      }
      let failed = false;
      let gone = false;
      try {
        last = await loadRef.current();
        if (!cancelled) setState({ key, data: last, error: null });
      } catch (error) {
        failed = true;
        // Missing or forbidden won't fix itself, so stop asking.
        const status = (error as { status?: number }).status;
        gone = status === 404 || status === 403;
        if (!cancelled) setState((s) => ({ key, data: s.key === key ? s.data : null, error: error as Error }));
      }
      const next = gone ? null : failed ? 8000 : delayRef.current(last);
      if (!cancelled && next !== null) timer = window.setTimeout(run, next);
    };
    run();

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [key, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const fresh = state.key === key;
  return {
    data: fresh ? state.data : null,
    error: fresh ? state.error : null,
    loading: key !== null && (!fresh || (!state.data && !state.error)),
    reload,
  };
}
