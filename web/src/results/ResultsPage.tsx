/* What became of the failed deliveries. The headline is the answer, each parcel is a small bill
   that can be opened, and every number stands in a table with what it counts. */

import { useRef, useState } from "react";
import { Link } from "wouter";
import { ApiFailure } from "../api/client";
import { useDemoStatus, useMetrics } from "../api/desk";
import { useSession } from "../api/session";
import type { MetricsReply, PlaceCount, SmallBill } from "../api/types";
import { Failed, Loading } from "../desk/Browse";
import { Shell } from "../desk/Shell";
import { indiaDay } from "../desk/words";
import { Mini } from "../shared/bill/Bill";
import { inWords } from "../shared/bill/proof";
import { cx, Empty, useNow, useTitle } from "../shared/ui";
import { clockText, reasonName } from "../shared/words";
import {
  daysOf,
  daysText,
  factsOf,
  headline,
  languageLine,
  linesOf,
  PLACES,
  reasonLine,
  sourceText,
  type Fact,
  type Line,
  type Range,
} from "./numbers";
import css from "./Results.module.css";

const RANGES: [Range, string][] = [
  ["7", "Last 7 days"],
  ["1", "Today"],
  ["30", "Last 30 days"],
];

/** The last answer stays on the screen, also when the next question is refused. */
function useLast<T>(now: T | undefined): T | undefined {
  const last = useRef(now);
  if (now !== undefined) last.current = now;
  return last.current;
}

const Unit = ({ row }: { row: SmallBill }) => {
  const reason = reasonName(row.reason);
  return (
    <Link
      href={`/desk/${row.case_id}`}
      aria-label={`${row.awb}, ${reason}. ${inWords(row.proof)}`}
      title={[row.awb, [row.brand, row.city].filter(Boolean).join(", "), reason].join("\n")}
    >
      <Mini proof={row.proof} />
    </Link>
  );
};

/** The roles are written out, because a browser may forget them when a table is laid out as a grid. */
export const Tally = ({ places, all }: { places: PlaceCount[]; all: number }) => (
  <section>
    <div className={css.tally} role="table" aria-label="Where every parcel is">
      <div role="rowgroup" className="sr">
        <div role="row">
          <span role="columnheader">Parcels</span>
          <span role="columnheader">Where they are</span>
          <span role="columnheader">Open one</span>
        </div>
      </div>
      <div role="rowgroup">
        {places.map(({ key, count, parcels }) => (
          <div className={css.trow} role="row" key={key} data-outcome={key}>
            <b role="cell">
              {count}
              <span className="sr"> of {all}</span>
            </b>
            <span role="rowheader">{PLACES[key]}</span>
            <span role="cell" className={css.units}>
              {parcels.map((row) => (
                <Unit key={row.case_id} row={row} />
              ))}
              {count > parcels.length && <span className="dim">and {count - parcels.length} more</span>}
            </span>
          </div>
        ))}
      </div>
    </div>
  </section>
);

export const Measures = ({ facts }: { facts: Fact[] }) => (
  <table className={css.measures}>
    <caption>All measures</caption>
    <thead className="sr">
      <tr>
        <th scope="col">Measure</th>
        <th scope="col">Value</th>
        <th scope="col">How it is counted</th>
      </tr>
    </thead>
    <tbody>
      {facts.map(({ name, value, base, gap }) => (
        <tr key={name} className={cx(gap && css.gap)}>
          <th scope="row">{name}</th>
          <td className={css.v}>
            {value}
            {/* On a phone there is no third column, but the reason has to stay readable. */}
            <small className={css.under}>{base}</small>
          </td>
          <td className={css.base}>{base}</td>
        </tr>
      ))}
    </tbody>
  </table>
);

export const BreakTable = ({ title, first, lines }: { title: string; first: string; lines: Line[] }) => (
  <table>
    <caption>{title}</caption>
    <thead>
      <tr>
        <th scope="col">
          <span className="sr">{first}</span>
        </th>
        <th scope="col">Parcels</th>
        <th scope="col">Replied</th>
        <th scope="col">Rescued</th>
      </tr>
    </thead>
    <tbody>
      {lines.map((line) => (
        <tr key={line.key}>
          <th scope="row">{line.name}</th>
          <td>{line.parcels}</td>
          <td>{line.replied}</td>
          <td>{line.rescued}</td>
        </tr>
      ))}
    </tbody>
  </table>
);

/** What is on the screen while it is not what was asked for. Empty when all is well. */
export function stateText(shown: MetricsReply, asked: [string, string], error: unknown, trying: boolean): string {
  const old = `These are the numbers for ${daysText(shown.from_day, shown.to_day)}, counted at ${clockText(shown.generated_at)}.`;
  if (error instanceof ApiFailure && error.status === 422) return `${error.message} ${old}`;
  if (error || trying) return `The numbers could not be read again. We keep trying. ${old}`;
  if (shown.from_day !== asked[0] || shown.to_day !== asked[1]) return `Counting the other days. ${old}`;
  return "";
}

function Results({ visitor }: { visitor: boolean }) {
  const [range, setRange] = useState<Range>("7");
  const days = daysOf(range, indiaDay(useNow(60_000)));
  const metrics = useMetrics(...days);
  const { data: made } = useDemoStatus(visitor);
  const shown = useLast(metrics.data);
  if (shown === undefined) {
    return metrics.isError ? (
      <Failed title="The results did not load" error={metrics.error} again={() => void metrics.refetch()} />
    ) : (
      <Loading what="the results" />
    );
  }
  const m = shown.metrics;
  const state = stateText(shown, days, metrics.error, metrics.failureCount > 0 || metrics.isPaused);
  const coming = visitor && shown.places.length === 0 && (made?.pending ?? 0) > 0;
  return (
    <>
      <div className={css.head}>
        <div>
          <h1>{headline(m)}</h1>
          <p>{sourceText(shown.sources)}</p>
        </div>
        <label>
          <span className="sr">Days</span>
          <select value={range} onChange={(event) => setRange(event.target.value as Range)}>
            {RANGES.map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p role="status" className={css.state}>
        {state}
      </p>
      {coming ? (
        <Empty title="Your parcels are on their way">
          <p>They appear here in a few seconds.</p>
        </Empty>
      ) : (
        shown.places.length > 0 && <Tally places={shown.places} all={m.shipments.value ?? 0} />
      )}
      <Measures facts={factsOf(m)} />
      {m.by_reason.length > 0 && (
        <div className={css.breaks}>
          <BreakTable title="By reason" first="Reason" lines={linesOf(m.by_reason, reasonLine)} />
          <BreakTable title="By language" first="Language" lines={linesOf(m.by_language, languageLine)} />
        </div>
      )}
    </>
  );
}

function WithSession() {
  const { data: session } = useSession();
  return session ? <Results visitor={session.kind === "demo"} /> : null;
}

export default function ResultsPage() {
  useTitle("Results");
  return (
    <Shell>
      <main className={css.page}>
        <WithSession />
      </main>
    </Shell>
  );
}
