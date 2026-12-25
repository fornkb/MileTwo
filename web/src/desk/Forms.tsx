/* What a person can send: a message, or one of four exact offers. Each form only fills in the
   draft of its case. Sending is the business of Act. */

import type { KeyboardEvent, ReactNode } from "react";
import type { CaseView, NewOffer, SuggestedReply } from "../api/types";
import { useNow } from "../shared/ui";
import { dayText, languageName, SLOTS, upper } from "../shared/words";
import css from "./Act.module.css";
import { dayChoices, stillOpen } from "./days";
import { changeDraft, type Address, type Draft } from "./drafts";

export type FormProps = { view: CaseView; draft: Draft; busy: boolean; offer: (change: NewOffer) => void };

export function MessageForm(props: { view: CaseView; draft: Draft; busy: boolean; reply: SuggestedReply | null; say: () => void }) {
  const { view, draft, busy, reply, say } = props;
  const id = view.case_id;
  const refused = draft.refused?.where === "write";
  const type = (message: string): void => changeDraft(id, { message, refused: refused ? null : draft.refused });
  const enter = (event: KeyboardEvent): void => {
    // While somebody still composes a Hindi or Tamil letter, Enter only finishes the letter.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!busy) say();
  };
  const language = languageName(view.chat?.language ?? null);
  return (
    <>
      {reply !== null && !reply.as_offer && draft.message === "" && (
        <div className={css.hint}>
          <p>
            <b>Suggested: </b>“{reply.english}”
          </p>
          <button className="quiet" onClick={() => type(reply.text)}>
            {reply.language === "en" ? "Use it" : `Use it in ${languageName(reply.language)}`}
          </button>
        </div>
      )}
      <div className={css.write}>
        <textarea
          rows={2}
          aria-label="Message to the customer"
          placeholder={language ? `Write in ${language}` : "Write to the customer"}
          value={draft.message}
          aria-invalid={refused}
          onChange={(event) => type(event.target.value)}
          onKeyDown={enter}
        />
        <button className="primary" onClick={say} disabled={busy || !draft.message.trim()}>
          Send
        </button>
      </div>
    </>
  );
}

export function TimeForm({ view, draft, busy, offer }: FormProps) {
  const days = dayChoices(useNow());
  const { date, slot } = stillOpen(draft, days);
  const id = view.case_id;
  const open = days.find((day) => day.date === date)?.open ?? SLOTS;
  return (
    <div className={css.slots}>
      <fieldset>
        <legend>Day</legend>
        {days.map((day) => (
          <button
            key={day.date}
            aria-pressed={date === day.date}
            disabled={day.open.length === 0}
            title={day.sunday ? "No delivery on Sundays" : undefined}
            onClick={() => changeDraft(id, { date: day.date, slot: slot !== null && day.open.includes(slot) ? slot : null })}
          >
            {dayText(day.date).split(" ").slice(0, 2).join(" ")}
          </button>
        ))}
      </fieldset>
      <fieldset>
        <legend>Time</legend>
        {SLOTS.map((each) => (
          <button key={each} aria-pressed={slot === each} disabled={!open.includes(each)} onClick={() => changeDraft(id, { slot: each })}>
            {upper(each)}
          </button>
        ))}
      </fieldset>
      <button
        className="primary"
        disabled={busy || date === null || slot === null}
        onClick={() => date !== null && slot !== null && offer({ action: "reattempt", date, slot })}
      >
        {date !== null && slot !== null ? `Offer ${dayText(date)}, ${slot}` : "Pick day and time"}
      </button>
    </div>
  );
}

const PARTS: [keyof Address, string][] = [
  ["line1", "House and street"],
  ["landmark", "Landmark"],
  ["city", "City"],
  ["pincode", "Pincode"],
];
export function AddressForm({ view, draft, busy, offer }: FormProps) {
  const address = draft.address ?? { line1: "", landmark: "", city: view.shipment.city ?? "", pincode: "" };
  const complete = PARTS.every(([part]) => address[part].trim() !== "") && /^[1-9]\d{5}$/.test(address.pincode.trim());
  return (
    <form
      className={css.addr}
      autoComplete="off"
      onSubmit={(event) => {
        event.preventDefault();
        if (complete && !busy) offer({ action: "address", ...address, pincode: address.pincode.trim() });
      }}
    >
      {PARTS.map(([part, name]) => (
        <label key={part}>
          {name}
          <input
            value={address[part]}
            maxLength={part === "pincode" ? 10 : 200}
            inputMode={part === "pincode" ? "numeric" : undefined}
            onChange={(event) => changeDraft(view.case_id, { address: { ...address, [part]: event.target.value } })}
          />
        </label>
      ))}
      <button className="primary" type="submit" disabled={busy || !complete}>
        Offer this address
      </button>
    </form>
  );
}

export const OneOffer = ({ busy, text, send, children }: { busy: boolean; text: string; send: () => void; children: ReactNode }) => (
  <div className={css.one}>
    <p>{children}</p>
    <button className="primary" disabled={busy} onClick={send}>
      {text}
    </button>
  </div>
);
