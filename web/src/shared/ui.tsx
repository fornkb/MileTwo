/* Small parts that every page uses. */

import {
  Fragment,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type FocusEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useDisplayName } from "../api/session";

export const cx = (...names: (string | false | null | undefined)[]): string =>
  names.filter(Boolean).join(" ");

export const calm = (): boolean => matchMedia("(prefers-reduced-motion: reduce)").matches;

/* Our own line icons, drawn on a 20 px grid. */
const ICONS = {
  back: "M12.5 4 6.5 10l6 6",
  next: "M4 10h11.5m-5-5.5L16 10l-5.5 5.5",
  search: "M9 15A6 6 0 1 0 9 3a6 6 0 0 0 0 12Zm4.5-1.5L17 17",
  copy: "M7 7V4h9v9h-3M4 7h9v9H4z",
  close: "m5 5 10 10M15 5 5 15",
  down: "m5 7.5 5 5 5-5",
  again: "M15.5 7A6.5 6.5 0 1 0 16.5 11M16 3v4.2h-4.2",
  filter: "M3 5h14M6 10h8M8.5 15h3",
  tick: "m4.5 10.5 3.5 3.5 7.5-8",
} as const;
export type IconName = keyof typeof ICONS;

export const Icon = ({ name }: { name: IconName }) => (
  <svg viewBox="0 0 20 20" className="icon" aria-hidden="true">
    <path d={ICONS[name]} />
  </svg>
);

/** The mark: three copies of one bill, joined. */
export const Mark = () => (
  <svg viewBox="0 0 42 26" className="markk" aria-hidden="true">
    <path d="M1 3h12.5v20H1z" fill="#fff" stroke="currentColor" />
    <path d="M14.5 3h12.5v20H14.5z" fill="#ffdd5c" />
    <path d="M28 3h12.5v20H28z" fill="#ffaec0" />
    <path d="m30.5 13.5 2.8 3 5-6.5" fill="none" stroke="#4a28a8" strokeWidth="2.4" />
  </svg>
);

/** The product's name is one setting on the server. */
export const Name = () => (
  <>
    <Mark />
    <span>{useDisplayName()}</span>
  </>
);

/** What the browser's tab says: the page first, because a tab shows only the beginning. */
export function useTitle(page?: string): void {
  const name = useDisplayName();
  useEffect(() => {
    document.title = page ? `${page} · ${name}` : name;
  }, [page, name]);
}

/** The part of an AWB that people read to each other is the end. */
export const Awb = ({ awb }: { awb: string }) => (
  <span className="awb">
    {awb.slice(0, -4)}
    <b>{awb.slice(-4)}</b>
  </span>
);

/* Covered words are bars, so nobody takes them for something the customer wrote. */
const COVERED = /(\[(?:hidden|address|pincode)\])/;
export const Masked = ({ text }: { text: string }) => (
  <>
    {text.split(COVERED).map((part, n) =>
      n % 2 === 1 ? (
        <span className="cover" title="Hidden for privacy" key={n}>
          <span className="sr">hidden</span>
        </span>
      ) : (
        <Fragment key={n}>{part}</Fragment>
      ),
    )}
  </>
);

export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => (
  <div className="empty">
    <h2>{title}</h2>
    {children}
  </div>
);

/** A box that opens below its summary. Escape, a press elsewhere or walking out of it closes it. */
export function usePop() {
  const ref = useRef<HTMLDetailsElement>(null);
  const shut = (): void => {
    if (ref.current) ref.current.open = false;
  };
  /** Closed by the keyboard or by a choice in it, so its summary gets the focus back. */
  const back = (): void => {
    shut();
    ref.current?.querySelector("summary")?.focus({ preventScroll: true });
  };
  useEffect(() => {
    const outside = (event: PointerEvent): void => {
      if (!ref.current?.contains(event.target as Node)) shut();
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);
  const box = {
    ref,
    onBlur: ({ relatedTarget }: FocusEvent): void => {
      if (relatedTarget !== null && !ref.current?.contains(relatedTarget)) shut();
    },
    onKeyDown: ({ key }: KeyboardEvent): void => {
      if (key === "Escape" && ref.current?.open) back();
    },
  };
  return { box, back };
}

/* ---------------------------------------------------------------- short notes at the bottom */

type Note = { id: number; text: string } | null;
let note: Note = null;
let count = 0;
const readers = new Set<() => void>();
const tell = (next: Note): void => {
  note = next;
  for (const read of readers) read();
};

/** One short sentence that goes away by itself. Never the only place for something important. */
export function toast(text: string): void {
  const mine = { id: ++count, text };
  tell(mine);
  setTimeout(() => {
    if (note === mine) tell(null);
  }, 4200);
}

export function Toasts() {
  const now = useSyncExternalStore(
    (read) => {
      readers.add(read);
      return () => readers.delete(read);
    },
    () => note,
    () => null,
  );
  return (
    <div role="status" aria-live="polite">
      {now && (
        <p className="toast" key={now.id}>
          {now.text}
        </p>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- time */

/** The current time, read again every so often. For "waits 12 min". */
export function useNow(everyMs = 15_000): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(timer);
  }, [everyMs]);
  return now;
}

/** The page's ground behind everything, also when the page is pulled past its end. */
export function useGround(ground: "poster" | "play" | "work"): void {
  useEffect(() => {
    document.documentElement.dataset.ground = ground;
  }, [ground]);
}
