/* The customer's side for a visitor: one phone, one bill, one next step. */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { CASE_MS, useCase, useDemoStatus, useDemoTools, useDeskFeed, useQueue } from "../api/desk";
import { useEnter, useSession } from "../api/session";
import type { CaseView, Proof, QueueRow } from "../api/types";
import { Bill } from "../shared/bill/Bill";
import { NOTHING } from "../shared/bill/proof";
import { cx, Icon, Masked, Name, toast, useGround, useTitle } from "../shared/ui";
import { clockText, REASONS } from "../shared/words";
import css from "./CustomerSide.module.css";
import { GETTING_READY, guide, KEEP_TRYING, momentOf, withPerson, type Guide, type Moment } from "./guide";
import { Loading, OwnPhone } from "./Phone";
import { langOf } from "./phoneWords";
import { Picker, type NewParcel } from "./Picker";
import { sayings } from "./sayings";
import { aiLine, story } from "./story";
import { useOwnChat } from "./useOwnChat";

export default function CustomerSide({ caseId }: { caseId: string | null }) {
  useGround("play");
  useTitle("Customer’s side");
  const session = useSession();
  const enter = useEnter();
  const [failed, setFailed] = useState(false);
  const running = useRef(false);
  const start = () => {
    if (running.current) return; // never two sets of parcels for one visitor
    running.current = true;
    setFailed(false);
    enter()
      .catch(() => setFailed(true))
      .finally(() => {
        running.current = false;
      });
  };
  const fresh = session.data === null;
  useEffect(() => {
    if (fresh) start();
  }, [fresh]);

  if (session.data?.kind === "demo") return <Visit caseId={caseId} />;
  if (session.data?.kind === "staff") {
    return (
      <Notice title="You are signed in at the desk">
        <p>Here a visitor plays the customer, with parcels of their own. That ends your sign-in.</p>
        <button className="primary" onClick={start}>
          Try it as the customer
        </button>
        <Link href="/desk">Back to the desk</Link>
      </Notice>
    );
  }
  if (failed || session.isError) {
    return (
      <Notice title="Your parcel did not get ready">
        <p>Our server did not answer. Nothing is lost.</p>
        <button onClick={() => (session.isError ? void session.refetch() : start())}>Try again</button>
      </Notice>
    );
  }
  return (
    <Frame picker={null}>
      <Waiting />
    </Frame>
  );
}

const Frame = ({ picker, children }: { picker: ReactNode; children: ReactNode }) => (
  <div className={css.page}>
    <header className={css.top}>
      <Link className={cx("name", css.brand)} href="/">
        <Name />
      </Link>
      {picker}
      <Link className={css.desk} href="/desk">
        Operator desk <Icon name="next" />
      </Link>
    </header>
    <main className={css.stage} data-keep="#now">
      {children}
    </main>
  </div>
);

const Notice = ({ title, children }: { title: string; children: ReactNode }) => (
  <Frame picker={null}>
    <div className={cx("empty", css.notice)}>
      <h1>{title}</h1>
      {children}
    </div>
  </Frame>
);

/* ---------------------------------------------------------------- the visitor's parcels */

const ORDER = Object.keys(REASONS);
/** Always the same order, so that a parcel keeps its place in the list. */
const sorted = (rows: QueueRow[]): QueueRow[] =>
  [...rows].sort(
    (a, b) => ORDER.indexOf(a.reason) - ORDER.indexOf(b.reason) || a.awb.localeCompare(b.awb),
  );

function Visit({ caseId }: { caseId: string | null }) {
  const [, navigate] = useLocation();
  const enter = useEnter();
  const tools = useDemoTools();
  const queue = useQueue("all", { source: "demo" });
  const status = useDemoStatus().data;
  useDeskFeed(CASE_MS, "demo");
  const [before, setBefore] = useState<Set<string> | null>(null); // while one more is being made

  const rows = sorted(queue.data?.cases ?? []);
  // All are made and in the list. The list may be a moment older than the number.
  const idle = status?.pending === 0 && rows.length >= status.prepared;
  const born = before === null ? undefined : rows.find((each) => !before.has(each.case_id));
  const row =
    before !== null
      ? undefined
      : (rows.find((each) => each.case_id === caseId) ??
        rows.find((each) => each.reason === "CUSTOMER_NOT_REACHABLE") ??
        (idle ? rows[0] : undefined));
  const shownId = row?.case_id ?? null;
  const bornId = born?.case_id ?? null;

  useEffect(() => {
    if (shownId !== null && shownId !== caseId) navigate(`/try/${shownId}`, { replace: true });
  }, [shownId, caseId, navigate]);
  useEffect(() => {
    if (bornId === null) return;
    setBefore(null);
    navigate(`/try/${bornId}`);
  }, [bornId, navigate]);

  const add = async ({ reason, language }: NewParcel) => {
    setBefore(new Set(rows.map((each) => each.case_id)));
    const done = await tools.addParcel(reason, language);
    if (done.ok) return;
    setBefore(null);
    toast(
      done.failure.code === "demo_limit"
        ? "That is as many parcels as we can make for you."
        : done.failure.offline
          ? "No answer. Look in your parcels before you make another."
          : "The parcel was not made. Please try again.",
    );
  };
  const other = () => {
    const next = rows[(rows.findIndex((each) => each.case_id === shownId) + 1) % rows.length];
    if (next !== undefined) navigate(`/try/${next.case_id}`);
  };

  const failed = idle && (status?.failed ?? 0) > 0 && row === undefined && born === undefined;
  return (
    <Frame picker={<Picker rows={rows} row={row} add={(parcel) => void add(parcel)} />}>
      {row !== undefined && row.conversation_id !== null ? (
        <Parcel key={row.case_id} row={row} conversationId={row.conversation_id} other={other} />
      ) : failed ? (
        <div className={cx("empty", css.notice)}>
          <h1>Your parcel did not get ready</h1>
          <p>The courier’s test system did not answer.</p>
          <button onClick={() => (before === null ? void enter() : setBefore(null))}>
            {before === null ? "Try again" : "Back to your parcels"}
          </button>
        </div>
      ) : (
        <Waiting brand={row?.brand} guide={(status?.retrying ?? 0) > 0 ? KEEP_TRYING : GETTING_READY} />
      )}
    </Frame>
  );
}

