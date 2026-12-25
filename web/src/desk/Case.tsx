/* One parcel, from the headline to the next step. */

import { useLayoutEffect, useRef, useState, type Ref } from "react";
import { Link } from "wouter";
import type { CaseView, Session } from "../api/types";
import { Bill } from "../shared/bill/Bill";
import { verdict } from "../shared/bill/proof";
import { Awb, cx, Icon, Masked, useNow } from "../shared/ui";
import { reasonName, scriptOf, waited, waitingNow, whyHere } from "../shared/words";
import { Act, type ActHandle } from "./Act";
import css from "./Case.module.css";
import { copy, Explain } from "./Explain";
import { scroller } from "./Queue";
import { Marks } from "./Row";
import { Side, type SideShows } from "./Side";
import { Talk } from "./Talk";
import { otherHolder } from "./words";

const headline = (view: CaseView, me: string): string =>
  view.row === null ? "A newer failed delivery took its place." : whyHere(view.row, me);

function Head({ view, me, readAt, back }: { view: CaseView; me: string; readAt: number; back: string }) {
  const { row, shipment, chat } = view;
  const now = useNow();
  const title = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    // The row that was pressed is gone, so the keyboard goes on here.
    if (document.activeElement === document.body) title.current?.focus({ preventScroll: true });
  }, []);
  const seconds = row === null ? null : waitingNow(row, readAt, now);
  const need = row?.tab === "needs_human";
  const other = otherHolder(view, me);
  const holder = chat?.owner === "human" ? (other === null ? "You answer" : `${other} answers`) : null;
  return (
    <div className={css.head}>
      <Link className={css.back} href={back} aria-label="Back to the queue">
        <Icon name="back" />
      </Link>
      <div>
        <h1 ref={title} tabIndex={-1}>
          {headline(view, me)}
        </h1>
        <div className={css.line2}>
          <button className={css.copyawb} title="Copy the AWB" onClick={() => void copy(shipment.awb, "AWB copied")}>
            <Awb awb={shipment.awb} />
            <Icon name="copy" />
          </button>
          <span>{[shipment.brand, shipment.city].filter(Boolean).join(", ")}</span>
          <span>{reasonName(shipment.reason)}</span>
          <Marks row={{ attempt: shipment.attempt, needs_slot: row?.needs_slot ?? false, attempt_disputed: view.attempt_dispute !== null }} />
        </div>
      </div>
      <div className={css.headside}>
        {holder !== null ? (
          <b className={css.holder}>{holder}</b>
        ) : (
          <span>{need ? "Nobody answers yet" : row?.tab === "active" ? "Automatic replies" : ""}</span>
        )}
        {seconds !== null && seconds > 60 && <span className={cx(need && row?.escalated && css.hot)}>Waiting {waited(seconds)}</span>}
      </div>
    </div>
  );
}

/** Movement is only for what happens while somebody looks. An old case does not play its past. */
function useLive(proof: CaseView["proof"]): boolean {
  const [first] = useState(() => JSON.stringify(proof));
  return JSON.stringify(proof) !== first;
}

/** Read out when the customer writes while the case is open. What was there before stays silent. */
function Heard({ view }: { view: CaseView }) {
  const theirs = view.messages.filter((message) => message.sender === "customer");
  const [before] = useState(theirs.length);
  const last = theirs.at(-1);
  return (
    <p className="sr" role="status">
      {last !== undefined && theirs.length > before && (
        <span key={last.seq}>
          New message from the customer:{" "}
          <span lang={scriptOf(last.text)}>
            <Masked text={last.text} />
          </span>
        </span>
      )}
    </p>
  );
}

export function CasePage(props: {
  view: CaseView;
  session: Session;
  readAt: number;
  back: string;
  english: boolean;
  setEnglish: (on: boolean) => void;
  shows: SideShows;
  show: (what: SideShows) => void;
  act: Ref<ActHandle>;
}) {
  const { view, session, readAt, back, english, setEnglish, shows, show, act } = props;
  const me = session.operator;
  const [checking, setChecking] = useState(false);
  const [explaining, setExplaining] = useState(false);
  const live = useLive(view.proof);
  useLayoutEffect(() => {
    scroller()?.scrollTo(0, 0);
  }, []);
  const { proof } = view;
  const needsPerson = view.row?.tab === "needs_human";
  const proven = proof.courier.state !== "none" || proof.booking.state === "sent";
  const translated = view.messages.some((message) => message.english !== null);
  const own = session.kind === "demo" && view.shipment.source === "demo";
  return (
    <>
      <section className={css.case} aria-label="Case">
        <Head view={view} me={me} readAt={readAt} back={back} />
        <div className={css.proof}>
          <Bill proof={proof} size="s" needsPerson={needsPerson} checking={checking} live={live} name="bill" />
          <p className="sr" role="status">
            {verdict(proof, { needsPerson, checking })}
          </p>
          {(proven || translated) && (
            <div className={css.tools}>
              {proven && (
                <button className="quiet" onClick={() => setExplaining(true)}>
                  How did this happen?
                </button>
              )}
              {translated && (
                <label className={css.check}>
                  <input type="checkbox" checked={english} onChange={(event) => setEnglish(event.target.checked)} />
                  Our messages in English
                </label>
              )}
            </div>
          )}
        </div>
        <Heard view={view} />
        <Talk view={view} me={me} english={english} />
        <Act view={view} me={me} checking={checking} setChecking={setChecking} onSent={() => own && show("phone")} ref={act} />
      </section>
      <Side view={view} own={own} shows={shows} show={show} />
      {explaining && <Explain view={view} close={() => setExplaining(false)} />}
    </>
  );
}
