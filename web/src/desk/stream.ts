/* One stream for a case: messages, events and the courier's answers in their true order. The
   server's timeline gives the order, its messages the words. */

import type { CaseView, DeskMessage, TimelineEntry, Write } from "../api/types";
import { plural, reasonName, upper } from "../shared/words";
import { changeWords, readWords } from "./words";

export type Line = { at: string; text: string; bad: boolean; attempt: number | null; by: "us" | "courier" };
export type Reading = { text: string; by: "rules" | "ai" | "buttons" };
export type Item =
  | { kind: "event"; key: string; at: string; text: string }
  | { kind: "theirs"; key: string; message: DeskMessage; reading: Reading }
  | { kind: "ours"; key: string; message: DeskMessage; cap: string | null; person: boolean }
  | { kind: "courier"; key: string; text: string; bad: boolean; lines: Line[]; mark: string | null; optOut: boolean };

const COURIER = new Set<TimelineEntry["kind"]>(["tms_attempt", "verification"]);
/** The bill, the side and the red line under the box say these already. */
const SILENT = /^(We learnt of it|The chat was opened|A reply was sent|The courier changed details of this case|The customer says that nobody came)$/;
const person = (actor: string): string => actor.replace(/^operator:/, "");

/* ---------------------------------------------------------------- the courier's answers */

/** A look at the record without a new try. The server tells it as a note about that change. */
const isCheck = (entry: TimelineEntry): boolean => entry.kind === "note" && entry.key_fingerprint !== null && entry.detail !== null;

export function courierLine(entry: TimelineEntry, write: Write | undefined): Line {
  const line = { at: entry.at, attempt: entry.attempt, bad: false, by: "courier" as const };
  if (entry.kind === "tms_attempt") {
    const said = entry.status === "waiting" ? "Waiting for the answer" : entry.detail;
    return { ...line, by: "us", text: entry.status === "accepted" ? "Accepted" : upper(said ?? "No clear answer") };
  }
  if (entry.status === "succeeded" && write !== undefined) {
    const what = changeWords(write.action, write.change);
    return { ...line, text: `${write.proven_by === "answer" ? "The courier’s answer shows" : "The courier’s record says"}: ${what}` };
  }
  return { ...line, bad: entry.status !== "proven", text: entry.detail ?? entry.title };
}

const CHECKED: Record<string, string> = {
  proven: "Checked again: the courier has it",
  unchanged: "Checked again: the record does not show it",
  different: "Checked again: still something else",
  not_readable: "Checked again: no answer",
};

/** The whole group in one line. "Accepted" only with proof, and only as strong as the proof. */
export function courierSummary(entries: TimelineEntry[], write: Write | undefined): string {
  const tries = entries.filter((entry) => entry.kind === "tms_attempt");
  const good = tries.find((entry) => entry.status === "accepted");
  const end = entries.findLast((entry) => entry.kind === "verification");
  if (end?.status === "succeeded") {
    if (good === undefined) return "The courier’s record has it";
    const proof = write?.proven_by === "answer" ? "its answer shows it" : "its record agrees";
    return `Courier accepted it on try ${good.attempt}, and ${proof}`;
  }
  if (tries.length === 0 && end === undefined) return CHECKED[entries.at(-1)?.status ?? ""] ?? "Checked the courier’s record again";
  if (end?.status === "failed" || end?.status === "cancelled") {
    return tries.length === 0 ? "Never sent to the courier" : "The courier did not make this change";
  }
  if (tries.every((entry) => entry.status === "waiting") && end === undefined) return "Asking the courier";
  if (tries.some((entry) => entry.status === "refused")) return "The courier did not accept it";
  if (tries.length === 0 && (write?.tries ?? 0) > 0) return "Still no clear answer"; // the tries stand further up
  const count = write?.tries ?? tries.length;
  return count === 0 ? "Not sent. A person has to look at it" : `${plural(count, "try", "tries")}, no clear answer`;
}

/* ---------------------------------------------------------------- everything else */

const DESK: [RegExp, (who: string) => string][] = [
  [/^Took the chat over/, (who) => `${who} took over. Automatic replies are off.`],
  [/^Gave the chat back/, (who) => `${who} gave the chat back. Automatic replies are on.`],
  [/^Confirmed that the recipient/, (who) => `${who} confirmed the recipient`],
];

function deskEvent(entry: TimelineEntry, me: string): string | null {
  const mine = person(entry.actor) === me;
  const words = DESK.find(([title]) => title.test(entry.title))?.[1];
  return words?.(mine ? "You" : person(entry.actor)) ?? null;
}

function caption(message: DeskMessage, entry: TimelineEntry, me: string): string | null {
  if (message.delivery_state === "cancelled") return "Never sent";
  if (message.delivery_state === "queued") return "Waits to be sent";
  // Our text, whoever answers the chat. Without proof there is no result yet.
  if (message.kind === "outcome") return message.template === "needs_human" ? null : "Result told to the customer";
  if (message.sender === "operator") {
    const who = person(entry.actor), mine = who === me || who === "operator";
    if (entry.kind === "proposal") return mine ? "Your offer" : `${who}’s offer`;
    return mine ? "You" : who;
  }
  if (message.kind === "opener") return "First message";
  if (message.kind === "reminder") return "Reminder, after silence";
  return message.kind === "stop_ack" ? "The one goodbye" : null;
}

