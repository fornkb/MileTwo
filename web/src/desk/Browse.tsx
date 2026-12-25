/* Finding a parcel: tabs, search, filters and the list. The queue and the list beside a case
   use the same parts, and the address holds what was chosen. */

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiFailure } from "../api/client";
import type { Queue, QueueFacets, QueueRow, Tab } from "../api/types";
import { cx, Empty, Icon, usePop } from "../shared/ui";
import css from "./Browse.module.css";
import { clearView, filterList, usedFilters, type View } from "./filters";
import { Row } from "./Row";

export type Browsing = { view: View; change: (view: View) => void; narrow?: boolean };

/** Tab goes past the tabs, the arrows move between them, as people with a screen reader expect. */
export function tabKeys(event: KeyboardEvent<HTMLElement>): void {
  const tabs = [...event.currentTarget.querySelectorAll<HTMLElement>("[role=tab]")];
  const at = tabs.indexOf(document.activeElement as HTMLElement);
  const next = { ArrowRight: tabs[at + 1], ArrowLeft: tabs[at - 1], Home: tabs[0], End: tabs.at(-1) }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  next.focus();
  next.scrollIntoView({ block: "nearest", inline: "nearest" });
  next.click();
}
/** What the chosen tab shows, for its `aria-controls`. */
export const TabPanel = ({ id, label, children }: { id: string; label: string; children: ReactNode }) => (
  <div className="through" role="tabpanel" id={id} aria-label={label}>
    {children}
  </div>
);

const TABS: [Tab, string][] = [
  ["needs_human", "Needs you"],
  ["active", "Running"],
  ["resolved", "Resolved"],
  ["all", "All"],
];
export const Tabs = ({ view, change, narrow, counts }: Browsing & { counts: Queue["counts"] | undefined }) => (
  <div className={cx(css.tabs, narrow && css.narrow)} role="tablist" aria-label="Which parcels" onKeyDown={tabKeys}>
    {TABS.map(([tab, text]) => (
      <button key={tab} role="tab" aria-selected={view.tab === tab} aria-controls="parcels" tabIndex={view.tab === tab ? 0 : -1} onClick={() => change({ ...view, tab })}>
        {text}
        <span className="count">{counts?.[tab] ?? ""}</span>
      </button>
    ))}
  </div>
);

const TYPING_MS = 250;
/** The box shows every letter at once. The list and the address follow a moment later. */
export function Find({ view, change, narrow }: Browsing) {
  const [text, setText] = useState(view.q);
  const told = useRef(view.q);
  const latest = useRef({ view, change });
  latest.current = { view, change };
  useEffect(() => {
    if (view.q === told.current) return;
    told.current = view.q; // cleared or changed somewhere else
    setText(view.q);
  }, [view.q]);
  useEffect(() => {
    if (text === told.current) return;
    const timer = setTimeout(() => {
      const now = latest.current;
      told.current = text;
      now.change({ ...now.view, q: text, tab: text ? "all" : now.view.tab });
    }, TYPING_MS);
    return () => clearTimeout(timer);
  }, [text]);
  return (
    <label className={cx(css.find, narrow && css.narrow)}>
      <Icon name="search" />
      <span className="sr">Search an AWB</span>
      <input type="search" id="find" placeholder="AWB or last digits" autoComplete="off" value={text} onChange={(event) => setText(event.target.value)} />
    </label>
  );
}

