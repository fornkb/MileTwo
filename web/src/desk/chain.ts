/* "How did this happen?" as a chain that a person can read out. Only stored facts. */

import type { CaseView, Choice, DeskMessage, Write } from "../api/types";
import { choiceText, clockText, plural } from "../shared/words";
import { courierLine } from "./stream";

export type Link = { who: "customer" | "us" | "courier"; at: string; text: string; strong: boolean };
export type Explanation = { title: string; short: string; links: Link[]; unknown: string };

/** The change in a title: "Why the courier has Mon 28 Dec, morning". */
function named(value: Choice): string {
  switch (value.action) {
    case "reattempt":
      return choiceText(value);
    case "address":
      return "a new address";
    case "payment_mode":
      return "online payment";
    case "rto":
      return "the return";
    case "opt_out":
      return "the opt-out";
  }
}

function chain(view: CaseView): Link[] {
  const links: Link[] = [];
  const messages = [...view.messages];
  const offers = [...view.offers];
  let last: DeskMessage | null = null; // the customer's newest words, until an offer answers them
  const add = (who: Link["who"], at: string, text: string, strong = false): void =>
    void links.push({ who, at, text, strong });
  for (const entry of view.timeline) {
    const write = view.writes.find((each) => each.key_fingerprint === entry.key_fingerprint);
    if (entry.kind === "message" || entry.kind === "proposal") {
      const place = messages.findIndex((message) => message.text === entry.detail);
      const message = place < 0 ? undefined : messages.splice(place, 1)[0];
      if (message === undefined) continue;
      if (message.sender === "customer") last = message;
      if (entry.kind !== "proposal") continue;
      const offer = offers.shift();
      if (offer?.by_person) add("us", entry.at, `${entry.actor.replace(/^operator:/, "")} made an offer.`);
      else if (last !== null) add("customer", last.at, `The customer wrote “${last.text}”`);
      last = null;
      const ended = offer?.ended_why ? ` ${offer.ended_why}` : "";
      add("us", entry.at, `We offered exactly this: ${(message.english ?? message.text).replace(/\s+/g, " ")}${ended}`);
    } else if (entry.kind === "confirmation") {
      const yes = entry.status === "agreed" || (entry.status === "confirmed" && entry.actor === "customer");
      if (yes && write?.action !== "opt_out") {
        const words = last?.text ?? view.proof.customer.words;
        add("customer", last?.at ?? entry.at, words === null ? "The customer said yes" : `The customer said yes: “${words}”`, true);
        last = null;
      } else if (entry.status === "confirmed" && entry.actor.startsWith("operator:")) {
        add("us", entry.at, `${entry.actor.replace(/^operator:/, "")} sent it to the courier.`);
      } else if (entry.status === "withdrawn") add("customer", entry.at, "The customer took the yes back.", true);
    } else if (entry.kind === "opt_out") {
      add(entry.actor === "customer" ? "customer" : "courier", entry.at, entry.title, true);
      last = null;
    } else if (entry.kind === "tms_attempt") {
      add("us", entry.at, `Try ${entry.attempt}: ${courierLine(entry, write).text}`);
    } else if (entry.kind === "verification" || (entry.kind === "note" && entry.key_fingerprint !== null)) {
      const line = courierLine(entry, write);
      add("courier", entry.at, line.text, !line.bad);
    }
  }
  return links;
}

/** The write that the three copies of the bill are about. */
const writeOf = (view: CaseView): Write | undefined =>
  view.writes.findLast((write) => write.key_fingerprint === view.proof.booking.key) ?? view.writes.at(-1);

export function explain(view: CaseView): Explanation {
  const { customer, booking, courier } = view.proof;
  const links = chain(view);
  const write = writeOf(view);
  const byAnswer = write?.proven_by === "answer";
  const accepted = view.timeline.find(
    (entry) => entry.kind === "tms_attempt" && entry.status === "accepted" && entry.key_fingerprint === write?.key_fingerprint,
  );
  const shows = courier.state === "shows";
  const title =
    shows && courier.value !== null
      ? `Why the courier has ${named(courier.value)}`
      : courier.state === "differs"
        ? "Why the courier has another time"
        : "Why this is not proven";
  const yes = links.findLast((link) => link.strong && link.who === "customer");
  const parts = [
    yes?.text.replace(/\.$/, "") ?? (customer.state === "agreed" ? "The customer said yes" : "No yes yet"),
    booking.value !== null && `we sent ${named(booking.value)}`,
    shows && accepted !== undefined
      ? `the courier accepted it on try ${accepted.attempt}`
      : booking.tries > 0 && `the courier gave no clear answer to ${plural(booking.tries, "try", "tries")}`,
    shows
      ? byAnswer
        ? "its answer shows the same"
        : "its record says the same"
      : courier.state === "differs"
        ? `its record says ${courier.value === null ? "something else" : named(courier.value)}`
        : "its record is not clear",
  ];
  const unknown = {
    shows: "Whether the parcel arrives. The courier reports that later.",
    differs: "Who booked the other time. Our request got no clear answer.",
    unknown: "Whether the courier has this change. Check the record before a new try.",
    waiting: "The result. The change is still on its way.",
    none: "The result. The change is still on its way.",
  }[courier.state];
  return { title, short: `${parts.filter(Boolean).join(", ")}.`, links, unknown };
}

/** For a message to the brand. The desk's texts hold no name, phone number or address. */
export function asText(view: CaseView, { title, short, links, unknown }: Explanation): string {
  const steps = links.map((link) => `- ${clockText(link.at)} ${link.text}`);
  return [title, view.shipment.awb, short, ...steps, `Not known: ${unknown}`].join("\n");
}
