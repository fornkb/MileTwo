/* What our own server sends. Field names are the server's, so a type here can be checked
   against app/api and app/console line by line. */

export type Language = "en" | "hi" | "hi-Latn" | "ta";
export type Slot = "morning" | "afternoon" | "evening";
export type Action = "reattempt" | "address" | "payment_mode" | "rto" | "opt_out";
export type Reason =
  | "CUSTOMER_NOT_REACHABLE"
  | "ADDRESS_ISSUE"
  | "COD_NOT_READY"
  | "FUTURE_DELIVERY_REQUESTED"
  | "CUSTOMER_REFUSED";
export type Source = "pilot" | "demo" | "eval";

/* ---------------------------------------------------------------- the three copies */

/** What one copy of the bill says. Of an address only that there is a new one. */
export type Choice = { action: Action; date: string | null; slot: Slot | null };

export type Proof = {
  customer: {
    state: "none" | "asked" | "agreed" | "stopped";
    value: Choice | null;
    before: Choice | null; // the offer that this one replaced
    words: string | null; // their own yes or STOP. At the desk without private words
    at: string | null;
  };
  booking: {
    state: "none" | "ready" | "sending" | "sent";
    value: Choice | null;
    tries: number;
    key: string | null; // a short mark of the request, never the key itself
    at: string | null;
  };
  courier: {
    /** "shows" is the only state with the stamp. The server sets it only with evidence. */
    state: "none" | "waiting" | "unknown" | "shows" | "differs";
    value: Choice | null; // null also when the record shows something we cannot name
    at: string | null;
  };
};

/* ---------------------------------------------------------------- the customer's chat */

export type ChatMessage = {
  seq: number;
  sender: "customer" | "assistant" | "person";
  text: string;
  at: string;
  client_id: string | null;
  /** Set on the message that tells a verified result, and on no other. */
  proven: Choice | null;
  shown: string[]; // the exact day and time as they stand in that message
};
export type QuickReply = {
  button: string;
  label: string;
  kind: "answer" | "day" | "slot" | "action";
  value: string | null;
};
export type OpenOffer = {
  id: string;
  value: Choice;
  seq: number; // the message that shows it
  shown: string[]; // the exact day and time as they stand in that message
};
export type Chat = {
  brand: string;
  language: Language;
  messages: ChatMessage[];
  last_seq: number;
  status: "open" | "confirming" | "done" | "ended" | "opted_out";
  closed: boolean;
  opted_out: boolean;
  answered_by: "assistant" | "person";
  handed_over: boolean; // a person has to answer next, whether or not somebody does already
  offer_id: string | null;
  offer: OpenOffer | null;
  proof: Proof;
  quick_replies: QuickReply[];
  more_label: string; // "Something else"
};
export type ChatAnswer = Chat & { repeated: string[] };
export type SayBody = {
  client_id: string;
  text?: string;
  button?: string;
  offer_id?: string;
  after?: number;
};

/* ---------------------------------------------------------------- the desk */

export type Session = {
  kind: "demo" | "staff";
  operator: string;
  expires_at: string;
  csrf_token: string;
  mark: string; // another one means that somebody else uses this browser now
};
export type Meta = { display_name: string; revision: string };

export type Tab = "needs_human" | "active" | "resolved" | "all";
export type ChatState =
  | "OPENED"
  | "COLLECTING"
  | "AWAITING_CONFIRMATION"
  | "WRITING"
  | "NEEDS_HUMAN"
  | "RESOLVED"
  | "CLOSED"
  | "OPTED_OUT";

export type QueueRow = {
  case_id: string;
  conversation_id: string | null;
  awb: string;
  brand: string;
  reason: string;
  attempt: number;
  language: Language | null;
  city: string | null;
  state: ChatState | null;
  owner: "ai" | "human" | null;
  operator: string | null;
  version: number | null;
  tab: "needs_human" | "active" | "resolved";
  escalated: boolean;
  opted_out: boolean;
  needs_slot: boolean;
  done_so_far: string[];
  attempt_disputed: boolean;
  waiting_since: string | null;
  waiting_seconds: number | null;
  source: Source;
  why_here: string;
  why_code: string | null;
  proof: Proof;
};
export type Queue = {
  cases: QueueRow[];
  counts: { needs_human: number; active: number; resolved: number; all: number; needs_slot: number };
  limit: number;
  offset: number;
  more: boolean;
};
export type QueueFilters = {
  state?: string;
  reason?: string;
  brand?: string;
  city?: string;
  language?: string;
  owner?: "ai" | "human" | "me";
  awb?: string;
  needs_slot?: boolean;
  attempt_disputed?: boolean;
  second_attempt?: boolean;
  source?: Source;
};
/** The values that exist in this person's queue, for the lists in the filter box. */
export type QueueFacets = { brands: string[]; cities: string[] };

