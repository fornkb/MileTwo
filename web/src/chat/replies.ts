/* Where each of the server's quick replies stands. Every one of them has a place. */

import type { Chat, QuickReply } from "../api/types";

export type Places = {
  answers: QuickReply[]; // yes and no, first and big
  /** The one thing we ask for now: a day, or the time for a day that is already known. */
  lead: QuickReply[];
  /** Behind "Something else" when there is a first choice, and open when there is none. */
  rest: QuickReply[];
};

export function places({ quick_replies: all, opted_out }: Chat): Places {
  if (opted_out) return { answers: [], lead: [], rest: [] };
  const of = (kind: QuickReply["kind"]) => all.filter((reply) => reply.kind === kind);
  const [answers, days, slots, actions] = [of("answer"), of("day"), of("slot"), of("action")];
  if (answers.length > 0) return { answers, lead: [], rest: [...slots, ...days, ...actions] };
  if (slots.length > 0) return { answers, lead: slots, rest: [...days, ...actions] };
  return { answers, lead: days, rest: actions };
}

/** "Sat 26 Dec" as weekday, number and month, so that the number can be large. */
export function dayParts(label: string): [string, string, string] {
  const found = /^(\D+?)\s*(\d{1,2})\s*(\D*)$/.exec(label);
  return found === null ? ["", label, ""] : [found[1] ?? "", found[2] ?? "", found[3] ?? ""];
}

/** The text in pieces. The ones at odd places are exactly the words of the offer, each once:
    "Sat 26 Dec, evening? Or reply morning, afternoon or evening" offers only the first one. */
export function split(text: string, shown: readonly string[]): string[] {
  const pieces: string[] = [];
  let from = 0;
  for (const word of shown) {
    const start = word === "" ? -1 : text.indexOf(word, from);
    if (start < 0) continue;
    pieces.push(text.slice(from, start), word);
    from = start + word.length;
  }
  return [...pieces, text.slice(from)];
}
