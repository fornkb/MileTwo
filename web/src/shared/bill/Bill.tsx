/* The signature element: one bill in three copies. White is signed by the customer. Yellow is
   printed by us. Pink is stamped when the courier's own record says the same. No stamp means
   not proven, and the only way to a stamp is the server's state "shows". */

import type { ReactNode } from "react";
import type { Choice, Proof } from "../../api/types";
import { cx, Masked } from "../ui";
import { choiceLines, clockText, scriptOf } from "../words";
import css from "./Bill.module.css";
import { inWords, joins, printed } from "./proof";

type Party = "c" | "u" | "t";
const NAMES = {
  you: { c: "Your choice", u: "Our booking", t: "Courier’s record" },
  desk: { c: "Customer’s choice", u: "Our booking", t: "Courier’s record" },
};

/** What stands on a copy. An opt-out has other words on each of the three. */
function lines(party: Party, value: Choice, tries: number): [string, string] {
  if (value.action !== "opt_out") return choiceLines(value);
  if (party === "c") return ["STOP", "no more messages"];
  if (party === "u") return ["Opt-out", tries > 1 ? `sent ${tries} times` : tries ? "sent once" : "being sent"];
  return ["Opted out", "no more contact"];
}

/** A rubber stamp. The filter roughens the ink, so no two edges are perfectly straight. */
export const Stamp = ({ word, small, bad }: { word: string; small: string; bad?: boolean }) => (
  <svg
    className={cx(css.stamp, bad && css.bad)}
    viewBox="0 0 150 62"
    role="img"
    aria-label={`${word} ${small}`}
  >
    <g filter="url(#ink)">
      <rect x="3" y="3" width="144" height="56" rx="7" />
      <text x="75" y={small ? 32 : 40} className={css.sw}>
        {word}
      </text>
      {small && (
        <text x="75" y="50" className={css.sd}>
          {small}
        </text>
      )}
    </g>
  </svg>
);

/** Once per page, in the app's root. */
export const InkFilter = () => (
  <svg width="0" height="0" className="defs" aria-hidden="true">
    <filter id="ink" x="-5%" y="-10%" width="110%" height="120%">
      <feTurbulence type="fractalNoise" baseFrequency="0.7" numOctaves={2} seed={4} result="grain" />
      <feDisplacementMap in="SourceGraphic" in2="grain" scale={1.6} result="rough" />
      <feColorMatrix
        in="grain"
        type="matrix"
        values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 -5 3.6"
        result="gaps"
      />
      <feComposite in="rough" in2="gaps" operator="in" />
    </filter>
  </svg>
);

function CustomerFoot({ copy, you }: { copy: Proof["customer"]; you: boolean }) {
  const signed = copy.state === "agreed" || copy.state === "stopped";
  const time = clockText(copy.at);
  return (
    <>
      <span className={css.line}>
        {signed && copy.words !== null && (
          <span className={css.signed} lang={scriptOf(copy.words)}>
            <Masked text={copy.words} />
          </span>
        )}
      </span>
      <small>
        {signed
          ? `${you ? "Your" : "Their"} words${time && `, ${time}`}`
          : copy.state === "asked"
            ? you
              ? "Waiting for your yes"
              : "Waiting for a yes"
            : you
              ? "Your yes goes here"
              : "No yes yet"}
      </small>
    </>
  );
}

function CourierFoot({ copy, checking }: { copy: Proof["courier"]; checking: boolean }) {
  if (checking) return <small className={css.busy}>Reading their record</small>;
  if (copy.state === "shows") return <Stamp word="CHECKED" small={clockText(copy.at)} />;
  if (copy.state === "differs") return <Stamp word="DIFFERENT" small={clockText(copy.at)} bad />;
  if (copy.state === "waiting") return <small className={css.busy}>Asking the courier</small>;
  return <small>{copy.state === "unknown" ? "No clear answer" : "Not checked"}</small>;
}