export type ChangeContent = {
  summary: string;
  date: string | null;
  slot: Slot | null;
  note: string | null;
  payment_mode: string | null;
  changed_fields: string[] | null;
};
/** `covered`: the AI saw a few words more than this text shows, because they could be a name. */
export type AiView = { sent: boolean; text: string | null; covered: boolean; providers: string[]; note: string };
export type DeskMessage = {
  seq: number;
  turn: number;
  sender: "customer" | "ai" | "operator" | "system";
  kind: "inbound" | "opener" | "reminder" | "reply" | "stop_ack" | "outcome" | "handover";
  template: string | null;
  text: string;
  english: string | null; // our stored English version. Null for people's own words
  at: string;
  delivery_state: "received" | "queued" | "delivered" | "cancelled";
  ai_saw: AiView | null;
};
export type TimelineEntry = {
  at: string;
  kind:
    | "failed_attempt"
    | "message"
    | "understood"
    | "proposal"
    | "confirmation"
    | "gate"
    | "tms_attempt"
    | "verification"
    | "desk"
    | "opt_out"
    | "note";
  title: string;
  detail: string | null;
  actor: string; // customer, ai, worker, tms, operator:<name>
  status: string | null;
  attempt: number | null;
  key_fingerprint: string | null;
};
export type Write = {
  id: string;
  action: Action;
  change: ChangeContent;
  state: "PENDING" | "IN_FLIGHT" | "UNCERTAIN" | "SUCCEEDED" | "FAILED" | "CANCELLED" | "REVIEW";
  actor: string;
  tries: number;
  http_status: number | null;
  failure: string | null;
  key_fingerprint: string;
  created_at: string;
  verified_at: string | null;
  why: string;
  verified: string | null;
  /** The courier's own answer to the change, or a later read of the parcel. */
  proven_by: "answer" | "read" | null;
  uncertain: string | null;
  can_verify: boolean;
};
export type Offer = {
  id: string;
  action: Action;
  change: ChangeContent;
  by_person: boolean;
  shown_at: string;
  agreed: boolean;
  can_confirm: boolean;
};
export type PastOffer = {
  id: string;
  number: number;
  action: Action;
  change: ChangeContent;
  by_person: boolean;
  shown_at: string;
  status: "open" | "agreed" | "confirmed" | "ended";
  ended_by: string | null;
  ended_why: string | null;
  ended_at: string | null;
  what_changed: { field: string; before: string | null; after: string | null }[];
  write_id: string | null;
  result: string | null;
};
export type Receipt = {
  offer_number: number;
  write_id: string;
  action: Action;
  change: ChangeContent;
  customer_turn: number | null;
  executed_by: string | null;
  result: string;
  verified: string | null;
  verified_at: string | null;
  after: {
    count: number;
    offers: { number: number; action: Action; ended_by: string | null; ended_why: string | null }[];
  };
};
export type SuggestedReply = {
  template: string;
  language: Language;
  text: string;
  english: string;
  as_offer: boolean;
};
export type HandoverCard = {
  needs_person: boolean;
  why: string | null;
  wants: string;
  have: string[];
  missing: string[];
  tried: string[];
  suggested_reply: SuggestedReply | null;
  /** The day and time they named, if any. For filling in a form, never for sending it. */
  day: string | null;
  slot: Slot | null;
};
export type CaseView = {
  case_id: string;
  status: string;
  is_current: boolean;
  earlier: { case_id: string; attempt: number; attempted_at: string }[];
  /** The same row as in the queue. Null when a newer failed delivery took its place. */
  row: QueueRow | null;
  proof: Proof;
  shipment: {
    awb: string;
    brand: string;
    reason: string;
    remark: string | null;
    attempt: number;
    attempted_at: string;
    payment_mode: string;
    city: string | null;
    source: Source;
  };
  chat: {
    conversation_id: string;
    state: ChatState;
    owner: "ai" | "human";
    operator: string | null;
    version: number;
    language: Language | null;
    turns: number;
    unresolved_reason: string | null;
    check_recipient: boolean;
    outcome: string | null;
    opened_at: string | null;
    last_inbound_at: string | null;
  } | null;
  version: number | null;
  can_change: boolean;
  can_write: boolean;
  opt_out: { at: string; origin: string; another_parcel: boolean; tms_sync: string } | null;
  offer: Offer | null;
  offers: PastOffer[];
  receipt: Receipt | null;
  attempt_dispute: {
    at: string;
    turn: number | null;
    reason_from_courier: string;
    note: string;
  } | null;
  messages: DeskMessage[];
  timeline: TimelineEntry[];
  writes: Write[];
  same_failure: {
    failure: string;
    count: number;
    cases: { case_id: string; awb: string; state: string }[];
  } | null;
  handover: HandoverCard;
  cursor: string;
};

