/* Made-up data in the exact shape of our server's answers. For tests and for the pictures on
   the start page. No real person, phone number or address. */

import type {
  CaseView,
  Chat,
  ChatMessage,
  Choice,
  DeskMessage,
  Proof,
  QueueRow,
  QuickReply,
} from "../api/types";
import type { ChatHandle } from "../api/chat";
import { NOTHING } from "../shared/bill/proof";

export const at = (time: string, day = "2026-12-25"): string => `${day}T${time}:00+05:30`;
export const SAT: Choice = { action: "reattempt", date: "2026-12-26", slot: "evening" };
export const MON: Choice = { action: "reattempt", date: "2026-12-28", slot: "morning" };
const FRI: Choice = { action: "reattempt", date: "2026-12-25", slot: "evening" };
const OUT: Choice = { action: "opt_out", date: null, slot: null };

const agreed = (value: Choice, before: Choice | null = null): Proof["customer"] => ({
  state: "agreed",
  value,
  before,
  words: "haan",
  at: at("14:31"),
});
const booking = (
  state: Proof["booking"]["state"],
  value: Choice,
  tries: number,
): Proof["booking"] => ({ state, value, tries, key: "…5da91f", at: at("14:31") });

/** Every state of the three copies. */
export const PROOFS = {
  nothing: NOTHING,
  asked: { ...NOTHING, customer: { ...agreed(SAT), state: "asked", words: null } },
  changed: { ...NOTHING, customer: { ...agreed(MON, SAT), state: "asked", words: null } },
  ready: { ...NOTHING, customer: agreed(SAT), booking: booking("ready", SAT, 0) },
  sending: {
    customer: agreed(SAT),
    booking: booking("sending", SAT, 1),
    courier: { state: "waiting", value: null, at: null },
  },
  delayed: {
    customer: agreed(SAT),
    booking: booking("sending", SAT, 2),
    courier: { state: "unknown", value: null, at: null },
  },
  doubt: {
    customer: agreed(SAT),
    booking: booking("sent", SAT, 2),
    courier: { state: "unknown", value: null, at: null },
  },
  proven: {
    customer: agreed(MON, SAT),
    booking: booking("sent", MON, 2),
    courier: { state: "shows", value: MON, at: at("14:32") },
  },
  differs: {
    customer: agreed(SAT),
    booking: booking("sent", SAT, 1),
    courier: { state: "differs", value: FRI, at: at("14:32") },
  },
  stopped: {
    customer: { state: "stopped", value: OUT, before: null, words: "STOP", at: at("14:31") },
    booking: booking("sent", OUT, 1),
    courier: { state: "shows", value: OUT, at: at("14:31") },
  },
} satisfies Record<string, Proof>;

export function row(change: Partial<QueueRow> = {}): QueueRow {
  return {
    case_id: "11111111-1111-4111-8111-111111111111",
    conversation_id: "22222222-2222-4222-8222-222222222222",
    awb: "AWB7788910462",
    brand: "Tulsi Home",
    reason: "FUTURE_DELIVERY_REQUESTED",
    attempt: 1,
    language: "hi",
    city: "Varanasi",
    state: "NEEDS_HUMAN",
    owner: "ai",
    operator: null,
    version: 7,
    tab: "needs_human",
    escalated: true,
    opted_out: false,
    needs_slot: false,
    done_so_far: [],
    attempt_disputed: false,
    waiting_since: at("12:52"),
    waiting_seconds: 96 * 60,
    source: "demo",
    why_here: "The customer asked for a person.",
    why_code: "wants_human",
    proof: NOTHING,
    ...change,
  };
}

const id = (n: number): string => `${String(n).repeat(8)}-0000-4000-8000-000000000000`;

/** A small queue with one row for each thing a row can say. */
export const ROWS: QueueRow[] = [
  row({ case_id: id(1), attempt: 2, why_code: "change_after_outcome", proof: PROOFS.proven }),
  row({ case_id: id(2), awb: "AWB7788913370", brand: "Neem & Co", city: "Jaipur", language: "hi-Latn", reason: "CUSTOMER_NOT_REACHABLE", attempt: 2, why_code: "in_doubt", waiting_seconds: 73 * 60, proof: PROOFS.doubt }),
  row({ case_id: id(3), awb: "AWB7788917748", brand: "Kaveri Kitchen", city: "Madurai", language: "ta", reason: "COD_NOT_READY", waiting_seconds: 46 * 60 }),
  row({ case_id: id(4), awb: "AWB7788915129", brand: "Paperboat Toys", city: "Bengaluru", language: "en", reason: "CUSTOMER_REFUSED", why_code: "conflicting_evidence", waiting_seconds: 60 * 60, proof: PROOFS.differs }),
  row({ case_id: id(5), awb: "AWB7788924130", brand: "Kaveri Kitchen", city: "Lucknow", language: "hi", reason: "ADDRESS_ISSUE", escalated: false, why_code: "unclear", waiting_seconds: 59 * 60, attempt_disputed: true }),
  row({ case_id: id(6), awb: "AWB7788928249", brand: "Neem & Co", city: "Pune", language: "en", reason: "CUSTOMER_NOT_REACHABLE", escalated: false, tab: "active", state: "AWAITING_CONFIRMATION", why_code: null, waiting_since: null, waiting_seconds: null, proof: PROOFS.changed }),
  row({ case_id: id(7), awb: "AWB7788920775", brand: "Dhaga Studio", city: "Delhi", language: "hi-Latn", reason: "ADDRESS_ISSUE", escalated: false, tab: "resolved", state: "RESOLVED", why_code: null, waiting_since: null, waiting_seconds: null, proof: PROOFS.proven }),
];

