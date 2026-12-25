/* The words of one case at the desk: our server's sentences in the desk's own vocabulary, what a
   refusal means for the person who clicked, and the short text for each step. */

import type { ApiFailure } from "../api/client";
import type { Action, CaseView, ChangeContent, Verification } from "../api/types";
import { clockText, dayText, upper } from "../shared/words";

/** Hindi and Tamil need their own language mark, for the letters and for screen readers. */
export const scriptOf = (text: string): "hi" | "ta" | undefined =>
  /\p{Script=Devanagari}/u.test(text) ? "hi" : /\p{Script=Tamil}/u.test(text) ? "ta" : undefined;

const INDIA_DAY = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" });
/** The calendar day in India, such as "2026-12-25". */
export const indiaDay = (moment: string | number): string => INDIA_DAY.format(new Date(moment));

/** "14:31", and with the day in front when it was not today. */
export function whenText(moment: string, now: number): string {
  const day = indiaDay(moment);
  return day === indiaDay(now) ? clockText(moment) : `${dayText(day)}, ${clockText(moment)}`;
}

/** What a change says, in the middle of a sentence. */
export function changeWords(action: Action, change: Pick<ChangeContent, "date" | "slot">): string {
  switch (action) {
    case "reattempt":
      return change.date === null ? "a new delivery" : [dayText(change.date), change.slot].filter(Boolean).join(", ");
    case "address":
      return "a new address";
    case "payment_mode":
      return "online payment, link sent";
    case "rto":
      return "the return";
    case "opt_out":
      return "opted out";
  }
}

/* ---------------------------------------------------------------- refusals */

/** One red line: what happened to the click, and why. */
export type Refusal = { lead: string; text: string };
export type Doing = "take" | "give" | "recipient" | "say" | "offer" | "book" | "check";

const NOTHING_DONE: Record<Doing, string> = {
  take: "Not taken over.",
  give: "Not given back.",
  recipient: "Not confirmed.",
  say: "Not sent.",
  offer: "Not sent.",
  book: "Not booked.",
  check: "Not checked.",
};
const CHANGED_NOTHING = "Your click changed nothing.";

const TOO_LATE: Record<string, string> = {
  changed_meanwhile: `The chat changed a moment before your click. ${CHANGED_NOTHING}`,
  state_changed: `The chat changed a moment before your click. ${CHANGED_NOTHING}`,
  not_pending: `This offer is no longer open. ${CHANGED_NOTHING}`,
  chat_is_over: `This chat has ended, and a newer one took its place. ${CHANGED_NOTHING}`,
  case_not_active: `This failed delivery is no longer open. ${CHANGED_NOTHING}`,
  suppressed: "The customer said STOP. Nobody can write to them any more.",
};
const REASONS: Record<string, string> = {
  promise_blocked: "This sounds like money, and nobody here can promise that. Change the text.",
  not_agreed: "The customer has not said yes to this offer.",
  offer_not_shown: "The customer has not got this offer yet.",
  write_running: "A change of this parcel is still on its way. Wait for its result.",
  conflicting_write: "Another change of this parcel stands in the way. Check the courier first.",
  already_done: "This delivery is already settled.",
  recipient_changed: "The parcel now has another recipient. Check who that is first.",
  message_id_reused: "Your text before this one did arrive. Read the chat, then send again if you still want to.",
  tenant_expired: "These parcels have expired. Start again from the start page.",
  empty: "Please write a message.",
  too_long: "The message is too long. It can have 1000 letters.",
  action_not_allowed: "This brand does not allow it.",
  already_prepaid: "This parcel is already set to online payment.",
  not_paid: "Only a paid parcel may be left with security.",
  date_past: "This day is over. Choose another one.",
  slot_over: "This time is over. Choose another one.",
  date_too_far: "This day is too far ahead.",
  sunday: "There is no delivery on Sundays.",
  pincode_unserved: "The courier does not deliver to this pincode.",
  pincode_unchecked: "We could not check the pincode just now. Please try again.",
  demo_limit: "You have used up the messages of this visit. Start again from the start page.",
  too_many_requests: "Too many clicks in a short time. Wait a moment and try again.",
  try_again: "Our server could not do it just now. Please try again.",
  not_done: "The courier did not make this change. Its answer stands in the chat.",
  not_found: "This parcel is not in your list.",
  validation_error: "Please check what you typed.",
};
/** Every code that has its own words here. The rest shows the server's sentence. */
export const KNOWN_CODES = ["already_taken", "not_owner", ...Object.keys(TOO_LATE), ...Object.keys(REASONS)];

/** `holder` is who answers the chat now, read again after the refusal. Null while unknown. */
export function refusal(
  failure: Pick<ApiFailure, "code" | "status" | "message">,
  doing: Doing,
  holder: string | null,
): Refusal {
  const { code, status } = failure;
  if (status === 0) {
    const again = doing === "say" || doing === "offer" ? " It can never arrive twice." : "";
    return { lead: "No answer.", text: `We do not know if it arrived. Please try again.${again}` };
  }
  if (code === "already_taken") {
    const text = `${holder ?? "Somebody else"} took over a moment before you. ${CHANGED_NOTHING}`;
    return { lead: "Too late.", text };
  }
  if (code === "not_owner") {
    const text = holder === null ? "You do not answer this chat any more." : `${holder} answers this chat now.`;
    return { lead: "Too late.", text: `${text} ${CHANGED_NOTHING}` };
  }
  if (doing === "check" && status === 503) {
    return { lead: NOTHING_DONE.check, text: "The courier’s record could not be read just now. Nothing was sent. Please try again." };
  }
  const late = TOO_LATE[code];
  if (late !== undefined) return { lead: "Too late.", text: late };
  return { lead: NOTHING_DONE[doing], text: REASONS[code] ?? failure.message };
}

/* ---------------------------------------------------------------- what a look at the record showed */

export function findingWords(finding: Verification["finding"], action: Action): string {
  switch (finding) {
    case "proven":
      return "The courier has it. Nothing was sent twice.";
    case "different":
      return action === "reattempt"
        ? "Still a different time. Agree on a time with the customer."
        : "Still something else than we sent. Ask the customer what they want.";
    case "unchanged":
      return "The courier’s record does not show this change. That does not prove that it is not booked.";
    case "not_in_doubt":
      return "This change is not in doubt any more. There was nothing to check.";
  }
}

/** What a message was understood as, from the server's "The customer wants: …". */
export function readWords(detail: string): string {
  const wish = /^The customer wants: (.+?)\.?$/.exec(detail)?.[1];
  if (wish === undefined) return upper(detail);
  if (wish.startsWith("address change")) return "Wants delivery to a new address.";
  if (wish.startsWith("switch")) return `Wants to ${wish}.`;
  if (wish.startsWith("return")) return "Wants a return of the order.";
  return `Wants a ${wish}.`;
}

/** The person who answers, for "Meera answers". Null when it is nobody or the reader. */
export const otherHolder = (view: CaseView, me: string): string | null =>
  view.chat?.owner === "human" && view.chat.operator !== me ? (view.chat.operator ?? "Somebody else") : null;
