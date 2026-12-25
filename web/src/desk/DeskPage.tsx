/* The operator desk: /desk is the queue, /desk/<case> one parcel with the list beside it. */

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useSearch } from "wouter";
import { ApiFailure } from "../api/client";
import { CASE_MS, QUEUE_MS, useCase, useFacets } from "../api/desk";
import { useSession } from "../api/session";
import type { Session } from "../api/types";
import { cx, Empty, useTitle } from "../shared/ui";
import type { ActHandle } from "./Act";
import { Failed, Filters, Find, Loading, NoRows, Rows, TabPanel, Tabs } from "./Browse";
import { CasePage } from "./Case";
import css from "./Case.module.css";
import { keepDraftsOf } from "./drafts";
import { readView, toFilters, writeView, type View } from "./filters";
import { QueuePage } from "./Queue";
import { Shell } from "./Shell";
import type { SideShows } from "./Side";
import { useLists } from "./useLists";

const isTyping = (element: Element | null): boolean => element?.matches("input, textarea, select") ?? false;

/** Keys for people who do this all day. They do nothing while somebody types or reads a dialog. */
function useKeys(press: (key: string) => boolean): void {
  const latest = useRef(press);
  latest.current = press;
  useEffect(() => {
    const down = (event: KeyboardEvent): void => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return;
      if (isTyping(document.activeElement) || document.querySelector("dialog[open]")) return;
      if (latest.current(event.key)) event.preventDefault();
    };
    addEventListener("keydown", down);
    return () => removeEventListener("keydown", down);
  }, []);
}

function Desk({ caseId, session }: { caseId: string | null; session: Session }) {
  const visitor = session.kind === "demo";
  const home = visitor ? "all" : "needs_human";
  const view = readView(useSearch(), home);
  const query = writeView(view, home);
  const tail = query && `?${query}`;
  const [, navigate] = useLocation();
  const lists = useLists(view);
  const found = useCase(caseId);
  useTitle(caseId === null ? "Queue" : `Parcel ${found.data?.shipment.awb.slice(-4) ?? ""}`.trim());
  const { data: facets } = useFacets(visitor ? "demo" : toFilters(view).source);
  const [english, setEnglish] = useState(true);
  const [side, setSide] = useState<{ of: string | null; shows: SideShows }>({ of: null, shows: "facts" });
  const act = useRef<ActHandle>(null);
  const last = useRef<string | null>(null); // where the way back leads to
  const rail = useRef<HTMLElement>(null);
  const toFind = useRef(false);
  const change = (next: View): void => {
    const text = writeView(next, home);
    navigate(`/desk${caseId === null ? "" : `/${caseId}`}${text && `?${text}`}`, { replace: true });
  };

  useEffect(() => {
    if (caseId !== null) last.current = caseId;
    else if (toFind.current) document.getElementById("find")?.focus();
    toFind.current = false;
  }, [caseId]);
  const { list, readAt } = lists;
  const ready = list.data !== undefined;
  useEffect(() => {
    if (caseId !== null) rail.current?.querySelector(`[data-row="${caseId}"]`)?.scrollIntoView({ block: "nearest" });
  }, [caseId, ready]);

  useKeys((key) => {
    if (key === "/") {
      const find = document.getElementById("find");
      if (find?.checkVisibility()) find.focus();
      else {
        toFind.current = true; // no room for the list beside a case, so the search is in the queue
        navigate(`/desk${tail}`);
      }
      return true;
    }
    if (key === "t" && caseId !== null) {
      act.current?.takeOver();
      return true;
    }
    if (key !== "j" && key !== "k") return false;
    if (caseId === null) {
      document.querySelector<HTMLElement>("[data-rows] a[data-row]")?.focus();
      return true;
    }
    const rows = list.data?.cases ?? [];
    const next = rows[rows.findIndex((row) => row.case_id === caseId) + (key === "j" ? 1 : -1)];
    if (next !== undefined) navigate(`/desk/${next.case_id}${tail}`);
    return true;
  });

  if (caseId === null) {
    return <QueuePage view={view} change={change} lists={lists} session={session} facets={facets} search={query} from={last.current} />;
  }
  const back = `/desk${tail}`;
  const shows = side.of === caseId ? side.shows : "facts";
  const unknown = found.error instanceof ApiFailure && (found.error.status === 404 || found.error.status === 422);
  const withPhone = shows === "phone" && visitor && found.data?.shipment.source === "demo";
  return (
    <main className={cx(css.work, withPhone && css.withPhone)}>
      <aside className={css.rail} aria-label="Queue" ref={rail} data-keep="summary">
        <Tabs view={view} change={change} counts={list.data?.counts} narrow />
        <div className={css.railbar}>
          <Find view={view} change={change} narrow />
          <Filters view={view} change={change} facets={facets} staff={!visitor} narrow />
        </div>
        <TabPanel id="parcels" label="Parcels">
          {list.data === undefined ? (
            list.isError ? <Failed title="The queue did not load" error={list.error} again={() => void list.refetch()} /> : <Loading what="the queue" />
          ) : list.data.cases.length === 0 ? (
            <NoRows view={view} change={change} counts={list.data.counts} />
          ) : (
            <Rows className={css.railrows} rows={list.data.cases} listKey={query} more={list.data.more} me={session.operator} readAt={readAt} search={query} here={caseId} compact />
          )}
        </TabPanel>
      </aside>
      {found.data !== undefined && !unknown ? (
        <CasePage
          key={caseId}
          view={found.data}
          session={session}
          readAt={found.dataUpdatedAt}
          back={back}
          english={english}
          setEnglish={setEnglish}
          shows={shows}
          show={(what) => setSide({ of: caseId, shows: what })}
          act={act}
        />
      ) : (
        <div className={css.lone}>
          {unknown ? (
            <Empty title="This parcel is not in your list">
              <Link href={back}>Back to the queue</Link>
            </Empty>
          ) : found.isError ? (
            <Failed title="The parcel did not load" error={found.error} again={() => void found.refetch()} />
          ) : (
            <Loading what="the parcel" />
          )}
        </div>
      )}
    </main>
  );
}

function WithSession({ caseId }: { caseId: string | null }) {
  const { data: session } = useSession();
  const mark = session?.csrf_token;
  useLayoutEffect(() => {
    if (mark !== undefined) keepDraftsOf(mark);
  }, [mark]);
  return session ? <Desk caseId={caseId} session={session} /> : null;
}

export default function DeskPage({ caseId }: { caseId: string | null }) {
  return (
    <Shell feedMs={caseId === null ? QUEUE_MS : CASE_MS}>
      <WithSession caseId={caseId} />
    </Shell>
  );
}
