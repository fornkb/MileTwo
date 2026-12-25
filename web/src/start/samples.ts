/* The few made-up parcels on the start page. They are pictures: nothing here comes from the
   server, and no real person, phone number or address is in it. */

import type { ChatHandle } from "../api/chat";
import type { ChatMessage, Choice, Proof, QueueRow } from "../api/types";
import { NOTHING } from "../shared/bill/proof";

const at = (time: string): string => `2026-12-25T${time}:00+05:30`;
const SAT: Choice = { action: "reattempt", date: "2026-12-26", slot: "evening" };
const MON: Choice = { action: "reattempt", date: "2026-12-28", slot: "morning" };
const FRI: Choice = { action: "reattempt", date: "2026-12-25", slot: "evening" };

export const AWB = "AWB7788923451";

function proof(courier: Proof["courier"], tries = 1, before: Choice | null = null): Proof {
  return {
    customer: { state: "agreed", value: MON, before, words: "haan", at: at("14:28") },
    booking: { state: "sent", value: MON, tries, key: null, at: at("14:28") },
    courier,
  };
}
const SHOWS: Proof["courier"] = { state: "shows", value: MON, at: at("14:28") };

/** What the opening scene ends with: agreed, sent once, and seen in the courier's record. */
export const PROVEN = proof(SHOWS, 1, SAT);

/* ---------------------------------------------------------------- no stamp, no promise */

export type WhatIf = { key: string; tab: string; proof: Proof; reads: string; desk: string };
const NOT_CONFIRMED = "We could not confirm this yet. Our team is checking it.";
export const WHAT_IF: [WhatIf, ...WhatIf[]] = [
  {
    key: "ok",
    tab: "Answers",
    proof: proof(SHOWS),
    reads: "Done. Your delivery is scheduled for Mon 28 Dec, morning.",
    desk: "Nothing to do.",
  },
  {
    key: "none",
    tab: "Goes silent",
    proof: proof({ state: "unknown", value: null, at: null }, 2),
    reads: NOT_CONFIRMED,
    desk: "Check the record first. Nothing is booked twice.",
  },
  {
    key: "wrong",
    tab: "Shows another day",
    proof: proof({ state: "differs", value: FRI, at: at("14:29") }),
    reads: NOT_CONFIRMED,
    desk: "The two days side by side, at the top of the list.",
  },
];

/* ---------------------------------------------------------------- behind the two doors */

const DAY_AND_TIME = ["सोम 28 दिसंबर", "सुबह"];
const said = (
  seq: number,
  sender: ChatMessage["sender"],
  text: string,
  time: string,
  shown: string[] = [],
): ChatMessage => ({
  seq,
  sender,
  text,
  at: at(time),
  client_id: null,
  proven: null,
  shown,
});
const nothing = (): void => undefined;

/** A chat that talks to no server. */
export const CHAT: ChatHandle = {
  chat: {
    brand: "Tulsi Home",
    language: "hi",
    messages: [
      said(1, "assistant", "आपने Tulsi Home ऑर्डर बाद में देने को कहा था। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम? संदेश बंद करने के लिए STOP लिखें।", "14:21"),
      said(2, "customer", "सोमवार सुबह", "14:27"),
      said(3, "assistant", "सोम 28 दिसंबर, सुबह को डिलीवरी रखें? क्या यह सही है?", "14:28", DAY_AND_TIME),
    ],
    last_seq: 3,
    status: "open",
    closed: false,
    opted_out: false,
    answered_by: "assistant",
    handed_over: false,
    offer_id: "sample",
    offer: { id: "sample", value: MON, seq: 3, shown: DAY_AND_TIME },
    proof: { ...NOTHING, customer: { ...NOTHING.customer, state: "asked", value: MON } },
    quick_replies: [
      { button: "yes", label: "हाँ", kind: "answer", value: null },
      { button: "no", label: "नहीं", kind: "answer", value: null },
    ],
    more_label: "कुछ और",
  },
  outgoing: [],
  repeated: [],
  state: "open",
  linked: true,
  stale: false,
  waiting: false,
  say: nothing,
  tap: nothing,
  stop: nothing,
  resend: nothing,
};

const waits = (
  awb: string,
  brand: string,
  city: string,
  why_code: string,
  minutes: number,
  more: Partial<QueueRow> = {},
): QueueRow => ({
  case_id: awb,
  conversation_id: null,
  awb,
  brand,
  reason: "CUSTOMER_NOT_REACHABLE",
  attempt: 2,
  language: "en",
  city,
  state: "NEEDS_HUMAN",
  owner: "ai",
  operator: null,
  version: 1,
  tab: "needs_human",
  escalated: true,
  opted_out: false,
  needs_slot: false,
  done_so_far: [],
  attempt_disputed: false,
  waiting_since: null,
  waiting_seconds: minutes * 60,
  source: "demo",
  why_here: "",
  why_code,
  proof: NOTHING,
  ...more,
});

export const ROWS: QueueRow[] = [
  waits("AWB7788910462", "Tulsi Home", "Varanasi", "change_after_outcome", 96, { proof: WHAT_IF[0].proof }),
  waits("AWB7788913370", "Neem & Co", "Jaipur", "in_doubt", 73, {
    proof: proof({ state: "unknown", value: null, at: null }, 2),
  }),
  waits("AWB7788917748", "Kaveri Kitchen", "Madurai", "wants_human", 46),
  waits("AWB7788926876", "Dhaga Studio", "Bengaluru", "recipient_changed", 33),
  waits("AWB7788920011", "Neem & Co", "Delhi", "maybe_opt_out", 8),
  waits("AWB7788915129", "Paperboat Toys", "Bengaluru", "conflicting_evidence", 60, {
    attempt: 1,
    proof: proof({ state: "differs", value: FRI, at: at("14:29") }),
  }),
  waits("AWB7788929622", "Roast Adda", "Indore", "city_unknown", 67, { attempt: 1, escalated: false }),
];