/** What the server says about a message, until the next one. */
function reading(after: TimelineEntry[], view: CaseView, me: string): Reading {
  const found = after.find((entry) => entry.kind === "understood");
  const by = found?.actor === "ai" ? "ai" : found?.actor === "buttons" ? "buttons" : "rules";
  const yes = after.find((entry) => entry.kind === "confirmation");
  const text = ((): string => {
    if (after.some((entry) => entry.kind === "opt_out")) return "STOP. Every waiting message is cancelled.";
    if (after.some((entry) => entry.kind === "gate" && entry.status === "refused")) return "Yes, but it was not sent.";
    if (yes?.status === "confirmed" && yes.actor === "customer") return "Yes to exactly this offer. All checks passed.";
    if (yes?.status === "agreed") {
      const offer = view.offer?.agreed ? view.offer : null;
      const mine = view.chat?.operator === me;
      return offer === null
        ? "Yes to exactly this offer."
        : `Yes to ${mine ? "your" : "the"} offer: ${offer.change.summary}.${offer.can_confirm ? " You can book it now." : ""}`;
    }
    if (yes?.status === "withdrawn") return "Took the yes back.";
    if (after.some((entry) => entry.title === "Handed to the desk" || entry.status === "handed_over")) return "Handed to a person";
    const words = found?.detail ?? null;
    if (words !== null && words !== "No change to make.") return readWords(words);
    if (yes?.status === "ended") return "No to the offer. Nothing changes.";
    if (found !== undefined) return "No change to make.";
    return view.chat?.operator === me ? "Kept for you" : "Kept for a person";
  })();
  return { text, by };
}

export function stream(view: CaseView, me: string): Item[] {
  const left = [...view.messages];
  const take = (entry: TimelineEntry): DeskMessage | undefined => {
    const at = left.findIndex((message) => message.text === entry.detail);
    return at < 0 ? undefined : left.splice(at, 1)[0];
  };
  const isMessage = (entry: TimelineEntry): boolean => entry.kind === "message" || entry.kind === "proposal";
  const items: Item[] = [];
  const seen = new Map<string, number>();
  /** Stays the same when something new comes in between, so an open detail stays open. */
  const keyOf = (name: string): string => {
    const count = (seen.get(name) ?? 0) + 1;
    seen.set(name, count);
    return `${name}-${count}`;
  };
  const { timeline } = view;
  let handled = -1; // the last entry that already stands in a group or beside a message
  timeline.forEach((entry, n) => {
    const event = (text: string): void =>
      void items.push({ kind: "event", key: keyOf(entry.title + entry.at), at: entry.at, text });
    if (n <= handled) return;
    if (isMessage(entry)) {
      const message = take(entry);
      if (message === undefined) return;
      const key = `m${message.seq}`;
      if (message.sender !== "customer") {
        const byPerson = message.sender === "operator" && message.kind !== "outcome";
        items.push({ kind: "ours", key, message, cap: caption(message, entry, me), person: byPerson });
        return;
      }
      const next = timeline.findIndex((each, at) => at > n && isMessage(each));
      const after = timeline.slice(n + 1, next < 0 ? undefined : next);
      items.push({ kind: "theirs", key, message, reading: reading(after, view, me) });
      return;
    }
    if (COURIER.has(entry.kind) || isCheck(entry)) {
      const same = (each: TimelineEntry | undefined): boolean =>
        each !== undefined && each.key_fingerprint === entry.key_fingerprint && (COURIER.has(each.kind) || isCheck(each));
      let end = n;
      while (same(timeline[end + 1])) end += 1;
      handled = end;
      const group = timeline.slice(n, end + 1);
      const write = view.writes.find((each) => each.key_fingerprint === entry.key_fingerprint);
      const lines = group.map((each) => courierLine(each, write));
      items.push({
        kind: "courier",
        key: keyOf(entry.key_fingerprint ?? "courier"),
        text: courierSummary(group, write),
        bad: lines.at(-1)?.bad ?? false,
        lines,
        mark: write === undefined || write.tries === 0 ? null : write.key_fingerprint.replace("…", ""),
        optOut: write?.action === "opt_out",
      });
      return;
    }
    const afterTheirs = items.at(-1)?.kind === "theirs";
    switch (entry.kind) {
      case "failed_attempt":
        return event(`${entry.title}: ${reasonName(entry.detail ?? "").toLowerCase()}`);
      case "desk": {
        const words = deskEvent(entry, me);
        return words === null ? undefined : event(words);
      }
      case "confirmation":
        if (entry.actor.startsWith("operator:")) {
          const who = person(entry.actor);
          event(`${who === me ? "You" : who} sent it to the courier: ${entry.detail}`);
        } else if (entry.status === "withdrawn" && !afterTheirs) event(entry.title);
        return;
      case "gate":
        return entry.status === "refused" ? event(`Not sent to the courier: ${entry.detail ?? ""}`) : undefined;
      case "opt_out":
        return afterTheirs ? undefined : event(entry.title);
      case "note":
        if (SILENT.test(entry.title)) return;
        if (entry.title === "Handed to the desk") {
          if (!afterTheirs) event(/did not reply/.test(entry.detail ?? "") ? "Still no reply. Handed to a person." : "Handed to a person.");
          return;
        }
        return event([entry.title, entry.detail].filter(Boolean).join(". "));
      default:
        return;
    }
  });
  return items;
}