export type ChatNow = {
  version: number;
  state: ChatState;
  owner: "ai" | "human";
  operator: string | null;
};
export type Execution = ChatNow & { result: "done" | "not_done" | "needs_review" | "running" };
export type Verification = {
  finding: "proven" | "unchanged" | "different" | "not_in_doubt";
  checked_at: string;
  message: string;
};
export type NewOffer =
  | {
      action: "reattempt";
      date: string;
      slot: Slot;
      note?: "" | "CALL BEFORE ARRIVAL" | "HAND TO FAMILY AT HOME" | "LEAVE WITH SECURITY";
    }
  | { action: "address"; line1: string; landmark: string; city: string; pincode: string }
  | { action: "payment_mode" }
  | { action: "rto"; reason: "requested" | "not_ordered" };

export type ChangeFeed = {
  cursor: string;
  more: boolean;
  mark: string;
  changes: {
    cursor: string;
    at: string;
    type: string;
    case_id: string | null;
    conversation_id: string | null;
    awb: string | null;
  }[];
};

export type Sync = {
  job_id: string | null;
  state: "never" | "queued" | "running" | "done" | "failed";
  done: number;
  total: number | null;
  failed: number;
  requested_at: string | null;
  last_success_at: string | null;
  cooldown_seconds: number | null;
  retryable: boolean;
};

/* ---------------------------------------------------------------- numbers, settings, tests */

/** `available` false: not measured. A null value with true: nothing to count. */
export type Metric = {
  value: number | null;
  numerator: number | null;
  denominator: number | null;
  unit: string;
  label: string;
  note: string | null;
  available: boolean;
  counts: Record<string, number> | null;
};
export type Breakdown = {
  key: string;
  shipments: number;
  contacted: Metric;
  replied: Metric;
  rescued: Metric;
};
export type Settings = {
  source: Source;
  mode: "autonomous" | "paused";
  ai: { enabled: boolean; allowed_here: boolean; in_use: boolean };
  remind_after_minutes: { value: number | null; default: number };
  hand_over_after_minutes: { value: number | null; default: number };
  quiet_hours: { window: string | null; timezone: string; applies: boolean; quiet_now: boolean };
  brands: BrandRules[];
  all_languages: Language[];
  all_actions: Exclude<Action, "opt_out">[];
  notes: string[];
};
export type BrandRules = {
  brand: string;
  tone: "friendly" | "formal";
  languages: Language[];
  actions: Exclude<Action, "opt_out">[];
  is_default: boolean;
};
export type SettingsPatch = Partial<{
  mode: Settings["mode"];
  ai_enabled: boolean;
  remind_after_minutes: number | null;
  hand_over_after_minutes: number | null;
  /** What a brand leaves out stays as it is. The page switches single entries on and off. */
  brands: (Pick<BrandRules, "brand"> &
    Partial<Pick<BrandRules, "tone">> & {
      turn_on?: (BrandRules["languages"][number] | BrandRules["actions"][number])[];
      turn_off?: (BrandRules["languages"][number] | BrandRules["actions"][number])[];
    })[];
}>;

export type Tally = { total: number; passed: number };
export type TestRun = Tally & {
  by_language: (Tally & { name: string })[];
  by_outcome: (Tally & { name: string })[];
};
export type TestReport = {
  available: boolean;
  reason: string | null;
  report: {
    generated_at: string;
    revision: string;
    source: "synthetic" | "eval";
    rules: TestRun | null;
    ai: TestRun | null;
  } | null;
};

export type DemoStatus = {
  prepared: number;
  pending: number;
  retrying: number;
  failed: number;
  limit: number;
};

export type Metrics = {
  shipments: Metric;
  contacted: Metric;
  replied: Metric;
  disputed_attempts: Metric;
  resolved: Metric;
  rescued: Metric;
  time_to_resolve: Metric;
  contact_to_resolve: Metric;
  time_to_write: Metric;
  contact_sla: Metric;
  delivered: Metric;
  cost: Metric;
  by_reason: Breakdown[];
  by_language: Breakdown[];
};
export type MetricsReply = {
  from_day: string;
  to_day: string;
  timezone: string;
  sources: Source[];
  generated_at: string;
  metrics: Metrics;
  places: PlaceCount[];
};
/** Where a parcel stands. Each one stands exactly once. */
export type Place = "rearranged" | "returned" | "stopped" | "person" | "talking" | "none" | "closed";
export type SmallBill = {
  case_id: string;
  awb: string;
  reason: string;
  brand: string;
  city: string | null;
  proof: Proof;
};
/** `count` is complete, `parcels` holds the newest of them. */
export type PlaceCount = { key: Place; count: number; parcels: SmallBill[] };
