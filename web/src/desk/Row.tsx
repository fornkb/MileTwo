/* One parcel in the queue. INTERFACE: the start page shows a few of them as a picture. */

import { Link } from "wouter";
import type { QueueRow } from "../api/types";
import { Mini } from "../shared/bill/Bill";
import { Awb, cx, useNow } from "../shared/ui";
import { choiceShort, languageName, reasonName, waited, waitingNow, whyHere } from "../shared/words";
import css from "./Row.module.css";

const FIRST_MESSAGE_SECONDS = 30 * 60;

const COLUMNS = ["Waits", "Why it is here", "Parcel", "Failed because", "Language", "Signed, sent, stamped", "Who answers"];
/** The heads above the wide rows. The words in each row say the same for a screen reader. */
export const Columns = () => (
  <div className={css.cols} aria-hidden="true">
    {COLUMNS.map((each) => (
      <span key={each}>{each}</span>
    ))}
  </div>
);

/** What is easy to forget about a parcel. Also in the head of the case. */
export const Marks = ({ row }: { row: Pick<QueueRow, "attempt" | "needs_slot" | "attempt_disputed"> }) => (
  <>
    {row.attempt > 1 && <b className="tag">{row.attempt === 2 ? "2nd" : row.attempt === 3 ? "3rd" : `${row.attempt}th`} attempt</b>}
    {row.needs_slot && <b className="tag open">No delivery booked</b>}
    {row.attempt_disputed && <b className="tag open">Says nobody came</b>}
  </>
);

function whoAnswers(row: QueueRow, me: string): string {
  if (row.owner === "human") return row.operator === me ? "You" : (row.operator ?? "A person");
  if (row.tab === "needs_human") return "Nobody yet";
  return row.tab === "resolved" ? "" : "Automatic";
}

/** `me` is the operator's own name, `readAt` when the row arrived (ms), for the waiting time.
    `search` keeps the filters in the address when the row is opened. */
export function Row(props: {
  row: QueueRow;
  me: string;
  readAt: number;
  compact?: boolean;
  here?: boolean;
  search?: string;
  /** It belongs to another tab now, and only keeps its place while somebody points at the list. */
  left?: boolean;
}) {
  const { row, me, readAt, compact = false, here = false, search = "", left = false } = props;
  const seconds = waitingNow(row, readAt, useNow());
  const late = row.tab === "active" && row.state === null && (seconds ?? 0) > FIRST_MESSAGE_SECONDS;
  const wanted = row.proof.customer.value;
  return (
    <Link
      href={`/desk/${row.case_id}${search && `?${search}`}`}
      className={cx(css.row, compact ? css.compact : css.wide, row.escalated && css.urgent, late && css.late, here && css.here, left && css.left)}
      aria-current={here ? "true" : undefined}
      data-row={row.case_id}
    >
      <span className={css.wait}>
        {seconds === null ? <span className="sr">Nobody is waiting</span> : seconds < 60 ? "Just now" : waited(seconds)}
      </span>
      <span className={css.why}>{left ? "Not in this list any more." : late ? "Not contacted yet. The 30 minutes are over." : whyHere(row, me)}</span>
      <span className={css.parcel}>
        <Awb awb={row.awb} /> <span>{[row.brand, row.city].filter(Boolean).join(", ")}</span>
      </span>
      {compact ? (
        <span className={css.marks}>
          <Marks row={row} />
        </span>
      ) : (
        <span className={css.cause}>
          <span>{reasonName(row.reason)}</span>
          <Marks row={row} />
        </span>
      )}
      {!compact && <span className={css.lang}>{languageName(row.language)}</span>}
      <span className={css.booking}>
        {row.proof.customer.state !== "none" && <Mini proof={row.proof} />}
        {!compact && wanted !== null && <span className={css.what}>{choiceShort(wanted)}</span>}
      </span>
      {!compact && <span className={cx(css.who, row.owner === "human" && css.person)}>{whoAnswers(row, me)}</span>}
    </Link>
  );
}