export function Filters({ view, change, narrow, facets, staff }: Browsing & { facets: QueueFacets | undefined; staff: boolean }) {
  const list = filterList(facets, staff);
  const used = usedFilters(view);
  const { box } = usePop();
  return (
    <>
      <details className={cx(css.filterbox, narrow && css.narrow)} {...box}>
        <summary>
          <Icon name="filter" />
          Filter
          {used.length > 0 && <span className="count">{used.length}</span>}
        </summary>
        <div className="pop">
          {list.map(([name, title, options]) => (
            <label key={name}>
              {title}
              <select value={view[name]} onChange={(event) => change({ ...view, [name]: event.target.value })}>
                <option value="">Any</option>
                {options.map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
                {view[name] !== "" && !options.some(([value]) => value === view[name]) && <option value={view[name]}>{view[name]}</option>}
              </select>
            </label>
          ))}
        </div>
      </details>
      {used.length > 0 && (
        <div className={css.used}>
          {list
            .filter(([name]) => view[name] !== "")
            .map(([name, title, options]) => (
              <button key={name} title={`Remove: ${title}`} onClick={() => change({ ...view, [name]: "" })}>
                {options.find(([value]) => value === view[name])?.[1] ?? view[name]}
                <Icon name="close" />
              </button>
            ))}
        </div>
      )}
    </>
  );
}

/* ---------------------------------------------------------------- the list */

/** While somebody points at the list or walks through it with keys, no row changes its place:
    new ones wait at the end. A moment later the server's order counts again. */
export function steady(before: QueueRow[], now: QueueRow[]): QueueRow[] {
  const fresh = new Map(now.map((row) => [row.case_id, row]));
  const kept = before.map((row) => fresh.get(row.case_id) ?? row);
  const known = new Set(before.map((row) => row.case_id));
  return [...kept, ...now.filter((row) => !known.has(row.case_id))];
}

function moveFocus(event: KeyboardEvent<HTMLElement>): void {
  const step = { ArrowDown: 1, ArrowUp: -1, j: 1, k: -1 }[event.key];
  if (step === undefined || event.ctrlKey || event.metaKey || event.altKey) return;
  const rows = [...event.currentTarget.querySelectorAll<HTMLElement>("a[data-row]")];
  const next = rows[rows.indexOf(document.activeElement as HTMLElement) + step];
  event.preventDefault();
  next?.focus();
}

export function Rows(props: {
  rows: QueueRow[];
  listKey: string; // another tab or filter is another list, with its own order
  more: boolean;
  me: string;
  readAt: number;
  search: string;
  here?: string;
  compact?: boolean;
  className?: string;
}) {
  const { rows, listKey, more, me, readAt, search, here, compact, className } = props;
  const [pointed, setPointed] = useState(false);
  const [walking, setWalking] = useState(false);
  const shown = useRef({ listKey, rows });
  const hold = (pointed || walking) && shown.current.listKey === listKey;
  shown.current = { listKey, rows: hold ? steady(shown.current.rows, rows) : rows };
  const listed = new Set(rows.map((row) => row.case_id));
  return (
    <div
      className={className}
      data-rows
      onKeyDown={moveFocus}
      onPointerEnter={(event) => setPointed(event.pointerType === "mouse")}
      onPointerLeave={() => setPointed(false)}
      onFocus={(event) => setWalking(event.target.matches(":focus-visible"))}
      onBlur={() => setWalking(false)}
    >
      {shown.current.rows.map((row) => (
        <Row key={row.case_id} row={row} me={me} readAt={readAt} search={search} compact={compact} here={row.case_id === here} left={!listed.has(row.case_id)} />
      ))}
      {more && <p className={css.more}>These are the first {rows.length}. Search or filter to see others.</p>}
    </div>
  );
}

export const Loading = ({ what }: { what: string }) => (
  <div className={css.ghost} role="status" aria-label={`Loading ${what}`}>
    {[1, 2, 3].map((n) => (
      <div key={n}>
        <span />
        <span />
        <span />
      </div>
    ))}
  </div>
);

export const Failed = ({ title, error, again }: { title: string; error: unknown; again: () => void }) => (
  <Empty title={title}>
    <p>
      {error instanceof ApiFailure && error.offline ? "Our server did not answer." : "Our database did not answer."} Nothing is lost.
    </p>
    <button onClick={again}>Try again</button>
  </Empty>
);

export function NoRows({ view, change, counts, children }: Browsing & { counts: Queue["counts"]; children?: ReactNode }) {
  if (view.q || usedFilters(view).length > 0) {
    return (
      <Empty title="No parcel fits">
        <p>Check the last digits, or remove a filter.</p>
        <button onClick={() => change(clearView(view))}>Clear search and filters</button>
      </Empty>
    );
  }
  if (children) return children;
  if (view.tab !== "needs_human") {
    return (
      <Empty title="Nothing here yet">
        <p>Parcels move here as their chats go on.</p>
      </Empty>
    );
  }
  const running = counts.active;
  return (
    <Empty title="Nobody is waiting for you">
      <p>
        {running > 0 && `${running} ${running === 1 ? "chat runs" : "chats run"} without help. `}A parcel comes here when a person has to decide.
      </p>
      {running > 0 && <button onClick={() => change({ ...view, tab: "active" })}>Show the running chats</button>}
    </Empty>
  );
}
