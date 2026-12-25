/* What the three copies say, in words. Pure functions, so each state can be tested. */

import type { Proof } from "../../api/types";
import { upper } from "../words";

export const NOTHING: Proof = {
  customer: { state: "none", value: null, before: null, words: null, at: null },
  booking: { state: "none", value: null, tries: 0, key: null, at: null },
  courier: { state: "none", value: null, at: null },
};

/** The holes close only where two copies really say the same. */
export function joins(proof: Proof): [boolean, boolean] {
  const { customer, booking, courier } = proof;
  const sent = booking.state === "sent";
  return [
    sent && (customer.state === "agreed" || customer.state === "stopped"),
    sent && courier.state === "shows",
  ];
}

/** One sentence for the whole bill, also read out when it changes. */
export function verdict(proof: Proof, { needsPerson = false, checking = false } = {}): string {
  const { customer, booking, courier } = proof;
  if (customer.state === "stopped") {
    if (courier.state === "shows") return "Opted out. The courier knows too.";
    // Said about another parcel of the same customer. The courier was told there.
    return booking.state === "none" ? "Opted out. Nobody writes to them again." : "Opted out. Telling the courier.";
  }
  if (checking) return "Looking at the courier’s record.";
  if (courier.state === "differs") return "The courier has a different time.";
  if (courier.state === "shows") return "All three copies match.";
  if (courier.state === "unknown") {
    return needsPerson
      ? "Not proven. Check the courier’s record before anyone tries again."
      : "Not booked yet. The courier gave no clear answer.";
  }
  if (booking.state === "ready") return "The customer said yes. Book it now.";
  if (booking.state === "sending") return "Booking exactly what was agreed.";
  if (customer.state === "asked") return "Offered. Nothing is booked before a yes.";
  return "Nothing agreed yet.";
}

/** The printed line at the foot of the yellow copy. */
export function printed(proof: Proof): string {
  const { state, tries, key } = proof.booking;
  if (state === "none") return "Not sent";
  if (state === "ready") return "Ready to send";
  if (state === "sending") return tries > 1 ? `Try ${tries}, same request` : "Sending";
  if (proof.customer.state === "stopped" && key !== null) return `Key ending ${key.slice(-4)}`;
  if (proof.courier.state === "shows") return tries > 1 ? `Accepted on try ${tries}` : "Sent once";
  return tries > 1 ? `Sent ${tries} times, same request` : "Sent once";
}

const SMALL = {
  customer: {
    none: "nothing agreed",
    asked: "offered",
    agreed: "agreed",
    stopped: "STOP",
  },
  booking: { none: "nothing sent", ready: "ready to send", sending: "being sent", sent: "sent" },
  courier: {
    none: "not checked",
    waiting: "courier asked",
    unknown: "courier gave no clear answer",
    shows: "courier has it",
    differs: "courier has something else",
  },
} as const;

/** The three copies in a list row, for people who cannot see the small bill. */
export const inWords = (proof: Proof): string =>
  upper(
    [
      SMALL.customer[proof.customer.state],
      SMALL.booking[proof.booking.state],
      SMALL.courier[proof.courier.state],
    ].join(", "),
  );
