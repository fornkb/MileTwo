/* What happened, as short lines in the words of this side. The server tells it for the desk:
   there the customer is "the customer", and here that is the visitor. */

import type { CaseView, Chat, TimelineEntry } from "../api/types";
import { reasonName, upper, WHY } from "../shared/words";

export type Line = { who: "you" | "us" | "courier"; at: string; text: string; bad?: boolean };

export function story({ timeline, chat: now }: CaseView, chat: Chat): Line[] {
  // The desk sees private words covered. Here the visitor reads what they wrote themselves.
  const own = new Map(
    chat.messages
      .filter((each) => each.sender === "customer")
      .map((each) => [new Date(each.at).getTime(), each.text]),
  );
  const handed = timeline.findLast((entry) => entry.status === "handed_over");
  return timeline.flatMap((entry) => {
    const why = entry === handed ? WHY[now?.unresolved_reason ?? ""] : undefined;
    if (why !== undefined) return [{ who: "us" as const, at: entry.at, text: why }];
    const said = own.get(new Date(entry.at).getTime()) ?? entry.detail ?? "";
    const line = tell(entry, said);
    return line === null ? [] : [{ at: entry.at, ...line }];
  });
}

const SKIP = new Set(["We learnt of it", "Reply", "Told the customer that a person will reply"]);

function tell(entry: TimelineEntry, said: string): Omit<Line, "at"> | null {
  const { kind, title, detail, actor, status } = entry;
  const desk = actor.startsWith("operator");
  const us = (text: string) => ({ who: "us" as const, text: plain(text) });
  if (SKIP.has(title) || status === "queued" || status === "cancelled") return null;
  switch (kind) {
    case "failed_attempt":
      return { who: "courier", text: `${title}: ${reasonName(detail ?? "").toLowerCase()}` };
    case "message":
      if (actor === "customer") return { who: "you", text: `You wrote “${said}”` };
      if (title === "Result told to the customer") return us("Only now we told you that it’s done");
      if (title === "Opt-out acknowledged") return us("The one goodbye");
      return us(title === "Message from the desk" ? "The operator wrote to you" : title);
    case "understood":
      return detail === null ? null : us(detail);
    case "proposal":
      return desk ? us(title.replace(/^Offer shown: /, "The operator offered: ")) : null;
    case "confirmation":
      return actor === "customer" && status !== "confirmed" ? { who: "you", text: plain(title) } : null;
    case "gate":
      return status === "passed"
        ? us("Yes to exactly this offer. All checks passed.")
        : { ...us([title, detail].filter(Boolean).join(": ")), bad: true };
    case "tms_attempt": {
      const answer = status === "accepted" ? "accepted" : (detail ?? "waiting for the answer");
      const text = plain(`Try ${entry.attempt ?? 1}: ${answer}`);
      return { who: "courier", text, bad: status !== "accepted" && status !== "waiting" };
    }
    case "verification":
      return status === "succeeded"
        ? { who: "courier", text: plain(detail ?? title) }
        : { who: "courier", text: plain([title, detail].filter(Boolean).join(". ")), bad: true };
    case "desk":
      return us(desk ? `The operator: ${title.slice(0, 1).toLowerCase()}${title.slice(1)}` : title);
    default:
      return { who: actor === "customer" ? "you" : "us", text: plain(title) };
  }
}

/** "You" for the person who plays the customer. */
function plain(text: string): string {
  return upper(
    text
      .replace(/\b[Tt]he customer wants: /g, "you want: ")
      .replace(/\b[Tt]he customer says\b/g, "you say")
      .replace(/\b[Tt]he customer\b/g, "you")
      .replace(/ at turn \d+/g, ""),
  );
}

/** Which of the visitor's messages an AI read, and the last of them as the AI saw it. */
export function aiLine({ messages }: CaseView): string {
  const seen = messages.flatMap(({ ai_saw: saw }) => (saw?.sent ? [saw] : []));
  if (seen.length === 0) return "No AI was needed. Fixed rules understood every message.";
  const count = seen.length === 1 ? "one message" : `${seen.length} messages`;
  const last = seen.at(-1);
  const more = last?.covered ? ", and it saw the words that we cover here" : "";
  return `The AI read ${count}, with private details hidden${more}: “${last?.text ?? ""}”`;
}
