/* The bottom of a case. It shows the one next step that the server allows, and sends it with the
   version of the case on the screen. Whatever happens, a draft is never lost. */

import { useImperativeHandle, useRef, useState, type ReactNode, type Ref } from "react";
import { newId } from "../api/client";
import { useChatActions, type Done } from "../api/desk";
import type { CaseView, ChatNow, NewOffer, SuggestedReply } from "../api/types";
import { cx, toast } from "../shared/ui";
import { dayText } from "../shared/words";
import css from "./Act.module.css";
import { tabKeys, TabPanel } from "./Browse";
import { changeDraft, draftOf, sent, useDraft, type Draft, type Mode } from "./drafts";
import { AddressForm, MessageForm, OneOffer, TimeForm } from "./Forms";
import { checkable, nextStep, type Step } from "./step";
import { changeWords, findingWords, otherHolder, refusal, type Doing } from "./words";

const MODES: [Mode, string][] = [
  ["write", "Message"],
  ["time", "New time"],
  ["address", "Address"],
  ["pay", "Online payment"],
  ["back", "Return"],
];
const NOTES: Partial<Record<Mode, string>> = {
  write: "A message books nothing. To book, make an offer.",
  time: "The customer has to say yes to exactly this.",
  address: "We check first that the courier delivers there.",
};
const TAKE: Record<Extract<Step, { kind: "take" }>["why"], string> = {
  recipient: "Check who gets this parcel. Until then, nothing is sent.",
  booking: "Being booked. It finishes even if you take over.",
  automatic: "Automatic replies are on. You can step in at any time.",
  doubt: "Check first. A second booking could send two couriers.",
  settled: "Take over to write to the customer.",
  suggested: "Take over to write to the customer.",
  none: "Take over to write to the customer.",
};

/** One action at a time. After it, nothing more is sent before the case on the screen is as new
    as the server's answer. Otherwise the next click would name an old version. */
function useRun(view: CaseView) {
  const id = view.case_id;
  const [doing, setDoing] = useState<Doing | null>(null);
  const [reached, setReached] = useState(0);
  const running = useRef(false);
  const busy = doing !== null || (view.version ?? 0) < reached;
  async function run<T>(what: Doing, where: Mode | "bar", send: () => Promise<Done<T>>, then?: (now: T) => void): Promise<void> {
    if (running.current || busy) return;
    running.current = true;
    setDoing(what);
    changeDraft(id, { refused: null });
    try {
      const done = await send();
      if (done.ok) {
        const { version } = done.now as Partial<ChatNow>;
        if (version !== undefined) setReached(version);
        then?.(done.now);
        return;
      }
      const { code, status, message } = done.failure;
      // The mark belongs to a text that did arrive, so this one needs its own.
      if (code === "message_id_reused" && where !== "bar") {
        changeDraft(id, { ids: { ...draftOf(id).ids, [where]: newId() } });
      }
      changeDraft(id, { refused: { where, doing: what, failure: { code, status, message } } });
    } finally {
      running.current = false;
      setDoing(null);
    }
  }
  return { run, doing, busy };
}

export function Refused({ draft, view, me }: { draft: Draft; view: CaseView; me: string }) {
  if (draft.refused === null) return null;
  const { lead, text } = refusal(draft.refused.failure, draft.refused.doing, otherHolder(view, me));
  return (
    <p className="alert" role="alert">
      <b>{lead}</b> {text}
    </p>
  );
}

const BOOKING = "Being booked. Wait for the result before you offer something else.";

