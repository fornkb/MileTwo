/* The short sentences of the desk and the ways to write times. One word for one thing:
   parcel, customer, courier, offer, book, check, take over, give back. */

import type { Choice, Language, QueueRow, Slot } from "../api/types";

export const REASONS: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Not reachable",
  ADDRESS_ISSUE: "Address problem",
  COD_NOT_READY: "Cash not ready",
  FUTURE_DELIVERY_REQUESTED: "Asked for later",
  CUSTOMER_REFUSED: "Refused",
};
export const reasonName = (code: string): string => REASONS[code] ?? "Not delivered";

export const LANGS: Record<Language, string> = {
  en: "English",
  "hi-Latn": "Hinglish",
  hi: "Hindi",
  ta: "Tamil",
};
export const languageName = (code: string | null): string =>
  code === null ? "" : (LANGS[code as Language] ?? code);

export const SLOTS: Slot[] = ["morning", "afternoon", "evening"];

/** Why a person is needed, by the server's code. An unknown code shows the server's sentence. */
export const WHY: Record<string, string> = {
  wants_human: "Asks for a person.",
  maybe_opt_out: "May want us to stop writing, but did not say STOP.",
  change_after_outcome: "Wants another time, but this one is already booked.",
  asks_refund: "Asks about money after a return.",
  no_reply: "No reply, not even to the reminder.",
  unclear: "We could not understand the message.",
  courier_instruction: "Has a special instruction for the courier.",
  second_change: "Wants to change the same thing a second time.",
  too_far: "Wants a day that is too far away.",
  city_unknown: "Gave an address in a city we do not know.",
  in_doubt: "We sent a change. The courier may or may not have it.",
  unresolved: "No clear answer from the courier for too long.",
  conflicting_evidence: "The courier has a different time than we sent.",
  new_message: "Wrote to us. Nobody has answered yet.",
  recipient_changed: "The parcel now has another recipient.",
  done_after_takeover: "A booking finished after a person took over.",
  proven_late: "Booked after all. The customer does not know yet.",
  customer_changed: "Took the yes back. It may already be booked.",
  not_done: "The courier did not make the change you sent.",
  off_topic: "Keeps writing about something else.",
  action_not_allowed: "Wants something this brand does not allow.",
  case_not_open: "Wrote after this parcel was closed.",
  wrote_in_old_chat: "Wrote in the chat of an earlier attempt.",
  text_blocked: "We stopped our own reply. It sounded like money.",
  paused: "Wrote while automatic replies were off.",
  not_waiting: "The courier no longer waits for a decision.",
  already_prepaid: "The courier says this is already paid online.",
  not_paid: "Not paid yet, so it cannot be left with security.",
  unauthorized: "The courier’s system refused our access.",
  opted_out: "The courier says this customer opted out.",
};

/* ---------------------------------------------------------------- numbers and times */

export const upper = (text: string): string => text.slice(0, 1).toUpperCase() + text.slice(1);
export const plural = (n: number, one: string, many = `${one}s`): string =>
  `${n} ${n === 1 ? one : many}`;

const CLOCK = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
});
/** The time of day in India, wherever the reader is. */
export const clockText = (moment: string | number | Date | null): string =>
  moment === null ? "" : CLOCK.format(new Date(moment));

const DAY = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  weekday: "short",
  day: "numeric",
  month: "short",
});
/** "Mon 28 Dec" for a plain date such as "2026-12-28". */
export function dayText(date: string): string {
  const parts = Object.fromEntries(
    DAY.formatToParts(new Date(`${date}T00:00:00Z`)).map(({ type, value }) => [type, value]),
  );
  return `${parts.weekday} ${parts.day} ${(parts.month ?? "").slice(0, 3)}`;
}

export function waited(seconds: number): string {
  const minutes = Math.max(0, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
}

/** Seconds since the customer waits, going on after the server's answer from `readAt` (ms). */
export const waitingNow = (row: QueueRow, readAt: number, now = Date.now()): number | null =>
  row.waiting_seconds === null ? null : row.waiting_seconds + Math.max(0, now - readAt) / 1000;

/* ---------------------------------------------------------------- what a change is */

/** The two lines on a copy of the bill. */
export function choiceLines(value: Choice): [string, string] {
  switch (value.action) {
    case "reattempt":
      return [value.date === null ? "New delivery" : dayText(value.date), value.slot ?? ""];
    case "address":
      return ["New address", "house, landmark, pincode"];
    case "payment_mode":
      return ["Online payment", "instead of cash"];
    case "rto":
      return ["Return", "cancel the delivery"];
    case "opt_out":
      return ["STOP", "no more messages"];
    default: // a newer server may know more than this page
      return ["Another change", ""];
  }
}
export const choiceText = (value: Choice): string => choiceLines(value).filter(Boolean).join(", ");
/** Short enough for one row in a list. */
export const choiceShort = (value: Choice): string =>
  value.action === "reattempt" ? choiceText(value) : choiceLines(value)[0];

/* ---------------------------------------------------------------- one line for a parcel */

const RUNNING: Record<string, string> = {
  OPENED: "Waiting for the first reply.",
  COLLECTING: "Talking about a new delivery.",
  AWAITING_CONFIRMATION: "Offer sent. Waiting for a yes.",
  WRITING: "Agreed. Booking it with the courier.",
};
const DONE: Record<string, string> = {
  reattempt: "New delivery booked. The courier has it.",
  address: "New address saved. The courier has it.",
  payment_mode: "Switched to online payment. The courier has it.",
  rto: "Going back to the brand. The courier has it.",
};

/** The headline of a row and of a case. `me` is the name of the person who looks. */
export function whyHere(row: QueueRow, me: string): string {
  if (row.tab === "needs_human") {
    if (row.owner === "human" && row.operator === me && row.why_code !== "recipient_changed") {
      if (row.proof.booking.state === "ready") return "Said yes to your offer. Book it now.";
      if (row.proof.customer.state === "asked") return "Your offer waits for a yes.";
    }
    if (row.why_code !== null) return WHY[row.why_code] ?? row.why_here;
    if (row.owner === "human") {
      return row.operator === me ? "You answer this chat." : `${row.operator} answers this chat.`;
    }
    return row.why_here;
  }
  if (row.tab === "active") {
    return row.state === null ? "No message sent yet." : (RUNNING[row.state] ?? row.why_here);
  }
  if (row.opted_out) return "Said STOP. Nobody writes to them again.";
  const { courier } = row.proof;
  if (courier.state === "shows" && courier.value !== null) {
    return DONE[courier.value.action] ?? row.why_here;
  }
  return "Ended without a change.";
}

/** Hindi and Tamil need their own language mark, for the letters and for screen readers. */
export const scriptOf = (text: string): "hi" | "ta" | undefined =>
  /\p{Script=Devanagari}/u.test(text) ? "hi" : /\p{Script=Tamil}/u.test(text) ? "ta" : undefined;
