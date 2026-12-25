/* The conversation with everything around it: what was understood, what the AI saw, and each
   answer of the courier. */

import { useLayoutEffect, useRef } from "react";
import type { CaseView, DeskMessage } from "../api/types";
import { cx, Icon, Masked, useNow } from "../shared/ui";
import { scriptOf } from "../shared/words";
import css from "./Case.module.css";
import { stream, type Item } from "./stream";
import { whenText } from "./words";

const Time = ({ at, now }: { at: string; now: number }) => <time dateTime={at}>{whenText(at, now)}</time>;

function Read({ item }: { item: Extract<Item, { kind: "theirs" }> }) {
  const { reading, message } = item;
  const saw = message.ai_saw;
  const by = { ai: "Read by the AI. ", rules: "Read by fixed rules. ", buttons: "Tapped as a button. " }[reading.by];
  return (
    <details className={cx(css.read, saw?.sent && css.byAi)}>
      <summary>{reading.text}</summary>
      <p>
        <b>{by}</b>
        {saw?.sent && saw.text !== null ? (
          <>
            {reading.by !== "ai" && "The AI was asked too, but its answer was not used. "}
            {saw.covered ? "It saw this, and also the words that we cover here: “" : "It saw: “"}
            <Masked text={saw.text} />”
          </>
        ) : (
          "The AI saw nothing."
        )}
      </p>
    </details>
  );
}

function Ours({ item, english, now }: { item: Extract<Item, { kind: "ours" }>; english: boolean; now: number }) {
  const { message, cap, person } = item;
  const text = (english ? message.english : null) ?? message.text; // people's own words have no English version
  const unsent = message.delivery_state === "queued" || message.delivery_state === "cancelled";
  return (
    <div className={cx(css.bubble, css.ours, person && css.person, unsent && css.unsent)}>
      {cap !== null && <p className={css.cap}>{cap}</p>}
      <p lang={scriptOf(text)}>
        <Masked text={text} />
      </p>
      <p className={css.meta}>
        <Time at={message.at} now={now} />
      </p>
    </div>
  );
}

function Courier({ item, now }: { item: Extract<Item, { kind: "courier" }>; now: number }) {
  return (
    <details className={cx(css.event, item.bad && css.bad)}>
      <summary>
        {item.text}
        <Icon name="down" />
      </summary>
      <ol>
        {item.lines.map((line, n) => (
          <li key={n}>
            <Time at={line.at} now={now} />
            <span className={line.bad ? css.badline : undefined}>
              {line.attempt === null ? line.text : `Try ${line.attempt}: ${line.text}`}
            </span>
          </li>
        ))}
      </ol>
      {item.mark !== null && (
        <p className="dim">
          Every try was the same request, ending {item.mark}. So the courier cannot {item.optOut ? "count" : "book"} it twice.
        </p>
      )}
    </details>
  );
}

const Theirs = ({ message, now }: { message: DeskMessage; now: number }) => (
  <div className={cx(css.bubble, css.theirs)}>
    <p lang={scriptOf(message.text)}>
      <Masked text={message.text} />
    </p>
    <p className={css.meta}>
      <Time at={message.at} now={now} />
    </p>
  </div>
);

/** Stays at the newest message, unless somebody scrolled up to read. */
function useStick(size: number) {
  const box = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  useLayoutEffect(() => {
    const talk = box.current;
    if (talk === null) return;
    const follow = (): void => {
      if (atEnd.current) talk.scrollTop = talk.scrollHeight;
    };
    const note = (): void => {
      atEnd.current = talk.scrollHeight - talk.scrollTop - talk.clientHeight < 60;
    };
    const resized = new ResizeObserver(follow); // the form below grows and shrinks
    follow();
    resized.observe(talk);
    talk.addEventListener("scroll", note, { passive: true });
    return () => {
      resized.disconnect();
      talk.removeEventListener("scroll", note);
    };
  }, [size]);
  return box;
}

export function Talk({ view, me, english }: { view: CaseView; me: string; english: boolean }) {
  const items = stream(view, me);
  const box = useStick(items.length);
  const now = useNow(60_000);
  return (
    <div className={css.talk} ref={box} tabIndex={0} role="region" aria-label="Conversation">
      <div className={css.stream}>
        {items.map((item) => {
          if (item.kind === "ours") return <Ours key={item.key} item={item} english={english} now={now} />;
          if (item.kind === "courier") return <Courier key={item.key} item={item} now={now} />;
          if (item.kind === "event") {
            return (
              <p key={item.key} className={css.event}>
                {item.text}
                <Time at={item.at} now={now} />
              </p>
            );
          }
          return [<Theirs key={item.key} message={item.message} now={now} />, <Read key={`${item.key}r`} item={item} />];
        })}
      </div>
    </div>
  );
}