export type ActHandle = { takeOver: () => void };
export function Act(props: {
  view: CaseView;
  me: string;
  checking: boolean;
  setChecking: (on: boolean) => void;
  /** Something went to the customer, so a visitor wants to see their phone. */
  onSent: () => void;
  ref?: Ref<ActHandle>;
}) {
  const { view, me, checking, setChecking, onSent, ref } = props;
  const id = view.case_id;
  const draft = useDraft(id);
  const actions = useChatActions(view);
  const { run, doing, busy } = useRun(view);
  const bar = useRef<HTMLElement>(null);
  const [typing, setTyping] = useState(false);
  const step = nextStep(view, me);
  const write = checkable(view);
  const card = view.handover;

  const takeOver = (): void =>
    void run("take", "bar", actions.takeOver, () => {
      // The likely next step is filled in, never sent.
      if (card.suggested_reply?.as_offer) changeDraft(id, { mode: "time", date: card.day, slot: card.slot });
      bar.current?.focus({ preventScroll: true }); // the pressed button goes away
    });
  useImperativeHandle(ref, () => ({ takeOver: () => step.kind === "take" && takeOver() }));

  const say = (): void => {
    const text = draft.message;
    if (!text.trim()) return;
    void run("say", "write", () => actions.say(text, draft.ids.write), () => {
      sent(id, "write", text);
      onSent();
    });
  };
  const offer = (mode: Mode) => (change: NewOffer): void =>
    void run("offer", mode, () => actions.offer(change, draft.ids[mode]), () => {
      sent(id, mode);
      onSent();
      bar.current?.focus({ preventScroll: true });
    });
  const check = async (): Promise<void> => {
    if (write === null) return;
    setChecking(true);
    await run("check", "bar", () => actions.verify(write.id), (seen) => toast(findingWords(seen.finding, write.action)));
    setChecking(false);
  };
  const book = (offerId: string): void =>
    void run("book", "bar", () => actions.confirm(offerId), ({ result }) => {
      // Only the case says that it is booked. "running" and "needs_review" show there too.
      if (result !== "not_done") return;
      changeDraft(id, { refused: { where: "bar", doing: "book", failure: { code: "not_done", status: 200, message: "" } } });
    });
  const giveBack = (): void =>
    void run("give", "bar", actions.giveBack, () => {
      changeDraft(id, { mode: "write" });
      toast("Given back. The next message gets an automatic reply.");
    });

  const refused = draft.refused !== null && <Refused draft={draft} view={view} me={me} />;
  const unsent = draft.message.trim() !== "";
  const box = (reply: SuggestedReply | null, locked: boolean) => (
    <MessageForm key="box" view={view} draft={draft} busy={busy || locked} reply={reply} say={say} />
  );
  /** One line and its buttons. A text that somebody still had in the box stays there, unsent. */
  const plain = (text: ReactNode, ...buttons: ReactNode[]) => {
    const keep = unsent && (step.kind === "other" || step.kind === "take" || step.kind === "recipient");
    const line = (
      <>
        {(draft.refused !== null && (keep || draft.refused.where === "bar") && refused) || <p>{text}</p>}
        {buttons.some(Boolean) && <div className={css.btns}>{buttons}</div>}
      </>
    );
    return (
      <footer className={cx(css.act, keep && css.open)} ref={bar} tabIndex={-1} data-keep="" data-act={keep ? "open" : ""}>
        <div key="line" className={keep ? css.line : css.bare}>
          {line}
        </div>
        {keep && (
          <div key="form" className={css.pane}>
            {box(null, true)}
            <p className="dim">Your text is not sent. It stays here until you answer this chat.</p>
          </div>
        )}
      </footer>
    );
  };
  const checkButton = write !== null && (
    <button key="check" className={step.kind === "take" ? "primary" : undefined} disabled={busy} onClick={() => void check()}>
      Check the courier again
    </button>
  );

  if (checking) return plain("Reading the courier’s record. Nothing is sent again.");
  switch (step.kind) {
    case "stopped":
      return plain(
        <>
          <b>The customer said STOP{view.opt_out?.another_parcel && " about another parcel"}. </b>
          Nobody can write to them any more.
        </>,
      );
    case "not_started":
      return plain("The first message has not gone out yet.");
    case "read_only":
      return plain("You can read this chat, but not change it.");
    case "replaced":
      return plain("This chat has ended. A newer failed delivery took its place.");
    case "other":
      return plain(`${step.name} answers this chat. You can read along.`);
    case "recipient":
      return plain(
        <>
          <b>Is this the right person? </b>
          Until you confirm, nothing is sent or booked.
        </>,
        <button key="who" className="primary" disabled={busy} onClick={() => void run("recipient", "bar", actions.confirmRecipient)}>
          Confirm the recipient
        </button>,
      );
    case "take": {
      const reply = card.suggested_reply;
      const suggested = step.why === "suggested" && reply !== null && (
        <>
          <b>Suggested: </b>
          {reply.as_offer && card.day !== null ? `offer ${dayText(card.day)}, ${card.slot}.` : `“${reply.english}”`}
        </>
      );
      const second = step.why === "automatic" || step.why === "doubt" || step.why === "booking";
      return plain(
        suggested || TAKE[step.why],
        checkButton,
        <button key="take" className={second ? undefined : "primary"} disabled={busy} onClick={takeOver}>
          Take over
        </button>,
      );
    }
  }

  // This person answers. A yes or a booking can come while they type. Then the form stays.
  const booking = step.kind === "booking" || doing === "book";
  const alone = step.kind === "write" && !booking;
  const settled = step.kind === "write" && step.settled;
  const form = alone || typing || unsent;
  const mode: Mode = settled || !alone ? "write" : draft.mode;
  const note = settled ? "This delivery is already settled. You can write, but not make a new offer." : NOTES[mode];
  const mine = draft.refused !== null && (draft.refused.where === "bar" || draft.refused.where === mode);
  return (
    <footer
      className={cx(css.act, form && css.open)}
      ref={bar}
      tabIndex={-1}
      data-keep=""
      data-act={form ? "open" : ""}
      onFocus={(event) => event.target.tagName === "TEXTAREA" && setTyping(true)}
      onBlur={(event) => {
        const to = event.relatedTarget;
        if (to !== null && !event.currentTarget.contains(to)) setTyping(false);
      }}
    >
      {!alone && (
        <div className={form ? css.line : css.bare} key="line">
          {booking || step.kind !== "book" ? (
            <p>{BOOKING}</p>
          ) : (
            <>
              {mine && !form ? (
                refused
              ) : (
                <p>
                  <b>They said yes. </b>Nothing is booked until you do it.
                </p>
              )}
              <button className="primary" disabled={busy} onClick={() => book(step.offer.id)}>
                Book {step.offer.action === "payment_mode" ? "online payment" : changeWords(step.offer.action, step.offer.change)}
              </button>
            </>
          )}
        </div>
      )}
      {form && (
        <div className={css.pane} key="form">
          <div className={css.modes}>
            <div role="tablist" aria-label="What to send" onKeyDown={tabKeys}>
              {MODES.filter(([each]) => each === "write" || (alone && !settled)).map(([each, text]) => (
                <button
                  key={each}
                  role="tab"
                  aria-selected={mode === each}
                  aria-controls="answer"
                  tabIndex={mode === each ? 0 : -1}
                  onClick={() => changeDraft(id, { mode: each })}
                >
                  {text}
                </button>
              ))}
            </div>
            {alone && checkButton}
            {alone && (
              <button className="quiet" disabled={busy} onClick={giveBack}>
                Give back
              </button>
            )}
          </div>
          <TabPanel id="answer" label={MODES.find(([each]) => each === mode)?.[1] ?? ""}>
            {mode === "write" && box(alone ? card.suggested_reply : null, false)}
            {mode === "time" && <TimeForm view={view} draft={draft} busy={busy} offer={offer("time")} />}
            {mode === "address" && <AddressForm view={view} draft={draft} busy={busy} offer={offer("address")} />}
            {mode === "pay" && (
              <OneOffer busy={busy} text="Offer online payment" send={() => offer("pay")({ action: "payment_mode" })}>
                Asks the customer to pay online instead of cash. The courier sends the link.
              </OneOffer>
            )}
            {mode === "back" && (
              <OneOffer busy={busy} text="Offer the return" send={() => offer("back")({ action: "rto", reason: "requested" })}>
                Asks the customer to confirm that the order goes back.
              </OneOffer>
            )}
          </TabPanel>
          {mine ? refused : note !== undefined && <p className="dim">{note}</p>}
        </div>
      )}
    </footer>
  );
}
