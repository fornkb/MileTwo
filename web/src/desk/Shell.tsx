/* The frame of every operator page. INTERFACE: results, tests and settings use it too. */

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { ApiFailure } from "../api/client";
import { useConnection } from "../api/connection";
import { QUEUE_MS, useBehind, useDeskFeed } from "../api/desk";
import { useSession } from "../api/session";
import type { Session } from "../api/types";
import { Empty, Mark, toast, useGround } from "../shared/ui";
import { clockText } from "../shared/words";
import css from "./Shell.module.css";
import { SyncLine } from "./SyncLine";

const PAGES = [
  ["/desk", "Queue"],
  ["/results", "Results"],
  ["/tests", "Tests"],
  ["/settings", "Settings"],
] as const;

export const NoConnection = ({ since }: { since: number }) => (
  <p className={css.offline} role="status">
    <b>No connection.</b> This is what we knew at {clockText(since)}. Your draft is safe. We keep
    trying.
  </p>
);

function TopBar({ session }: { session: Session | null }) {
  const [path] = useLocation();
  return (
    <header className={`${css.top} ondark`}>
      <Link className="name" href="/" aria-label="Start page">
        <Mark />
      </Link>
      <nav aria-label="Main">
        {PAGES.map(([to, text]) => (
          <Link key={to} href={to} aria-current={path.startsWith(to) ? "page" : undefined}>
            {text}
          </Link>
        ))}
      </nav>
      {session && <SyncLine />}
      {session?.kind === "demo" && (
        <Link className={css.otherside} href="/try">
          Customer’s side
        </Link>
      )}
      {session?.kind === "staff" && <span className={css.whoami}>{session.operator}</span>}
    </header>
  );
}

/** Only with a session: the feed that keeps every page fresh. */
function Feed({ everyMs, visitor }: { everyMs: number; visitor: boolean }) {
  useDeskFeed(everyMs, visitor ? "demo" : undefined);
  return null;
}

/** A session can end while the page is open. Then the first refused request asks again. */
function useNoticeEnd(): void {
  const client = useQueryClient();
  useEffect(
    () =>
      client.getQueryCache().subscribe((event) => {
        if (event.type !== "updated" || event.action.type !== "error") return;
        const { error } = event.action;
        if (error instanceof ApiFailure && error.status === 401) {
          void client.invalidateQueries({ queryKey: ["session"] });
        }
      }),
    [client],
  );
}

/**
 * Top bar with Queue, Results, Tests, Settings, the sync line and "Customer's side", and the
 * line that says when the connection is gone. Sends somebody without a session to the start.
 * `feedMs` is the pause between two looks at the change feed.
 */
export function Shell({ feedMs = QUEUE_MS, children }: { feedMs?: number; children: ReactNode }) {
  const { data: session, isError, refetch } = useSession();
  const { ok, lastAnswer } = useConnection();
  const behind = useBehind();
  const [, navigate] = useLocation();
  useGround("work");
  useNoticeEnd();
  useEffect(() => {
    if (session !== null) return;
    toast("Your session has ended.");
    navigate("/", { replace: true });
  }, [session, navigate]);
  return (
    <div className={css.app}>
      <TopBar session={session ?? null} />
      {(!ok || behind !== null) && <NoConnection since={behind ?? lastAnswer} />}
      <div className={css.body} data-scroll="page">
        {session ? (
          <>
            <Feed everyMs={feedMs} visitor={session.kind === "demo"} />
            {children}
          </>
        ) : (
          isError && (
            <Empty title="The desk did not load">
              <p>Our server did not answer. Nothing is lost.</p>
              <button onClick={() => void refetch()}>Try again</button>
            </Empty>
          )
        )}
      </div>
    </div>
  );
}