const Waiting = ({ brand = "", guide: now = GETTING_READY }: { brand?: string; guide?: Guide }) => (
  <>
    <div className={css.device}>
      <Loading brand={brand} />
    </div>
    <div className={css.side}>
      <Now guide={now} />
      <Bill proof={NOTHING} you name="bill" />
    </div>
  </>
);

const Now = ({ guide: { title, text } }: { guide: Guide }) => (
  <div className={css.now} id="now" tabIndex={-1} role="status" aria-live="polite">
    <h1 key={title}>{title}</h1>
    <p key={text}>{text}</p>
  </div>
);

/* ---------------------------------------------------------------- one parcel */

type ParcelProps = { row: QueueRow; conversationId: string; other: () => void };
function Parcel({ row, conversationId, other }: ParcelProps) {
  const [, navigate] = useLocation();
  const own = useOwnChat(conversationId);
  const view = useCase(row.case_id).data;
  const { chat } = own.handle;
  const moment = chat === undefined ? null : momentOf(chat, row, view);
  const now = moment === null ? GETTING_READY : guide(moment);
  const { next } = now;
  const ready = own.problem === null && own.handle.state === "open" && !own.handle.waiting;
  const lines = moment === null || !ready ? [] : sayings(moment); // each of them can be sent now
  const booked = chat?.proof.courier.state === "shows" && !chat.opted_out;
  return (
    <>
      <div className={css.device}>
        <OwnPhone own={own} />
      </div>
      <div className={css.side}>
        <Now guide={now} />
        <CaseBill key={chat === undefined ? "empty" : "filled"} proof={chat?.proof ?? NOTHING} awb={row.awb} />
        {next !== undefined && (
          <div className={css.next}>
            <button
              className="primary big"
              onClick={() =>
                next.to === "desk"
                  ? navigate(`/desk/${row.case_id}`, { transition: true })
                  : other()
              }
            >
              {next.text}
            </button>
            {booked && next.to === "desk" && (
              <button className="quiet" onClick={other}>
                Try another parcel
              </button>
            )}
          </div>
        )}
        {lines.length > 0 && (
          <div className={css.sayings}>
            <h2>Or say something harder</h2>
            <div>
              {lines.map(([text, meaning]) => (
                <button key={text} onClick={() => own.handle.say(text)}>
                  <span lang={langOf(text, "hi-Latn")}>{text}</span>
                  <small>{meaning}</small>
                </button>
              ))}
            </div>
          </div>
        )}
        {view !== undefined && moment !== null && <Story view={view} moment={moment} />}
      </div>
    </>
  );
}

/** A bill that was already stamped when the visitor came back does not play its past again. */
function CaseBill({ proof, awb }: { proof: Proof; awb: string }) {
  const [old] = useState(() => (proof.courier.state === "shows" ? JSON.stringify(proof) : null));
  return <Bill proof={proof} you name="bill" awb={awb} live={JSON.stringify(proof) !== old} />;
}

/** Closed until somebody wants to know. */
function Story({ view, moment }: { view: CaseView; moment: Moment }) {
  const { skipWait } = useDemoTools();
  const { chat } = moment;
  const lines = story(view, chat);
  const quiet = chat.status === "open" && !withPerson(chat);
  const skip = async () => {
    if (view.chat === null) return;
    const done = await skipWait(view.chat.conversation_id);
    if (!done.ok) toast("That did not work. Please try again.");
    else if (!done.now.moved) toast("Nothing is waiting in this chat.");
  };
  return (
    <details className={css.log}>
      <summary>
        What happened so far <span className={cx("count", css.count)}>{lines.length}</span>
        <Icon name="down" />
      </summary>
      <ol>
        {lines.map((line, n) => (
          <li key={n} className={cx(css[line.who], line.bad && css.bad)}>
            <time dateTime={line.at}>{clockText(line.at)}</time>
            <span>
              <Masked text={line.text} />
            </span>
          </li>
        ))}
      </ol>
      <p className="dim">
        <Masked text={aiLine(view)} />
      </p>
      {quiet && (
        <button className="quiet" onClick={() => void skip()}>
          Skip an hour of silence
        </button>
      )}
    </details>
  );
}