const said = (seq: number, sender: ChatMessage["sender"], text: string, time: string): ChatMessage => ({
  seq,
  sender,
  text,
  at: at(time),
  client_id: sender === "customer" ? `made-up-${seq}` : null,
  proven: null,
  shown: [],
});
const tapTo = (button: string, label: string, kind: QuickReply["kind"], value: string | null = null) => ({
  button,
  label,
  kind,
  value,
});

export function chat(change: Partial<Chat> = {}): Chat {
  return {
    brand: "Neem & Co",
    language: "en",
    messages: [
      said(1, "assistant", "Hi! We couldn't reach you to deliver your Neem & Co order. When should we come? For example, \"tomorrow evening\". Reply STOP to opt out.", "14:21"),
    ],
    last_seq: 1,
    status: "open",
    closed: false,
    opted_out: false,
    answered_by: "assistant",
    handed_over: false,
    offer_id: null,
    offer: null,
    proof: NOTHING,
    quick_replies: [
      tapTo("pay_online", "Pay online", "action"),
      tapTo("day-2026-12-25", "Fri 25 Dec", "day", "2026-12-25"),
      tapTo("day-2026-12-26", "Sat 26 Dec", "day", "2026-12-26"),
      tapTo("day-2026-12-28", "Mon 28 Dec", "day", "2026-12-28"),
      tapTo("fix_address", "Change address", "action"),
      tapTo("human", "Talk to a person", "action"),
    ],
    more_label: "Something else",
    ...change,
  };
}

/** A Hindi chat with an open offer, as on the start page and in the tests. */
export const HINDI_OFFER: Chat = chat({
  brand: "Tulsi Home",
  language: "hi",
  messages: [
    said(1, "assistant", "आपने Tulsi Home ऑर्डर बाद में देने को कहा था। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम? संदेश बंद करने के लिए STOP लिखें।", "14:21"),
    said(2, "customer", "सोमवार सुबह", "14:27"),
    said(3, "assistant", "सोम 28 दिसंबर, सुबह को डिलीवरी रखें? क्या यह सही है?", "14:27"),
  ],
  last_seq: 3,
  offer_id: id(8),
  offer: { id: id(8), value: MON, seq: 3, shown: ["सोम 28 दिसंबर", "सुबह"] },
  proof: PROOFS.asked,
  quick_replies: [
    tapTo("yes", "हाँ", "answer"),
    tapTo("no", "नहीं", "answer"),
    tapTo("afternoon", "दोपहर", "slot", "afternoon"),
    tapTo("evening", "शाम", "slot", "evening"),
    tapTo("human", "किसी व्यक्ति से बात करें", "action"),
  ],
  more_label: "कुछ और",
});

/** A chat that does not talk to a server: for pictures and for tests of the phone. */
export function stillChat(shown: Chat, change: Partial<ChatHandle> = {}): ChatHandle {
  const nothing = (): void => undefined;
  return {
    chat: shown,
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
    ...change,
  };
}

const line = (seq: number, change: Partial<DeskMessage>): DeskMessage => ({
  seq,
  turn: seq,
  sender: "ai",
  kind: "reply",
  template: null,
  text: "",
  english: null,
  at: at("14:21"),
  delivery_state: "delivered",
  ai_saw: null,
  ...change,
});

export function caseView(change: Partial<CaseView> = {}): CaseView {
  const mine = change.row === undefined ? row() : change.row;
  return {
    case_id: mine?.case_id ?? id(1),
    status: "open",
    is_current: true,
    earlier: [],
    row: mine,
    proof: mine?.proof ?? NOTHING,
    shipment: {
      awb: "AWB7788910462",
      brand: "Tulsi Home",
      reason: "FUTURE_DELIVERY_REQUESTED",
      remark: "Customer asked to come later",
      attempt: 1,
      attempted_at: at("12:10"),
      payment_mode: "COD",
      city: "Varanasi",
      source: "demo",
    },
    chat: {
      conversation_id: "22222222-2222-4222-8222-222222222222",
      state: "NEEDS_HUMAN",
      owner: "ai",
      operator: null,
      version: 7,
      language: "hi",
      turns: 2,
      unresolved_reason: "wants_human",
      check_recipient: false,
      outcome: null,
      opened_at: at("12:12"),
      last_inbound_at: at("12:52"),
    },
    version: 7,
    can_change: true,
    can_write: true,
    opt_out: null,
    offer: null,
    offers: [],
    receipt: null,
    attempt_dispute: null,
    messages: [
      line(1, { kind: "opener", template: "opener_future", text: "आपने Tulsi Home ऑर्डर बाद में देने को कहा था।", english: "You asked us to deliver your Tulsi Home order later.", at: at("12:12") }),
      line(2, { sender: "customer", kind: "inbound", text: "[hidden] से बात कराओ", at: at("12:52"), delivery_state: "received", ai_saw: { sent: false, text: null, covered: false, providers: [], note: "Not sent. Our rules understood it." } }),
      line(3, { kind: "handover", template: "handover", text: "मैं आपका संदेश हमारी टीम को दे रहा हूँ।", english: "I'm passing this to our team.", at: at("12:52") }),
    ],
    timeline: [],
    writes: [],
    same_failure: null,
    handover: {
      needs_person: true,
      why: "The customer asked for a person.",
      wants: "To talk to a person.",
      have: ["Payment: COD"],
      missing: ["Day", "Time of day"],
      tried: [],
      suggested_reply: {
        template: "ask_when",
        language: "hi",
        text: "कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        english: "Which day and time suit you: morning, afternoon or evening?",
        as_offer: false,
      },
      day: null,
      slot: null,
    },
    cursor: "1.0",
    ...change,
  };
}