function Copy(props: {
  party: Party;
  title: string;
  state: string;
  no: string | null;
  text: [string, string] | null;
  before?: [string, string] | null;
  why?: string | null;
  children: ReactNode;
}) {
  const { party, title, state, no, text, before, why, children } = props;
  return (
    <section
      className={cx(
        css.copy,
        css[party],
        text === null ? css.blank : css.on,
        state === "none" && css.isNone,
        state === "unknown" && css.isUnknown,
      )}
      data-copy={party}
      data-state={state}
    >
      <header>
        <h3>{title}</h3>
        {no !== null && (
          <span className={css.no} aria-hidden="true">
            {no}
          </span>
        )}
      </header>
      <div className={css.val}>
        {before && (
          <p className={css.was}>
            <span className="sr">Changed from </span>
            <s>{before.filter(Boolean).join(", ")}</s>
          </p>
        )}
        {text !== null ? (
          <p className={css.main} key={text.join()}>
            <b>{text[0]}</b> <span>{text[1]}</span>
          </p>
        ) : why ? (
          <p className={css.why}>{why}</p>
        ) : (
          <p className={css.form}>
            <span className="sr">Still empty</span>
            <i />
            <i />
          </p>
        )}
      </div>
      <footer>{children}</footer>
    </section>
  );
}

export type BillProps = {
  proof: Proof;
  /** The customer's side says "your". The desk says "customer's". */
  you?: boolean;
  /** "l" is the large bill, "s" the strip at the desk. */
  size?: "l" | "s";
  /** Its last four digits are the number of the bill. Leave it out for no number. */
  awb?: string;
  /** The courier's record is being read right now, after somebody pressed "Check". */
  checking?: boolean;
  /** The case waits for a person, so nobody tries again by themselves. */
  needsPerson?: boolean;
  /** Other words for "no clear answer". The start page explains it to somebody new. */
  unclear?: string;
  /** False for something that happened a while ago, so that its past is not played again. */
  live?: boolean;
  /** For the change of page: the bill moves from one page to the next. */
  name?: string;
};

export function Bill(props: BillProps) {
  const { proof, you = false, size = "l", awb, checking = false, needsPerson = false, unclear } = props;
  const { live = true, name } = props;
  const { customer, booking, courier } = proof;
  const [one, two] = joins(proof);
  const names = NAMES[you ? "you" : "desk"];
  const no = awb === undefined ? null : awb.slice(-4);
  const say = (party: Party, value: Choice | null) =>
    value === null ? null : lines(party, value, booking.tries);
  const sent = booking.state === "sending" || booking.state === "sent" ? booking.value : null;
  const seen = !checking && (courier.state === "shows" || courier.state === "differs");
  const record = seen ? courier.value : null;
  const other: [string, string] | null =
    seen && record === null ? ["Something else", "not what was agreed"] : null;
  const why =
    courier.state === "unknown" && !checking
      ? (unclear ??
        (needsPerson
          ? "A person has to look at the courier’s record."
          : "We look at their record before we try again."))
      : null;
  return (
    <div
      className={cx(
        css.bill,
        css[size],
        one && css.j1,
        two && !checking && css.j2,
        courier.state === "differs" && !checking && css.off,
        !live && css.rest,
      )}
      style={name === undefined ? undefined : { viewTransitionName: name }}
      data-testid="bill"
    >
      <div className={cx(css.hold, css.hc, css.up)}>
        <Copy
          party="c"
          title={names.c}
          state={customer.state}
          no={no}
          text={say("c", customer.value)}
          before={say("c", customer.before)}
        >
          <CustomerFoot copy={customer} you={you} />
        </Copy>
      </div>
      <div className={cx(css.hold, css.hu, sent !== null && css.up)}>
        <Copy party="u" title={names.u} state={booking.state} no={no} text={say("u", sent)}>
          <small className={cx(booking.state === "sending" && css.busy)}>{printed(proof)}</small>
        </Copy>
      </div>
      <div className={cx(css.hold, css.ht, seen && css.up)}>
        <Copy
          party="t"
          title={names.t}
          state={checking ? "reading" : courier.state}
          no={no}
          text={say("t", record) ?? other}
          why={why}
        >
          <CourierFoot copy={courier} checking={checking} />
        </Copy>
      </div>
    </div>
  );
}

const MINI = {
  none: css.nil,
  asked: css.open,
  agreed: css.full,
  stopped: css.full,
  ready: css.open,
  sending: css.open,
  sent: css.full,
  waiting: css.open,
  unknown: css.hatch,
  shows: css.full,
  differs: css.miniOff,
};

/** The same bill, small enough for a row in a list. */
export function Mini({ proof }: { proof: Proof }) {
  const [one, two] = joins(proof);
  const words = inWords(proof);
  return (
    <span
      className={cx(css.mini, one && css.m1, two && css.m2)}
      role="img"
      aria-label={words}
      title={words}
    >
      <i className={cx(css.mc, MINI[proof.customer.state])} />
      <i className={cx(css.mu, MINI[proof.booking.state])} />
      <i className={cx(css.mt, MINI[proof.courier.state])} />
    </span>
  );
}
