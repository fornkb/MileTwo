/* The start page: a poster you can play, what happens when the courier fails, and two doors. */

import { useRef, useState } from "react";
import { Phone } from "../chat/Phone";
import { Row } from "../desk/Row";
import { Bill } from "../shared/bill/Bill";
import { cx, Icon, Name, useGround, useTitle } from "../shared/ui";
import { AWB, CHAT, ROWS, WHAT_IF } from "./samples";
import { Scene } from "./Scene";
import css from "./StartPage.module.css";
import { GOING, useWayIn, type Goal, type Spot, type Way } from "./wayIn";

type Go = (goal: Goal, spot: Spot) => void;
const isBusy = (way: Way | null): boolean => way?.state === "going" || way?.state === "slow";

/** A button on the way in. While we wait it says so, and it is never just dead. */
function Enter(props: {
  goal: Goal;
  spot: Spot;
  way: Way | null;
  go: Go;
  className?: string;
  label: string;
  arrow?: boolean;
}) {
  const { goal, spot, way, go, className, label, arrow } = props;
  const going = isBusy(way) && way?.goal === goal && way.spot === spot;
  return (
    <button
      type="button"
      className={cx(className, going && css.going)}
      aria-disabled={isBusy(way)}
      onClick={() => go(goal, spot)}
    >
      {going ? GOING[goal] : label}
      {arrow && !going && <Icon name="next" />}
    </button>
  );
}

/** What happens after a press, beside the button that was pressed. */
export function Note({ way, spot, goal, idle }: { way: Way | null; spot: Spot; goal?: Goal; idle?: string }) {
  const mine = way?.spot === spot && (goal === undefined || way.goal === goal) ? way : null;
  return (
    <p className={cx(css.note, mine && css.said)} role="status">
      {mine?.text ?? idle}
    </p>
  );
}

function Poster({ way, go }: { way: Way | null; go: Go }) {
  const replay = useRef<(() => void) | null>(null);
  return (
    <div className={cx(css.hero, "ondark")}>
      <header>
        <span className="name">
          <Name />
        </span>
        <Enter goal="desk" spot="hero" way={way} go={go} className={css.onblue} label="Operator desk" />
      </header>
      <div className={css.pitch}>
        <h1>
          <span>Missed delivery?</span> <span>Rebook it in one chat.</span>
        </h1>
        <div className={css.why}>
          <p>
            The customer picks a time. We book it with the courier. Then we check the courier’s own
            record.
          </p>
          <Enter
            goal="try"
            spot="hero"
            way={way}
            go={go}
            className={cx("big", css.go)}
            label="Try it as the customer"
            arrow
          />
          <Note way={way} spot="hero" idle="No sign-up needed." />
        </div>
      </div>
      <Scene replay={replay} />
      <div className={css.below}>
        <p>Signed by the customer. Sent by us. Stamped when the courier has it.</p>
        <button type="button" className={cx(css.onblue, css.again)} onClick={() => replay.current?.()}>
          <Icon name="again" />
          Play again
        </button>
      </div>
    </div>
  );
}

export function NoStamp({ first = WHAT_IF[0].key }: { first?: string }) {
  const [key, choose] = useState(first);
  const pick = WHAT_IF.find((each) => each.key === key) ?? WHAT_IF[0];
  return (
    <section className={css.honest}>
      <div className={css.text}>
        <h2>No stamp, no promise.</h2>
        <p>
          Courier systems fail. We say “booked” only after we have read the courier’s own record. See
          what happens when their system…
        </p>
        <div className={css.choices} role="group" aria-label="What the courier’s system does">
          {WHAT_IF.map((each) => (
            <button
              type="button"
              key={each.key}
              aria-pressed={each.key === pick.key}
              onClick={() => choose(each.key)}
            >
              {each.tab}
            </button>
          ))}
        </div>
      </div>
      <div className={css.result}>
        <Bill
          proof={pick.proof}
          awb={AWB}
          unclear="Maybe booked, maybe not. A person looks at the record."
        />
        <dl className={css.sides} aria-live="polite">
          <div>
            <dt>The customer reads</dt>
            <dd key={pick.key}>“{pick.reads}”</dd>
          </div>
          <div>
            <dt>The operator sees</dt>
            <dd key={pick.key}>{pick.desk}</dd>
          </div>
        </dl>
      </div>
    </section>
  );
}

function Doors({ way, go }: { way: Way | null; go: Go }) {
  const [readAt] = useState(Date.now);
  return (
    <section className={css.doors} aria-label="Two ways to try it">
      <article className={cx(css.door, css.you)}>
        <div className={css.sign}>
          <h2>Be the customer</h2>
          <p>Answer in English, Hinglish, Hindi or Tamil. Change your mind. Say STOP.</p>
          <Enter goal="try" spot="door" way={way} go={go} className="primary big" label="Start the chat" />
          <Note way={way} spot="door" goal="try" />
        </div>
        <div className={css.peek} inert aria-hidden="true">
          <div className={css.phone}>
            <Phone handle={CHAT} still />
          </div>
        </div>
      </article>
      <article className={cx(css.door, css.op, "ondark")}>
        <div className={css.sign}>
          <h2>Run the desk</h2>
          <p>See who needs a person and why. Take over, make an exact offer, give it back.</p>
          <Enter goal="desk" spot="door" way={way} go={go} className="primary big" label="Open the desk" />
          <Note way={way} spot="door" goal="desk" />
        </div>
        <div className={css.peek} inert aria-hidden="true">
          <div className={css.rows}>
            {ROWS.map((row) => (
              <Row key={row.case_id} row={row} me="" readAt={readAt} compact />
            ))}
          </div>
        </div>
      </article>
    </section>
  );
}

export function StartPage() {
  useTitle();
  useGround("poster");
  const { way, go } = useWayIn();
  return (
    <div className={css.page}>
      <main>
        <Poster way={way} go={go} />
        <NoStamp />
        <Doors way={way} go={go} />
      </main>
      <footer className={css.foot}>
        <span className="name">
          <Name />
        </span>
        <p>All parcels here are samples. Please don’t type real phone numbers or addresses.</p>
      </footer>
    </div>
  );
}
