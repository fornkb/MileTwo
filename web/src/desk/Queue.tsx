/* The queue: who comes first. */

import { useLayoutEffect, useRef } from "react";
import { useLocation } from "wouter";
import { useDemoStatus } from "../api/desk";
import type { DemoStatus, QueueFacets, Session } from "../api/types";
import { Empty, useNow } from "../shared/ui";
import { plural, waited, waitingNow } from "../shared/words";
import { Failed, Filters, Find, Loading, NoRows, Rows, TabPanel, Tabs, type Browsing } from "./Browse";
import css from "./Queue.module.css";
import { Columns } from "./Row";
import { SyncLine } from "./SyncLine";
import type { Lists } from "./useLists";

export const scroller = (): Element | null => document.querySelector("[data-scroll=page]");
/** Where the list stood when a case was opened, for the way back. */
let left = 0;

function usePlace(from: string | null, ready: boolean): void {
  const done = useRef(false);
  useLayoutEffect(() => {
    if (done.current || !ready) return;
    done.current = true;
    if (from === null) return;
    scroller()?.scrollTo(0, left);
    document.querySelector<HTMLElement>(`[data-row="${from}"]`)?.focus({ preventScroll: true });
  }, [from, ready]);
  useLayoutEffect(() => () => void (left = scroller()?.scrollTop ?? 0), []);
}

export function QueuePage(props: Browsing & { lists: Lists; session: Session; facets: QueueFacets | undefined; search: string; from: string | null }) {
  const { view, change, lists, session, facets, search, from } = props;
  const { list, readAt, need, needReadAt } = lists;
  const [, navigate] = useLocation();
  const now = useNow();
  const visitor = session.kind === "demo";
  const { data: made } = useDemoStatus(visitor);
  usePlace(from, list.data !== undefined);

  const waiting = need.data?.counts.needs_human ?? 0;
  const running = need.data?.counts.active ?? 0;
  const urgent = need.data?.cases.find((row) => row.owner !== "human" || row.operator === session.operator);
  const longest = Math.max(0, ...(need.data?.cases ?? []).map((row) => waitingNow(row, needReadAt, now) ?? 0));
  return (
    <main className={css.queue} data-keep="summary">
      <div className={css.head}>
        <div>
          <h1>{need.data === undefined ? "Queue" : waiting > 0 ? `${plural(waiting, "parcel needs", "parcels need")} you` : "Nobody is waiting for you"}</h1>
          {waiting > 0 && longest > 60 && <p>The longest wait is {waited(longest)}.</p>}
          {need.data !== undefined && waiting === 0 && running > 0 && <p>{plural(running, "chat runs", "chats run")} without help.</p>}
        </div>
        {urgent !== undefined ? (
          <button className="primary" onClick={() => navigate(`/desk/${urgent.case_id}${search && `?${search}`}`)}>
            Open the most urgent
          </button>
        ) : (
          visitor && (
            <button className="primary" onClick={() => navigate("/try")}>
              Write as the customer
            </button>
          )
        )}
      </div>
      <SyncLine inPage />
      <div className={css.bar}>
        <Tabs view={view} change={change} counts={list.data?.counts} />
        <Find view={view} change={change} />
        <Filters view={view} change={change} facets={facets} staff={!visitor} />
      </div>
      <TabPanel id="parcels" label="Parcels">
        {list.data === undefined ? (
          list.isError ? <Failed title="The queue did not load" error={list.error} again={() => void list.refetch()} /> : <Loading what="the queue" />
        ) : list.data.cases.length === 0 ? (
          <NoRows view={view} change={change} counts={list.data.counts}>
            {visitor && list.data.counts.all === 0 && made && (made.pending > 0 || made.failed > 0) ? <OnTheirWay made={made} /> : null}
          </NoRows>
        ) : (
          <div className={css.grid}>
            <Columns />
            <Rows rows={list.data.cases} listKey={search} more={list.data.more} me={session.operator} readAt={readAt} search={search} />
          </div>
        )}
      </TabPanel>
    </main>
  );
}

function OnTheirWay({ made: { pending, retrying } }: { made: DemoStatus }) {
  const [, navigate] = useLocation();
  if (pending === 0) {
    return (
      <Empty title="Your parcels did not get ready">
        <p>The courier’s test system did not answer.</p>
        <button onClick={() => navigate("/try")}>Try again</button>
      </Empty>
    );
  }
  return (
    <Empty title="Your parcels are on their way">
      <p>{retrying > 0 ? "The courier’s test system did not answer. We keep trying." : "They appear here in a few seconds."}</p>
    </Empty>
  );
}
