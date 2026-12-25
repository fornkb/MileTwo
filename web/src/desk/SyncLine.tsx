/* When we last read the courier's records, and the button that reads them now. */

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSync, type Done } from "../api/desk";
import type { Sync } from "../api/types";
import { cx, toast, useNow } from "../shared/ui";
import { clockText } from "../shared/words";
import css from "./Shell.module.css";

export function syncWords(sync: Sync): string {
  const { state, done, total, failed } = sync;
  const last = sync.last_success_at;
  if (state === "queued" || state === "running") {
    return total === null ? "Reading the courier’s records" : `Reading the courier’s records, ${done} of ${total}`;
  }
  if (state === "failed") {
    const missed = failed > 0 && total !== null ? `${failed} of ${total} parcels could not be read.` : "The courier could not be read.";
    return last === null ? missed : `${missed} Last full read at ${clockText(last)}`;
  }
  return last === null ? "Courier not read yet" : `Courier read at ${clockText(last)}`;
}

/** Seconds until the button works again. The server names them once, then they run down here. */
export const cooldownLeft = (sync: Sync, readAt: number, now: number): number =>
  Math.max(0, (sync.cooldown_seconds ?? 0) - (now - readAt) / 1000);

export function SyncLine({ inPage = false }: { inPage?: boolean }) {
  const { sync, running, start } = useSync();
  const readAt = useQueryClient().getQueryState(["sync"])?.dataUpdatedAt ?? 0;
  const now = useNow(1_000);
  const [asking, setAsking] = useState(false);
  if (sync === undefined) return null;
  const press = async (): Promise<void> => {
    setAsking(true);
    const done: Done<Sync> = await start();
    setAsking(false);
    if (!done.ok && done.failure.code !== "sync_cooldown") toast("The sync did not start. Please try again.");
  };
  const wait = cooldownLeft(sync, readAt, now) > 0;
  return (
    <div className={cx(css.sync, inPage && css.inpage)} role="status" tabIndex={-1} data-keep="">
      <span>{syncWords(sync)}</span>
      {running ? (
        <progress aria-label="Progress" max={sync.total ?? undefined} value={sync.total === null ? undefined : sync.done} />
      ) : (
        <button className="quiet" onClick={() => void press()} disabled={wait || asking}>
          {wait ? "Just read" : sync.state === "failed" ? "Sync again" : "Sync now"}
        </button>
      )}
    </div>
  );
}
