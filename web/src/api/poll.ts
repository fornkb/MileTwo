/* One loop for everything that asks again and again. It stops while the page is hidden,
   asks at once when the page comes back, and gets slower after errors. */

export type Loop = { again: () => void; stop: () => void };

const SLOWEST_MS = 30_000;

/**
 * `ask` answers true when more is waiting, so it is asked again at once. It never runs twice
 * at the same time. `every` is read before each pause, so the speed may change.
 */
export function poll(ask: (signal: AbortSignal) => Promise<boolean>, every: () => number): Loop {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running: AbortController | null = null;
  let misses = 0;
  let over = false;

  const later = (ms: number): void => {
    clearTimeout(timer);
    if (!over && !document.hidden) timer = setTimeout(() => void run(), ms);
  };

  async function run(): Promise<void> {
    if (over || running !== null) return;
    const mine = (running = new AbortController());
    let more = false;
    try {
      more = await ask(mine.signal);
      misses = 0;
    } catch {
      if (!mine.signal.aborted) misses += 1;
    }
    if (running === mine) running = null;
    if (mine.signal.aborted) return;
    later(more ? 0 : Math.min(SLOWEST_MS, every() * 2 ** misses));
  }

  /** Whatever is on its way is out of date now. */
  const again = (): void => {
    running?.abort();
    running = null;
    later(0);
  };
  const seen = (): void => {
    if (document.hidden) clearTimeout(timer);
    else again();
  };
  document.addEventListener("visibilitychange", seen);
  window.addEventListener("online", again);
  later(0);
  return {
    again,
    stop() {
      over = true;
      clearTimeout(timer);
      running?.abort();
      document.removeEventListener("visibilitychange", seen);
      window.removeEventListener("online", again);
    },
  };
}
